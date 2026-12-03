import json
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
    def __init__(self, config):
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
        data = self.request("/analyze", {"model": model, "context": context})
        try:
            return Suggestion.model_validate(data["structured_output"])
        except (KeyError, TypeError, ValidationError) as exc:
            raise ApiError(
                502, "AGY_INVALID_RESPONSE", "The AGY bridge did not return a valid suggestion."
            ) from exc

    def feishu_intent(self, model, context):
        return self.feishu_output("/feishu/intent", model, context, intent_output.validate_python)

    def feishu_qa(self, model, context):
        return self.feishu_output("/feishu/qa", model, context, QAOutput.model_validate)

    def feishu_output(self, path, model, context, validate):
        data = self.request(path, {**context, "model": model}, timeout=min(self.timeout, 50))
        try:
            return validate(data["structured_output"])
        except (KeyError, TypeError, ValidationError) as exc:
            raise ApiError(502, "AGY_INVALID_RESPONSE", "Invalid AGY response.") from exc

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
