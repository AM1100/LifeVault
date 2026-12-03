from sqlalchemy import insert, select, update

from app.core.errors import ApiError, missing
from app.database.engine import new_id, timestamp, utcnow
from app.models.tables import data_sources, index_jobs

RUNNING = ("scanning", "parsing")
ACTIVE = ("pending", *RUNNING)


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
                "status",
                "total_files",
                "processed_files",
                "succeeded_files",
                "failed_files",
                "error_message",
            )
        },
        **{key: timestamp(job[key]) for key in ("started_at", "finished_at", "created_at")},
    }


def queue(conn, source_id: str, mode: str) -> dict:
    job_id = new_id()
    conn.execute(
        insert(index_jobs).values(
            id=job_id,
            source_id=source_id,
            mode=mode,
            status="pending",
            created_at=utcnow(),
        )
    )
    return payload(row(conn, job_id))


def requeue_running(conn, source_id: str | None = None) -> None:
    statement = update(index_jobs).where(index_jobs.c.status.in_(RUNNING))
    if source_id is not None:
        statement = statement.where(index_jobs.c.source_id == source_id)
    conn.execute(
        statement.values(
            status="pending",
            started_at=None,
            finished_at=None,
            error_message=None,
            total_files=0,
            processed_files=0,
            succeeded_files=0,
            failed_files=0,
        )
    )


def cancel(conn, job_id: str) -> dict:
    changed = conn.execute(
        update(index_jobs)
        .where(
            index_jobs.c.id == job_id,
            index_jobs.c.status.in_(ACTIVE),
        )
        .values(status="cancelled", finished_at=utcnow())
    )
    current = row(conn, job_id)
    if not changed.rowcount and current["status"] != "cancelled":
        raise ApiError(409, "JOB_NOT_ACTIVE", "Only active jobs can be cancelled.")
    return payload(current)
