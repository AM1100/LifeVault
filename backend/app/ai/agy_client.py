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
            if exc.code == 429:
                raise ApiError(429, "AGY_BUSY", "The AGY bridge is busy.") from exc
            if exc.code == 400:
                raise ApiError(
                    502, "AGY_REQUEST_REJECTED", "The AGY bridge rejected the request."
                ) from exc
            if exc.code == 503:
                raise ApiError(503, "AGY_UNAVAILABLE", "The AGY bridge is unavailable.") from exc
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
            timeout=min(self.timeout, 50),
        )

    def feishu_qa(self, model, context, *, tier: Tier = "L2"):
        return self.call(
            "/feishu/qa",
            "feishu_qa",
            tier,
            model,
            context,
            QAOutput.model_validate,
            timeout=min(self.timeout, 50),
        )

    def call(self, path, task_type, tier, model, context, validate, *, timeout=None):
        start = monotonic()
        meta = {}
        error = "The AGY call did not complete."
        try:
            if not self.config.agy_model_allowed(model):
                raise ApiError(
                    422, "AGY_MODEL_NOT_ALLOWED", "The selected AGY model is not allowed."
                )
            data = self.request(path, {**context, "model": model}, timeout=timeout)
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
            error = None
            return result
        except ApiError as exc:
            error = exc.message
            raise
        except (KeyError, TypeError, ValidationError) as exc:
            error = "The AGY bridge returned invalid structured output."
            raise ApiError(502, "AGY_INVALID_RESPONSE", error) from exc
        finally:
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
