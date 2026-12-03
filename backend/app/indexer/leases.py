"""Fenced worker leases tied to actual progress checkpoints."""

from contextvars import ContextVar
from datetime import timedelta

from sqlalchemy import select, update

from app.automation.events import publish_for_job
from app.database.engine import utcnow
from app.models.tables import index_jobs
from app.repositories import jobs

LEASE = timedelta(seconds=180)
HEARTBEAT_SECONDS = 5
CURRENT = ContextVar("lifevault_job_lease", default=None)
REPLAY_SAFE = frozenset({"scan", "reindex", "dedup", "ocr", "embed_text"})


def ownership(job):
    return index_jobs.c.worker_id == job["worker_id"], index_jobs.c.fence == job["fence"]


def heartbeat(conn, job, now=None):
    now = now or utcnow()
    result = conn.execute(
        update(index_jobs)
        .where(
            index_jobs.c.id == job["id"],
            index_jobs.c.status.in_(jobs.RUNNING),
            *ownership(job),
        )
        .values(heartbeat_at=now, lease_until=now + LEASE)
    )
    return result.rowcount == 1


def stalled_jobs(conn, now):
    rows = (
        conn.execute(
            select(index_jobs).where(
                index_jobs.c.status.in_(jobs.RUNNING),
                index_jobs.c.lease_until.is_not(None),
                index_jobs.c.lease_until <= now,
            )
        )
        .mappings()
        .all()
    )
    return rows


def recover_stalled(conn, now):
    stalled = stalled_jobs(conn, now)
    for row in stalled:
        retry = row["retry_count"] + 1
        existing = jobs.pending(conn, row["source_id"], row["job_type"])
        values = {"status": "failed", "finished_at": now, "error_message": "TASK_HEARTBEAT_EXPIRED"}
        if row["job_type"] in REPLAY_SAFE and retry <= row["max_retries"]:
            if existing:
                jobs.transfer_targets(conn, row["id"], existing["id"], row["job_type"])
                values = {
                    "status": "cancelled",
                    "finished_at": now,
                    "error_message": "TASK_HEARTBEAT_EXPIRED",
                }
            else:
                values = {**jobs.PENDING_VALUES}
        changed = conn.execute(
            update(index_jobs)
            .where(
                index_jobs.c.id == row["id"],
                *ownership(row),
                index_jobs.c.status.in_(jobs.RUNNING),
            )
            .values(
                **values,
                retry_count=retry,
                fence=row["fence"] + 1,
                worker_id=None,
                heartbeat_at=None,
                lease_until=None,
            )
        )
        if not changed.rowcount:
            continue
        if row["job_type"] == "ocr":
            jobs.interrupt_ocr(
                conn,
                row["id"],
                "pending" if values["status"] in ("pending", "cancelled") else "failed",
            )
        publish_for_job(
            conn,
            row["id"],
            "task.stalled",
            f"task.stalled:{row['id']}:{row['fence']}",
            {
                "job_id": row["id"],
                "source_id": row["source_id"],
                "resource_status": "stalled",
            },
        )
    return stalled
