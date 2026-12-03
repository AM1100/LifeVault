from sqlalchemy import insert, literal, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.core.errors import ApiError, missing
from app.database.engine import new_id, timestamp, utcnow
from app.models.tables import (
    asset_contents,
    data_sources,
    index_jobs,
    ocr_job_assets,
    organize_job_assets,
)

RUNNING = ("scanning", "parsing")
ACTIVE = ("pending", *RUNNING)
CANCELLABLE = (*ACTIVE, "paused")
PRIORITY = {
    "scan": 0,
    "reindex": 0,
    "dedup": 1,
    "ocr": 2,
    "embed_text": 3,
    "embed_image": 4,
    "ai_organize": 4,
}
PENDING_VALUES = {
    "status": "pending",
    "started_at": None,
    "finished_at": None,
    "paused_at": None,
    "error_message": None,
    "total_files": 0,
    "processed_files": 0,
    "succeeded_files": 0,
    "failed_files": 0,
}


def query():
    return select(index_jobs, data_sources.c.name.label("source_name")).join(data_sources)


def row(conn, job_id: str):
    found = conn.execute(query().where(index_jobs.c.id == job_id)).mappings().first()
    if found is None:
        raise missing("job")
    return found


def payload(job) -> dict:
    return {
        **{
            key: job[key]
            for key in (
                "id",
                "source_id",
                "source_name",
                "mode",
                "job_type",
                "priority",
                "status",
                "total_files",
                "processed_files",
                "succeeded_files",
                "failed_files",
                "error_message",
            )
        },
        **{
            key: timestamp(job[key])
            for key in ("started_at", "finished_at", "paused_at", "created_at")
        },
    }


def pending(conn, source_id: str, job_type: str):
    return (
        conn.execute(
            select(index_jobs)
            .where(
                index_jobs.c.source_id == source_id,
                index_jobs.c.job_type == job_type,
                index_jobs.c.status == "pending",
            )
            .order_by(index_jobs.c.created_at, index_jobs.c.id)
            .limit(1),
        )
        .mappings()
        .first()
    )


def upgrade_mode(conn, existing, requested: str) -> None:
    if requested == "full" and existing["mode"] != "full":
        conn.execute(
            update(index_jobs).where(index_jobs.c.id == existing["id"]).values(mode="full")
        )


def queue(conn, source_id: str, mode: str, *, job_type: str = "scan") -> dict:
    if job_type == "reindex":
        mode = "full"
    if existing := pending(conn, source_id, job_type):
        upgrade_mode(conn, existing, mode)
        return payload(row(conn, existing["id"]))
    job_id = new_id()
    conn.execute(
        insert(index_jobs).values(
            id=job_id,
            source_id=source_id,
            mode=mode,
            status="pending",
            job_type=job_type,
            priority=PRIORITY[job_type],
            created_at=utcnow(),
        )
    )
    return payload(row(conn, job_id))


def transfer_targets(conn, current_id: str, next_id: str, job_type: str) -> None:
    table = {"ocr": ocr_job_assets, "ai_organize": organize_job_assets}.get(job_type)
    if table is not None and current_id != next_id:
        conn.execute(
            sqlite_insert(table)
            .from_select(
                ["job_id", "asset_id"],
                select(literal(next_id), table.c.asset_id).where(table.c.job_id == current_id),
            )
            .on_conflict_do_nothing()
        )


def interrupt_ocr(conn, job_id: str, status: str, error: str | None = None) -> None:
    targets = select(ocr_job_assets.c.asset_id).where(ocr_job_assets.c.job_id == job_id)
    conn.execute(
        update(asset_contents)
        .where(
            asset_contents.c.asset_id.in_(targets),
            asset_contents.c.ocr_status.in_(("pending", "running")),
        )
        .values(ocr_status=status, ocr_error=error, ocr_updated_at=utcnow())
    )


def requeue_running(conn, source_id: str | None = None, *, unowned_only=False) -> None:
    statement = select(index_jobs).where(index_jobs.c.status.in_(RUNNING))
    if source_id is not None:
        statement = statement.where(index_jobs.c.source_id == source_id)
    if unowned_only:
        statement = statement.where(index_jobs.c.worker_id.is_(None))
    for current in conn.execute(statement).mappings().all():
        target = update(index_jobs).where(index_jobs.c.id == current["id"])
        if existing := pending(conn, current["source_id"], current["job_type"]):
            upgrade_mode(conn, existing, current["mode"])
            transfer_targets(conn, current["id"], existing["id"], current["job_type"])
            conn.execute(
                target.values(
                    status="cancelled",
                    finished_at=utcnow(),
                    error_message="A queued job will continue this work.",
                )
            )
        else:
            conn.execute(target.values(**PENDING_VALUES))
        if current["job_type"] == "ocr":
            interrupt_ocr(conn, current["id"], "pending")


def pause(conn, job_id: str) -> dict:
    current = row(conn, job_id)
    if current["status"] == "paused":
        return payload(current)
    if current["status"] not in ACTIVE:
        raise ApiError(409, "JOB_NOT_PAUSABLE", "Only queued or running jobs can be paused.")
    conn.execute(
        update(index_jobs)
        .where(index_jobs.c.id == job_id)
        .values(
            status="paused",
            paused_at=utcnow(),
        )
    )
    if current["job_type"] == "ocr":
        interrupt_ocr(conn, job_id, "pending")
    return payload(row(conn, job_id))


def resume(conn, job_id: str) -> dict:
    current = row(conn, job_id)
    if current["status"] != "paused":
        raise ApiError(409, "JOB_NOT_PAUSED", "Only paused jobs can be resumed.")
    if pending(conn, current["source_id"], current["job_type"]):
        raise ApiError(409, "JOB_ALREADY_QUEUED", "Equivalent work is already queued.")
    conn.execute(update(index_jobs).where(index_jobs.c.id == job_id).values(**PENDING_VALUES))
    return payload(row(conn, job_id))


def cancel(conn, job_id: str) -> dict:
    changed = conn.execute(
        update(index_jobs)
        .where(
            index_jobs.c.id == job_id,
            index_jobs.c.status.in_(CANCELLABLE),
        )
        .values(status="cancelled", paused_at=None, finished_at=utcnow())
    )
    current = row(conn, job_id)
    if not changed.rowcount and current["status"] != "cancelled":
        raise ApiError(
            409, "JOB_NOT_ACTIVE", "Only queued, running or paused jobs can be cancelled."
        )
    if changed.rowcount and current["job_type"] == "ocr":
        interrupt_ocr(conn, job_id, "cancelled")
    return payload(current)
