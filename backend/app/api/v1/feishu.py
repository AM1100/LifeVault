from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import Field, StrictBool, StrictInt, model_validator
from sqlalchemy import select

from app.api.v1.dependencies import Page, PageSize, runtime
from app.core.errors import ApiError
from app.database.engine import timestamp
from app.feishu.contracts import AUDIT_STATUSES, INTENTS
from app.models.tables import feishu_audit_logs
from app.repositories.assets import page_response, paginate
from app.repositories.settings import save
from app.schemas.input import Patch

router = APIRouter(prefix="/feishu", tags=["feishu"])


class FeishuPatch(Patch):
    feishu_enabled_override: StrictBool | None = None
    auto_archive_reply: StrictBool | None = None
    save_text_as_note: StrictBool | None = None
    max_return_file_mb: Annotated[StrictInt | None, Field(ge=1, le=30)] = None

    @model_validator(mode="after")
    def valid_update(self):
        updates = self.model_dump(exclude_unset=True)
        if not updates or any(
            value is None and key != "feishu_enabled_override" for key, value in updates.items()
        ):
            raise ValueError("Provide at least one valid Feishu preference.")
        return self


@router.get("/status")
def status(request: Request):
    return runtime(request).feishu.status()


@router.get("/settings")
def settings(request: Request):
    return runtime(request).feishu.settings()


@router.patch("/settings")
def patch_settings(request: Request, body: FeishuPatch):
    state = runtime(request)
    updates = body.model_dump(exclude_unset=True)
    with state.db.write() as conn:
        save(conn, updates)
    if "feishu_enabled_override" in updates:
        state.feishu.notify()
    return state.feishu.settings()


def masked(value):
    return "••••" + (value[-4:] if len(value) > 8 else "")


@router.get("/logs")
def logs(
    request: Request,
    page: Page = 1,
    page_size: PageSize = 25,
    direction: str | None = None,
    status: str | None = None,
    intent: str | None = None,
):
    table = feishu_audit_logs
    query = select(table).order_by(table.c.created_at.desc(), table.c.id.desc())
    for column, value, allowed in (
        (table.c.direction, direction, {"inbound", "outbound"}),
        (table.c.status, status, AUDIT_STATUSES),
        (table.c.intent, intent, INTENTS),
    ):
        if value is not None:
            if value not in allowed:
                raise ApiError(422, "VALIDATION_ERROR", "Invalid Feishu audit filter.")
            query = query.where(column == value)
    with runtime(request).db.read() as conn:
        rows, total = paginate(query, conn, page, page_size)
    items = [
        {
            **{
                key: row[key]
                for key in (
                    "id",
                    "direction",
                    "message_type",
                    "intent",
                    "asset_id",
                    "filename",
                    "status",
                    "error_message",
                )
            },
            "chat_id_masked": masked(row["chat_id"]),
            "open_id_masked": masked(row["open_id"]),
            "created_at": timestamp(row["created_at"]),
        }
        for row in rows
    ]
    return page_response(items, total, page, page_size)
