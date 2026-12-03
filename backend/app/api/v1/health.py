from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1.dependencies import runtime
from app.core.errors import ApiError
from app.health.monitor import incident_view
from app.models.tables import health_incidents

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/overview")
def overview(request: Request):
    try:
        return runtime(request).monitor.overview()
    except SQLAlchemyError:
        raise ApiError(503, "DATABASE_UNAVAILABLE", "Database is unavailable.") from None


@router.post("/check")
def check(request: Request):
    state = runtime(request)
    try:
        state.monitor.check(provider=True)
    except SQLAlchemyError:
        raise ApiError(503, "DATABASE_UNAVAILABLE", "Database is unavailable.") from None
    state.maintenance.notify()
    return overview(request)


@router.get("/incidents")
def listing(
    request: Request,
    active: bool | None = None,
    status: Literal["active", "resolved"] | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
):
    query = select(health_incidents)
    if status is not None:
        active = status == "active"
    if active is not None:
        query = query.where(
            health_incidents.c.resolved_at.is_(None)
            if active
            else health_incidents.c.resolved_at.is_not(None)
        )
    with runtime(request).db.read() as conn:
        total = conn.scalar(select(func.count()).select_from(query.subquery()))
        records = conn.execute(
            query.order_by(health_incidents.c.updated_at.desc(), health_incidents.c.id)
            .limit(limit)
            .offset(offset)
        ).mappings()
        return {"items": [incident_view(row) for row in records], "total": total}
