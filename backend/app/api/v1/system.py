from fastapi import APIRouter, Request
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1.dependencies import runtime
from app.core.config import VERSION
from app.core.errors import ApiError
from app.models.tables import access_history, assets, data_sources, index_jobs
from app.repositories import jobs
from app.repositories.assets import asset_query, summaries
from app.schemas.output import Health, Stats

router = APIRouter(tags=["system"])


@router.get("/health", response_model=Health)
def health(request: Request):
    try:
        with runtime(request).db.read() as conn:
            conn.exec_driver_sql("SELECT 1 FROM assets_fts LIMIT 1")
    except SQLAlchemyError as exc:
        raise ApiError(503, "DATABASE_UNAVAILABLE", "Database is unavailable.") from exc
    return {"status": "ok", "version": VERSION, "db": "ok", "fts5": True}


@router.get("/stats", response_model=Stats)
def stats(request: Request):
    state = runtime(request)
    visible = assets.join(data_sources)
    active = data_sources.c.enabled.is_(True)
    grouped = (
        select(
            assets.c.category,
            assets.c.index_status,
            func.count(),
            func.sum(assets.c.size_bytes),
        )
        .select_from(visible)
        .where(active)
        .group_by(assets.c.category, assets.c.index_status)
    )
    by_category = dict.fromkeys(("documents", "images", "notes", "code", "other"), 0)
    total, indexed, failed, size = 0, 0, 0, 0
    with state.db.read() as conn:
        for category, status, count, length in conn.execute(grouped):
            total += count
            indexed += count if status == "indexed" else 0
            failed += count if status == "failed" else 0
            size += length
            by_category[category] += count
        active_jobs = conn.scalar(
            select(func.count())
            .select_from(index_jobs)
            .where(index_jobs.c.status.in_(jobs.ACTIVE)),
        )
        recent_added = conn.execute(asset_query().order_by(assets.c.created_at.desc()).limit(10))
        visits = (
            select(
                access_history.c.asset_id,
                func.max(access_history.c.accessed_at).label("last_access"),
            )
            .group_by(access_history.c.asset_id)
            .subquery()
        )
        recent_accessed = conn.execute(
            asset_query()
            .join(
                visits,
                visits.c.asset_id == assets.c.id,
            )
            .order_by(visits.c.last_access.desc())
            .limit(10)
        )
        recent_jobs = conn.execute(
            jobs.query().order_by(index_jobs.c.created_at.desc()).limit(10),
        ).mappings()
        return {
            "total_assets": total,
            "indexed_assets": indexed,
            "failed_assets": failed,
            "total_size_bytes": size,
            "active_jobs": active_jobs,
            "by_category": by_category,
            "recent_added": summaries(conn, recent_added.mappings().all(), state.guard.upload_root),
            "recent_accessed": summaries(
                conn, recent_accessed.mappings().all(), state.guard.upload_root
            ),
            "recent_jobs": [jobs.payload(job) for job in recent_jobs],
        }
