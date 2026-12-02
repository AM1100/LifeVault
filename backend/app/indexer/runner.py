import logging
from threading import Event, Thread
from time import monotonic

from sqlalchemy import select, update

from app.core.errors import ApiError
from app.database.engine import utcnow
from app.extractors.worker import ParseWorker
from app.indexer.scanner import JobStopped, Scanner
from app.models.tables import index_jobs
from app.repositories import jobs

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
            conn.execute(
                update(index_jobs)
                .where(index_jobs.c.status.in_(jobs.RUNNING))
                .values(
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
                select(index_jobs.c.id)
                .where(
                    index_jobs.c.status == "pending",
                )
                .order_by(index_jobs.c.created_at, index_jobs.c.id)
                .limit(1)
            )
        if not pending:
            return None
        with self.db.write() as conn:
            claimed = conn.execute(
                update(index_jobs)
                .where(
                    index_jobs.c.id == pending,
                    index_jobs.c.status == "pending",
                )
                .values(status="scanning", started_at=utcnow())
            )
            return jobs.row(conn, pending) if claimed.rowcount else None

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
            self.scanner.run(job, cancel_if_stopped)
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
                if not failed.rowcount:
                    return
