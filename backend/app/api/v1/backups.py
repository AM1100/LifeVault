from fastapi import APIRouter, Request
from pydantic import Field, JsonValue

from app.api.v1.dependencies import runtime
from app.core.errors import ApiError
from app.schemas.input import Input
from app.schemas.output import BackupRecord, RestoreResult

router = APIRouter(prefix="/backups", tags=["backups"])


class BackupOptions(Input):
    keep_last_n: int = Field(default=7, ge=1, le=1000)


class RestoreConfirmation(Input):
    confirm: JsonValue = None


@router.get("", response_model=dict[str, list[BackupRecord]])
def listing(request: Request):
    return {"items": runtime(request).backups.listing()}


@router.post("", status_code=201, response_model=BackupRecord)
def create(request: Request, options: BackupOptions | None = None):
    return runtime(request).backups.create((options or BackupOptions()).keep_last_n)


@router.post("/{backup_id}/verify", response_model=BackupRecord)
def verify(backup_id: str, request: Request):
    return runtime(request).backups.verify(backup_id)


@router.post("/{backup_id}/restore", response_model=RestoreResult)
def restore(backup_id: str, request: Request, body: RestoreConfirmation | None = None):
    if body is None or body.confirm is not True:
        raise ApiError(
            400, "RESTORE_CONFIRMATION_REQUIRED", "Confirm the database restore explicitly."
        )
    state = runtime(request)
    result = state.backups.restore(backup_id)
    state.runner.notify()
    state.watch.notify()
    return result
