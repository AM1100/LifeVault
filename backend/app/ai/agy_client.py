import json
import re
from time import monotonic
from typing import Annotated
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
)

from app.ai.gateway import Gateway, policy_settings, prepare_context
from app.ai.routing import Tier
from app.ai.telemetry import record_call
from app.core.config import AGY_MODEL_PATTERN
from app.core.errors import ApiError
from app.core.organize_paths import path_parts
from app.feishu.contracts import QAOutput, intent_output

ShortTag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=24)]


class Suggestion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    target_folder: Annotated[str, StringConstraints(min_length=1, max_length=240)]
    is_new_folder: bool
    tags: list[ShortTag] = Field(min_length=2, max_length=5)
    summary: Annotated[str, StringConstraints(max_length=120)]
    confidence: float = Field(ge=0, le=1)
    reason: Annotated[str, StringConstraints(min_length=1, max_length=500)]

    @field_validator("target_folder")
    @classmethod
    def validate_folder(cls, value):
        path_parts(value, 3)
        return value

    @field_validator("tags")
    @classmethod
    def unique_tags(cls, values):
        if len(values) != len(set(values)):
            raise ValueError("Tags must be unique.")
        return values


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class AgyClient:
    def __init__(self, config, db=None):
        self.config = config
        self.db = db
        self.gateway = Gateway(db)
        self.url = config.agy_bridge_url.rstrip("/")
        self.token = config.agy_bridge_token
        self.timeout = config.agy_timeout_seconds

    @property
    def configured(self):
        try:
            parsed = urlsplit(self.url)
        except ValueError:
            return False
        return bool(
            self.token
            and parsed.scheme in {"http", "https"}
            and parsed.hostname
            and not (parsed.username or parsed.password or parsed.query or parsed.fragment)
        )

    def request(self, path, body=None, *, timeout=None):
        if not self.configured:
            raise ApiError(
                409, "AGY_NOT_CONFIGURED", "The AGY bridge URL or token is missing or invalid."
            )
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        headers = {"X-Bridge-Token": self.token, "Content-Type": "application/json"} if data else {}
        request = Request(self.url + path, data=data, headers=headers)
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(
                request, timeout=timeout or self.timeout
            ) as response:
                raw = response.read(64 * 1024 + 1)
            if len(raw) > 64 * 1024:
                raise ValueError
            return json.loads(raw)
        except HTTPError as exc:
            if exc.code in {401, 403}:
                raise ApiError(
                    502, "AGY_AUTH_FAILED", "The AGY bridge refused authentication."
                ) from exc
            if exc.code == 429:
                raise ApiError(429, "AGY_BUSY", "The AGY bridge is busy.") from exc
            if exc.code == 400:
                raise ApiError(
                    502, "AGY_REQUEST_REJECTED", "The AGY bridge rejected the request."
                ) from exc
            if exc.code == 503:
                raise ApiError(
                    503, "AGY_UNAVAILABLE", "The AGY bridge is unavailable.", {"retryable": True}
                ) from exc
            if exc.code == 504:
                raise ApiError(504, "AGY_TIMEOUT", "The AGY bridge timed out.") from exc
            raise ApiError(
                502,
                "AGY_UNAVAILABLE",
                "The AGY bridge rejected the request or could not analyze it.",
            ) from exc
        except (OSError, URLError, ValueError) as exc:
            if isinstance(exc, TimeoutError) or isinstance(
                getattr(exc, "reason", None), TimeoutError
            ):
                raise ApiError(504, "AGY_TIMEOUT", "The AGY bridge timed out.") from exc
            raise ApiError(
                502, "AGY_UNAVAILABLE", "The AGY bridge returned no usable response."
            ) from exc

    def analyze(self, model, context) -> Suggestion:
        return self.call(
            "/analyze", "organize", "L2", model, {"context": context}, Suggestion.model_validate
        )

    def feishu_intent(self, model, context):
        return self.call(
            "/feishu/intent",
            "feishu_intent",
            "L2",
            model,
            context,
            intent_output.validate_python,
        )

    def feishu_qa(self, model, context, *, tier: Tier = "L2"):
        return self.call(
            "/feishu/qa",
            "feishu_qa",
            tier,
            model,
            context,
            QAOutput.model_validate,
        )

    def call(self, path, task_type, tier, model, context, validate, *, timeout=None):
        start = monotonic()
        meta = {}
        error = "The AGY call did not complete."
        error_code = "AGY_UNAVAILABLE"
        request_id = None
        estimate = None
        retry_count = 0
        source = "background" if task_type == "organize" else "user"
        policy = policy_settings(self.db, self.config)
        try:
            if not self.config.agy_model_allowed(model):
                raise ApiError(
                    422, "AGY_MODEL_NOT_ALLOWED", "The selected AGY model is not allowed."
                )
            if not self.configured:
                raise ApiError(409, "AGY_NOT_CONFIGURED", "The AGY bridge is not configured.")
            raw = context["context"] if task_type == "organize" else context
            cleaned, source, estimate, authorization_key = prepare_context(
                task_type, tier, raw, policy
            )
            duration = min(
                timeout or self.timeout,
                policy["ai_l2_timeout_s" if tier == "L2" else "ai_l3_timeout_s"],
            )
            request_id = self.gateway.reserve(
                tier, source, estimate, policy, duration, authorization_key=authorization_key
            )
            payload = {"context": cleaned} if task_type == "organize" else cleaned
            body = {**payload, "model": model}
            request_started = monotonic()
            try:
                data = self.request(path, body, timeout=duration)
            except ApiError as exc:
                remaining = duration - (monotonic() - request_started)
                if (
                    not exc.details.get("retryable")
                    or remaining < 1
                    or not self.gateway.charge_retry(request_id, tier, source, estimate, policy)
                ):
                    raise
                retry_count = 1
                data = self.request(path, body, timeout=remaining)
            if not isinstance(data, dict):
                raise TypeError
            if isinstance(data.get("meta"), dict):
                reported = data["meta"].get("model")
                if reported is not None and reported != model:
                    raise ApiError(
                        502, "AGY_MODEL_MISMATCH", "The AGY bridge reported a different model."
                    )
                meta = data["meta"]
            result = validate(data["structured_output"])
            error = error_code = None
            return result
        except ApiError as exc:
            error = exc.message
            error_code = exc.code
            raise
        except (KeyError, TypeError, ValidationError) as exc:
            error = "The AGY bridge returned invalid structured output."
            error_code = "AGY_INVALID_RESPONSE"
            raise ApiError(502, "AGY_INVALID_RESPONSE", error) from exc
        finally:
            if request_id:
                self.gateway.release(request_id, error_code=error_code, policy=policy)
            record_call(
                self.db,
                task_type=task_type,
                tier=tier,
                model=model
                if isinstance(model, str) and re.fullmatch(AGY_MODEL_PATTERN, model)
                else "invalid-model",
                error=error,
                elapsed_ms=round((monotonic() - start) * 1000),
                meta=meta,
                request_id=request_id,
                trigger_source=source,
                fallback_reason=error_code,
                estimate=estimate,
                retry_count=retry_count,
            )

    def health(self):
        try:
            data = self.request("/health", timeout=min(self.timeout, 3))
            if not isinstance(data, dict):
                raise ApiError(
                    502, "AGY_INVALID_RESPONSE", "The AGY bridge returned invalid health data."
                )
            return {
                "configured": True,
                "reachable": True,
                "ok": data.get("ok") is True,
                "agy_version": data.get("agy_version"),
                "default_model": data.get("default_model"),
            }
        except ApiError as exc:
            return {
                "configured": self.configured,
                "reachable": False,
                "ok": False,
                "agy_version": None,
                "default_model": None,
                "error": exc.message,
            }
