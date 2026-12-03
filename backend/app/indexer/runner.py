import logging
from threading import Event, Thread
from time import monotonic

from sqlalchemy import func, select, update

from app.ai.agy_client import AgyClient
from app.ai.embedder import TextModels
from app.ai.embedding_jobs import queue_photo_backfill, run_embeddings
from app.ai.ocr_jobs import initialize_catalog, run_ocr
from app.ai.organize_jobs import run_organize
from app.automation.engine import Engine
from app.automation.events import publish_for_job
from app.automation.schedule import schedule_daily
from app.core.errors import ApiError
from app.core.source_mount import MountProblem
from app.database.engine import new_id, utcnow
from app.extractors.ocr import OCRWorker
from app.extractors.worker import ParseWorker
from app.indexer.leases import (
    CURRENT,
    HEARTBEAT_SECONDS,
    LEASE,
    heartbeat,
    ownership,
    recover_stalled,
)
from app.indexer.scanner import JobStopped, Scanner
from app.models.tables import assets, data_sources, index_jobs
from app.repositories import jobs, sources
from app.services.duplicates import duplicate_hashes, eligible_assets

logger = logging.getLogger(__name__)


class JobRunner:
    def __init__(self, db, config, guard):
        self.db = db
        self.worker_id = new_id()
        self.parser = ParseWorker(config.parse_timeout_seconds)
        self.ocr_worker = OCRWorker(config.parse_timeout_seconds)
        self.text_models = TextModels(config.models_dir)
        self.agy = AgyClient(config, db)
        self.scanner = Scanner(db, config, guard, self.parser)
        self.automation = Engine(db, config, guard)
        self.stop_signal = Event()
        self.work = Event()
        self.thread = Thread(target=self.run, name="lifevault-indexer", daemon=True)

    def start(self):
        with self.db.write() as conn:
            initialize_catalog(conn)
            recover_stalled(conn, utcnow())
            jobs.requeue_running(conn, unowned_only=True)
            queue_photo_backfill(conn)
        self.scanner.prune_thumbnails()
        self.thread.start()

    def notify(self):
        self.work.set()

    def stop(self):
        self.stop_signal.set()
        self.work.set()
        self.thread.join()

    def run(self):
        next_schedule = 0.0
        try:
            while not self.stop_signal.is_set():
                self.work.clear()
                try:
                    moment = monotonic()
                    if moment >= next_schedule:
                        next_schedule = moment + 60
                        schedule_daily(self.db, utcnow())
                    automated = self.automation.step()
                    job = self.claim()
                    if job:
                        token = CURRENT.set((job["id"], job["worker_id"], job["fence"]))
                        try:
                            self.execute(job)
                            self.report_job_failure(job)
                        finally:
                            CURRENT.reset(token)
                            with self.db.write() as conn:
                                conn.execute(
                                    update(index_jobs)
                                    .where(
                                        index_jobs.c.id == job["id"],
                                        *ownership(job),
                                        index_jobs.c.status.not_in(jobs.RUNNING),
                                    )
                                    .values(worker_id=None, lease_until=None)
                                )
                    if job or automated:
                        continue
                except Exception:
                    logger.error("The index runner could not access its queue.")
                self.work.wait(1)
        finally:
            self.parser.stop()
            self.ocr_worker.stop()

    def claim(self):
        with self.db.read() as conn:
            pending = conn.scalar(
                select(index_jobs.c.id).where(index_jobs.c.status == "pending").limit(1)
            )
        if pending is None:
            return None
        with self.db.write() as conn:
            now = utcnow()
            next_id = (
                select(index_jobs.c.id)
                .where(index_jobs.c.status == "pending")
                .order_by(
                    index_jobs.c.priority,
                    index_jobs.c.created_at,
                    index_jobs.c.id,
                )
                .limit(1)
                .scalar_subquery()
            )
            claimed = conn.scalar(
                update(index_jobs)
                .where(index_jobs.c.id == next_id)
                .values(
                    status="scanning",
                    started_at=now,
                    worker_id=self.worker_id,
                    fence=index_jobs.c.fence + 1,
                    heartbeat_at=now,
                    lease_until=now + LEASE,
                )
                .returning(index_jobs.c.id)
            )
            return jobs.row(conn, claimed) if claimed else None

    def execute(self, job):
        last_checked = 0.0
        last_heartbeat = monotonic()

        def cancel_if_stopped():
            nonlocal last_checked, last_heartbeat
            if self.stop_signal.is_set():
                raise JobStopped
            now = monotonic()
            if now - last_checked >= 0.1:
                with self.db.read() as conn:
                    self.scanner.require_running(conn, job["id"])
                last_checked = now
            if now - last_heartbeat >= HEARTBEAT_SECONDS:
                with self.db.write() as conn:
                    if not heartbeat(conn, job):
                        raise JobStopped
                last_heartbeat = now

        try:
            if job["job_type"] in {"scan", "reindex"}:
                self.scanner.run(job, cancel_if_stopped)
            elif job["job_type"] == "dedup":
                self.run_dedup(job)
            elif job["job_type"] == "embed_text":
                run_embeddings(self, job, cancel_if_stopped)
            elif job["job_type"] == "ocr":
                run_ocr(self, job, cancel_if_stopped)
            elif job["job_type"] == "ai_organize":
                run_organize(self, job, cancel_if_stopped)
            else:
                raise ApiError(
                    409,
                    "JOB_TYPE_UNAVAILABLE",
                    "This job type requires an AI engine that is not available.",
                )
        except JobStopped:
            return
        except Exception as exc:
            message = exc.message if isinstance(exc, ApiError) else "Unable to complete indexing."
            if not isinstance(exc, ApiError):
                logger.error("An indexing job could not complete.")
            with self.db.write() as conn:
                failed = conn.execute(
                    update(index_jobs)
                    .where(
                        index_jobs.c.id == job["id"],
                        index_jobs.c.status.in_(jobs.RUNNING),
                        *ownership(job),
                    )
                    .values(status="failed", error_message=message, finished_at=utcnow())
                )
                if failed.rowcount and job["job_type"] == "ocr":
                    jobs.interrupt_ocr(conn, job["id"], "failed", message)
                if failed.rowcount and isinstance(exc, MountProblem):
                    conn.execute(
                        update(data_sources)
                        .where(
                            data_sources.c.id == job["source_id"],
                        )
                        .values(status=exc.source_status, last_error=exc.message)
                    )
                    publish_for_job(
                        conn,
                        job["id"],
                        "storage.unavailable",
                        f"storage.unavailable:{job['id']}",
                        {
                            "source_id": job["source_id"],
                            "storage_status": exc.source_status,
                        },
                    )

    def report_job_failure(self, job):
        with self.db.read() as conn:
            failed = conn.scalar(select(index_jobs.c.status).where(index_jobs.c.id == job["id"]))
        if failed != "failed":
            return
        with self.db.write() as conn:
            publish_for_job(
                conn,
                job["id"],
                "task.failed",
                f"task.failed:{job['id']}",
                {"job_id": job["id"], "source_id": job["source_id"]},
            )

    def run_dedup(self, job):
        with self.db.write() as conn:
            self.scanner.require_running(conn, job["id"])
            sources.require_enabled(sources.row(conn, job["source_id"]))
            eligible = eligible_assets(job["source_id"])
            duplicates = eligible.where(assets.c.sha256.in_(duplicate_hashes(eligible)))
            count = conn.scalar(select(func.count()).select_from(duplicates.subquery()))
            conn.execute(
                update(index_jobs)
                .where(index_jobs.c.id == job["id"])
                .values(
                    status="completed",
                    finished_at=utcnow(),
                    total_files=count,
                    processed_files=count,
                    succeeded_files=count,
                )
            )
