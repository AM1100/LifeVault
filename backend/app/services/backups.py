import logging
import os
import re
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import closing, contextmanager, nullcontext, suppress
from datetime import datetime
from pathlib import Path
from tempfile import mkstemp
from threading import Lock

from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.automation.events import publish
from app.core.errors import ApiError, missing
from app.core.path_guard import FILE_FLAGS, PathGuard, open_directory_at, parent_fd
from app.database.engine import Database, new_id, timestamp, utcnow
from app.models.tables import backup_records
from app.services.source_policy import reconcile_policy

logger = logging.getLogger(__name__)
FILENAME = re.compile(r"[0-9a-f-]{36}\.sqlite3")
INTEGRITY_ERROR = "The database backup did not pass integrity verification."


def payload(record) -> dict:
    return {**record, "created_at": timestamp(record["created_at"])}


def row(conn, backup_id: str):
    record = (
        conn.execute(select(backup_records).where(backup_records.c.id == backup_id))
        .mappings()
        .first()
    )
    if record is None:
        raise missing("backup")
    return record


def check_integrity(connection: sqlite3.Connection) -> None:
    if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise sqlite3.DatabaseError(INTEGRITY_ERROR)


@contextmanager
def temporary_database(directory: int) -> Iterator[tuple[str, sqlite3.Connection]]:
    fd, path = mkstemp(prefix=".lifevault-backup-", suffix=".tmp", dir=f"/proc/self/fd/{directory}")
    os.close(fd)
    try:
        with closing(sqlite3.connect(path)) as database:
            yield Path(path).name, database
    finally:
        for suffix in ("", "-wal", "-shm", "-journal"):
            with suppress(FileNotFoundError):
                os.unlink(path + suffix)


@contextmanager
def open_backup(directory: int, name: str) -> Iterator[sqlite3.Connection]:
    if not FILENAME.fullmatch(name):
        raise OSError("Invalid backup filename.")
    fd = os.open(name, FILE_FLAGS, dir_fd=directory)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("The backup is not a regular file.")
        with closing(
            sqlite3.connect(f"file:/proc/self/fd/{fd}?mode=ro&immutable=1", uri=True)
        ) as source:
            source.execute("PRAGMA trusted_schema=OFF")
            yield source
    finally:
        os.close(fd)


def build_backup(source: sqlite3.Connection, directory: int) -> dict:
    key = new_id()
    name = f"{key}.sqlite3"
    with temporary_database(directory) as (temporary, destination):
        source.backup(destination, pages=256, sleep=0.005)
        destination.execute("PRAGMA journal_mode=DELETE")
        check_integrity(destination)
        info = os.stat(temporary, dir_fd=directory, follow_symlinks=False)
        os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
    return {
        "id": key,
        "filename": name,
        "size_bytes": info.st_size,
        "integrity_status": "ok",
        "trigger": "manual",
        "error_message": None,
        "created_at": utcnow(),
    }


def prepared_restore(
    source: sqlite3.Connection, live: sqlite3.Connection, candidate: sqlite3.Connection
) -> None:
    source.backup(candidate, pages=256, sleep=0.005)
    with candidate:
        # Keep current credentials, sessions and the catalog of backup files on this host.
        current_users = live.execute(
            "SELECT id, username, password_hash, created_at, updated_at FROM users"
        ).fetchall()
        current_sessions = live.execute(
            "SELECT id, user_id, csrf_token, expires_at, created_at FROM sessions"
        ).fetchall()
        current_backups = live.execute(
            'SELECT id, filename, size_bytes, integrity_status, "trigger", error_message, created_at FROM backup_records'
        ).fetchall()
        candidate.execute("DELETE FROM sessions")
        candidate.execute("DELETE FROM users")
        candidate.execute("DELETE FROM backup_records")
        candidate.executemany("INSERT INTO users VALUES (?, ?, ?, ?, ?)", current_users)
        candidate.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?, ?)", current_sessions)
        candidate.executemany(
            "INSERT INTO backup_records VALUES (?, ?, ?, ?, ?, ?, ?)", current_backups
        )
        # Restore must not renew today's provider budget or a consumed single-use permission.
        current_admissions = live.execute(
            "SELECT request_id, budget_day, tier, trigger_source, status, reserved_tokens, "
            "created_at, expires_at FROM ai_admissions WHERE budget_day >= date('now', '-1 day')"
        ).fetchall()
        candidate.executemany(
            "INSERT INTO ai_admissions VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(request_id) DO UPDATE SET status=excluded.status, expires_at=excluded.expires_at",
            current_admissions,
        )
        breaker = live.execute(
            "SELECT key, cursor, next_run_at, updated_at FROM scheduler_state WHERE key='ai.agy.circuit'"
        ).fetchone()
        candidate.execute("DELETE FROM scheduler_state WHERE key='ai.agy.circuit'")
        if breaker:
            candidate.execute("INSERT INTO scheduler_state VALUES (?, ?, ?, ?)", breaker)
        candidate.execute(
            "UPDATE index_jobs SET status='pending', started_at=NULL, finished_at=NULL, paused_at=NULL, "
            "error_message=NULL, total_files=0, processed_files=0, succeeded_files=0, failed_files=0 "
            "WHERE status IN ('scanning', 'parsing')"
        )
        # The snapshot cannot establish whether a file operation or delivery happened later.
        candidate.execute(
            "UPDATE automation_events SET status='quarantined' WHERE status='pending'"
        )
        candidate.execute(
            "UPDATE automation_action_runs SET status='failed', error_message='AUTOMATION_RESTORE_REVIEW', "
            "finished_at=CURRENT_TIMESTAMP WHERE status IN ('pending', 'retrying')"
        )
        candidate.execute(
            "UPDATE automation_runs SET status='failed', error_message='AUTOMATION_RESTORE_REVIEW', "
            "finished_at=CURRENT_TIMESTAMP WHERE status IN ('queued', 'running')"
        )
        candidate.execute(
            "UPDATE notification_outbox SET status='DELIVERY_UNKNOWN', lease_until=NULL, "
            "updated_at=CURRENT_TIMESTAMP WHERE status IN ('PENDING', 'SENDING')"
        )
        # Keep delivery tombstones that were created after the snapshot.
        sent = live.execute(
            "SELECT id, dedup_key, provider_uuid, recipient, kind, payload_json, "
            "CASE WHEN status='SENDING' THEN 'DELIVERY_UNKNOWN' ELSE status END, attempt_count, "
            "available_at, NULL, last_error, created_at, updated_at, sent_at "
            "FROM notification_outbox WHERE status IN ('SENT', 'SENDING', 'DELIVERY_UNKNOWN') "
            "AND updated_at >= datetime('now', '-7 days')"
        ).fetchall()
        candidate.executemany(
            "INSERT INTO notification_outbox VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(dedup_key) DO UPDATE SET status=excluded.status, "
            "lease_until=NULL, sent_at=excluded.sent_at, attempt_count=excluded.attempt_count",
            sent,
        )
        candidate.execute(
            "UPDATE asset_operations SET status='RECOVERY_REQUIRED', lease_until=NULL, worker_id=NULL, "
            "updated_at=CURRENT_TIMESTAMP WHERE status IN ('PLANNED', 'VALIDATED', 'EXECUTING', 'UNDO_PENDING')"
        )
    check_integrity(candidate)
    if candidate.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise sqlite3.DatabaseError("The backup contains invalid foreign keys.")


class BackupService:
    def __init__(self, db: Database, root: Path, guard: PathGuard, *, restore_barrier=nullcontext):
        self.db = db
        self.root = root
        self.guard = guard
        self.restore_barrier = restore_barrier
        self.lock = Lock()

    @contextmanager
    def directory(self) -> Iterator[int]:
        with parent_fd(self.root, create_missing=True) as (parent, name):
            directory = open_directory_at(parent, name, create_missing=True)
            try:
                yield directory
            finally:
                os.close(directory)

    def listing(self) -> list[dict]:
        with self.db.read() as conn:
            records = conn.execute(
                select(backup_records).order_by(
                    backup_records.c.created_at.desc(),
                    backup_records.c.id.desc(),
                )
            ).mappings()
            return [payload(record) for record in records]

    def create(self, keep_last_n: int) -> dict:
        try:
            with self.lock, self.directory() as directory:
                with self.db.read() as conn:
                    record = build_backup(conn.connection.driver_connection, directory)
                try:
                    with self.db.write() as conn:
                        conn.execute(insert(backup_records).values(**record))
                except BaseException:
                    os.unlink(record["filename"], dir_fd=directory)
                    raise
                self.retain(directory, keep_last_n)
        except (sqlite3.Error, OSError) as exc:
            with suppress(SQLAlchemyError), self.db.write() as conn:
                publish(conn, "backup.failed", f"backup.failed:{new_id()}", {})
            raise ApiError(
                503, "BACKUP_CREATE_FAILED", "Unable to create a database backup."
            ) from exc
        return payload(record)

    def retain(self, directory: int, keep_last_n: int) -> None:
        with self.db.write() as conn:
            records = conn.execute(
                select(backup_records.c.id, backup_records.c.filename)
                .order_by(
                    backup_records.c.created_at.desc(),
                    backup_records.c.id.desc(),
                )
                .offset(keep_last_n)
            ).all()
            for backup_id, filename in records:
                if FILENAME.fullmatch(filename):
                    try:
                        with suppress(FileNotFoundError):
                            os.unlink(filename, dir_fd=directory)
                    except OSError:
                        logger.warning("Unable to prune an old database backup.")
                        continue
                conn.execute(delete(backup_records).where(backup_records.c.id == backup_id))

    def verify(self, backup_id: str) -> dict:
        with self.lock:
            with self.db.read() as conn:
                record = row(conn, backup_id)
            status, error = "ok", None
            try:
                with (
                    self.directory() as directory,
                    open_backup(directory, record["filename"]) as source,
                ):
                    check_integrity(source)
            except (sqlite3.Error, OSError):
                status, error = "failed", INTEGRITY_ERROR
            with self.db.write() as conn:
                conn.execute(
                    update(backup_records)
                    .where(backup_records.c.id == backup_id)
                    .values(
                        integrity_status=status,
                        error_message=error,
                    )
                )
                return payload(row(conn, backup_id))

    def restore(self, backup_id: str) -> dict:
        with self.lock:
            with self.db.read() as conn:
                record = row(conn, backup_id)
            try:
                with (
                    self.directory() as directory,
                    open_backup(directory, record["filename"]) as source,
                ):
                    check_integrity(source)
                    with self.restore_barrier():
                        return self.restore_verified(source, directory)
            except (sqlite3.Error, OSError) as exc:
                raise ApiError(
                    409, "BACKUP_RESTORE_FAILED", "The database backup could not be restored."
                ) from exc

    def restore_verified(self, source: sqlite3.Connection, directory: int) -> dict:
        with self.db.maintenance(), closing(sqlite3.connect(self.db.path)) as live:
            expected = live.execute("SELECT version_num FROM alembic_version").fetchall()
            if source.execute("SELECT version_num FROM alembic_version").fetchall() != expected:
                raise ApiError(
                    409, "BACKUP_INCOMPATIBLE", "The backup uses a different database revision."
                )
            safety = build_backup(live, directory)
            try:
                with live:
                    live.execute(
                        'INSERT INTO backup_records (id, filename, size_bytes, integrity_status, "trigger", error_message, created_at) '
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            *[
                                safety[key]
                                for key in (
                                    "id",
                                    "filename",
                                    "size_bytes",
                                    "integrity_status",
                                    "trigger",
                                    "error_message",
                                )
                            ],
                            datetime.isoformat(safety["created_at"], sep=" "),
                        ),
                    )
            except BaseException:
                os.unlink(safety["filename"], dir_fd=directory)
                raise
            with temporary_database(directory) as (temporary, candidate):
                prepared_restore(source, live, candidate)
                with candidate:
                    candidate.execute("DELETE FROM feishu_sessions")
                    candidate.execute(
                        "UPDATE feishu_events SET payload_json=NULL, effect_ref_json=NULL, "
                        "status='needs_review', finished_at=CURRENT_TIMESTAMP, "
                        "updated_at=CURRENT_TIMESTAMP, lease_until=NULL, error_code='FEISHU_RESTORED' "
                        "WHERE status IN ('queued','retry_wait','processing')"
                    )
                staged_db = Database(Path(f"/proc/self/fd/{directory}") / temporary)
                try:
                    reconcile_policy(staged_db, self.guard)
                finally:
                    staged_db.engine.dispose()
                candidate.backup(live, pages=256, sleep=0.005)
        return {
            "restored": True,
            "pre_restore_backup": payload(safety),
            "safety_backup_id": safety["id"],
        }
