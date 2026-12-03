import logging
from threading import Event, Thread
from time import monotonic

from sqlalchemy import func, select, update

from app.core.errors import ApiError
from app.core.source_mount import MountProblem
from app.database.engine import utcnow
from app.extractors.worker import ParseWorker
from app.indexer.scanner import JobStopped, Scanner
from app.models.tables import assets, data_sources, index_jobs
from app.repositories import jobs, sources
from app.services.duplicates import duplicate_hashes, eligible_assets

logger = logging.getLogger(__name__)


class JobRunner:
    def __init__(self, db, config, guard):
        self.db = db
        self.parser = ParseWorker(config.parse_timeout_seconds)
        self.scanner = Scanner(db, config, guard, self.parser)
        self.stop_signal = Event()
        self.work = Event()
        self.thread = Thread(target=self.run, name="lifevault-indexer", daemon=True)

    def start(self):
        with self.db.write() as conn:
            jobs.requeue_running(conn)
        self.scanner.prune_thumbnails()
        self.thread.start()

    def notify(self):
        self.work.set()

    def stop(self):
        self.stop_signal.set()
        self.work.set()
        self.thread.join()

    def run(self):
        try:
            while not self.stop_signal.is_set():
                self.work.clear()
                try:
                    job = self.claim()
                    if job:
                        self.execute(job)
                        continue
                except Exception:
                    logger.error("The index runner could not access its queue.")
                self.work.wait(1)
        finally:
            self.parser.stop()

    def claim(self):
        with self.db.read() as conn:
            pending = conn.scalar(
                select(index_jobs.c.id).where(index_jobs.c.status == "pending").limit(1)
            )
        if pending is None:
            return None
        with self.db.write() as conn:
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
                .values(status="scanning", started_at=utcnow())
                .returning(index_jobs.c.id)
            )
            return jobs.row(conn, claimed) if claimed else None

    def execute(self, job):
        last_checked = 0.0

        def cancel_if_stopped():
            nonlocal last_checked
            if self.stop_signal.is_set():
                raise JobStopped
            now = monotonic()
            if now - last_checked >= 0.1:
                with self.db.read() as conn:
                    self.scanner.require_running(conn, job["id"])
                last_checked = now

        try:
            if job["job_type"] in {"scan", "reindex"}:
                self.scanner.run(job, cancel_if_stopped)
            elif job["job_type"] == "dedup":
                self.run_dedup(job)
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
                    )
                    .values(status="failed", error_message=message, finished_at=utcnow())
                )
                if failed.rowcount and isinstance(exc, MountProblem):
                    conn.execute(
                        update(data_sources)
                        .where(
                            data_sources.c.id == job["source_id"],
                        )
                        .values(status=exc.source_status, last_error=exc.message)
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
