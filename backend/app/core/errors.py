from typing import Any


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}
        self.headers = headers

    @property
    def envelope(self) -> dict:
        return {"error": {"code": self.code, "message": self.message, "details": self.details}}


def missing(resource: str) -> ApiError:
    return ApiError(404, f"{resource.upper()}_NOT_FOUND", f"{resource.title()} not found.")
