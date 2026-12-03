import json
from pathlib import Path

from sqlalchemy import func, insert, select, update

from app.core.errors import ApiError, missing
from app.core.path_guard import excluded
from app.database.engine import new_id, timestamp, utcnow
from app.models.tables import assets, data_sources, index_jobs
from app.repositories import jobs
from app.repositories.settings import preferences


def row(conn, source_id: str):
    found = (
        conn.execute(select(data_sources).where(data_sources.c.id == source_id)).mappings().first()
    )
    if found is None:
        raise missing("source")
    return found


def create(
    conn,
    root: Path,
    name: str,
    *,
    exclude_patterns=(),
    watch_enabled: bool = False,
    require_sentinel: bool = False,
):
    source_id = new_id()
    now = utcnow()
    conn.execute(
        insert(data_sources).values(
            id=source_id,
            name=name,
            root_path=str(root),
            watch_enabled=watch_enabled,
            require_sentinel=require_sentinel,
            exclude_patterns_json=json.dumps(exclude_patterns),
            created_at=now,
            updated_at=now,
        )
    )
    return row(conn, source_id)


def by_root(conn, root: Path):
    return (
        conn.execute(
            select(data_sources).where(data_sources.c.root_path == str(root)),
        )
        .mappings()
        .first()
    )


def payload(source, asset_count: int) -> dict:
    return {
        **{
            key: source[key]
            for key in (
                "id",
                "name",
                "root_path",
                "enabled",
                "watch_enabled",
                "status",
                "require_sentinel",
                "last_error",
            )
        },
        "exclude_patterns": json.loads(source["exclude_patterns_json"]),
        "asset_count": asset_count,
        "last_scanned_at": timestamp(source["last_scanned_at"]),
        "created_at": timestamp(source["created_at"]),
    }


def listing(conn) -> list[dict]:
    totals = (
        select(
            assets.c.source_id,
            func.count().label("asset_count"),
        )
        .group_by(assets.c.source_id)
        .subquery()
    )
    query = (
        select(data_sources, func.coalesce(totals.c.asset_count, 0).label("asset_count"))
        .join(
            totals,
            data_sources.c.id == totals.c.source_id,
            isouter=True,
        )
        .order_by(data_sources.c.created_at, data_sources.c.id)
    )
    return [payload(item, item["asset_count"]) for item in conn.execute(query).mappings()]


def count(conn, source_id: str) -> int:
    return conn.scalar(
        select(func.count()).select_from(assets).where(assets.c.source_id == source_id)
    )


def require_enabled(source) -> None:
    if not source["enabled"]:
        raise ApiError(403, "SOURCE_DISABLED", "The data source is disabled.")


def policy(conn, guard, source):
    require_enabled(source)
    root = guard.source(source["root_path"], registered=True)
    return root, patterns(conn, source)


def patterns(conn, source):
    return (
        json.loads(source["exclude_patterns_json"]) + preferences(conn)["exclude_patterns_global"]
    )


def cancel_active(conn, source_id: str | None = None):
    query = update(index_jobs).where(index_jobs.c.status.in_(jobs.CANCELLABLE))
    if source_id is not None:
        query = query.where(index_jobs.c.source_id == source_id)
    interrupted = select(index_jobs.c.id).where(
        index_jobs.c.status.in_(jobs.CANCELLABLE),
        index_jobs.c.job_type == "ocr",
    )
    if source_id is not None:
        interrupted = interrupted.where(index_jobs.c.source_id == source_id)
    ids = conn.scalars(interrupted).all()
    conn.execute(query.values(status="cancelled", finished_at=utcnow(), paused_at=None))
    for job_id in ids:
        jobs.interrupt_ocr(conn, job_id, "cancelled")


def stale_paths(conn, source, guard) -> list[str]:
    patterns_for_source = patterns(conn, source)
    records = conn.execute(
        select(assets.c.id, assets.c.relative_path).where(
            assets.c.source_id == source["id"],
        )
    )
    root = Path(source["root_path"])
    stale = []
    for asset_id, relative in records:
        if excluded(Path(relative), patterns_for_source):
            stale.append(asset_id)
            continue
        try:
            guard.target(root, relative, patterns_for_source)
        except ApiError as exc:
            if exc.status in {400, 403}:
                stale.append(asset_id)
    return stale
