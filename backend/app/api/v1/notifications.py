from typing import Annotated

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, select

from app.api.v1.dependencies import runtime
from app.database.engine import utcnow
from app.models.tables import notification_outbox
from app.notifications.brief import brief
from app.notifications.outbox import enqueue_brief, public
from app.repositories.settings import preferences
from app.schemas.input import Identifier, Input

router = APIRouter(prefix="/notifications", tags=["notifications"])


class BriefRequest(Input):
    chat_id: Identifier | None = None


@router.get("/outbox")
def listing(
    request: Request,
    status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
):
    query = select(notification_outbox)
    if status:
        query = query.where(notification_outbox.c.status == status)
    with runtime(request).db.read() as conn:
        total = conn.scalar(select(func.count()).select_from(query.subquery()))
        rows = conn.execute(
            query.order_by(notification_outbox.c.created_at.desc(), notification_outbox.c.id)
            .limit(limit)
            .offset(offset)
        ).mappings()
        return {"items": [public(row) for row in rows], "total": total}


@router.post("/brief/preview")
def preview(request: Request):
    with runtime(request).db.read() as conn:
        return brief(conn, utcnow(), preferences(conn))


@router.post("/brief/send", status_code=202)
def send(request: Request, body: BriefRequest | None = None):
    state = runtime(request)
    with state.db.write() as conn:
        ids = enqueue_brief(
            conn, state.config, preferences(conn), utcnow(), body.chat_id if body else None
        )
    state.maintenance.notify()
    return {
        "queued": bool(ids),
        "outbox_id": ids[0] if ids else None,
        "ids": ids,
        "count": len(ids),
    }
