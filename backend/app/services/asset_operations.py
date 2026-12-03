"""Durable, managed-only archive and undo with physical proof before retirement."""

import errno
import hashlib
import json
import logging
import os
import stat
from contextlib import ExitStack, contextmanager, suppress
from datetime import timedelta
from itertools import count
from pathlib import Path
from threading import RLock

from sqlalchemy import insert, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.automation.rules import canonical
from app.core.errors import ApiError, missing
from app.core.organize_paths import INBOX, path_parts
from app.core.path_guard import excluded, parent_fd
from app.core.source_mount import mount_identity
from app.database.engine import new_id, timestamp, utcnow
from app.inbox.ingest import require_mount
from app.models.tables import asset_operations as operations
from app.models.tables import (
    assets,
    audit_events,
    automation_action_runs,
    automation_runs,
    scheduler_state,
)
from app.repositories import jobs, sources
from app.repositories.settings import preferences
from app.services import organize

LOCK = RLock()
ACTIVE = ("PLANNED", "VALIDATED", "EXECUTING", "RECOVERY_REQUIRED", "UNDO_PENDING")
LEASE = timedelta(minutes=10)
logger = logging.getLogger(__name__)


def get(conn, operation_id):
    row = conn.execute(select(operations).where(operations.c.id == operation_id)).mappings().first()
    if row is None:
        raise missing("operation")
    return row


def checkpoint(conn, operation_id):
    value = conn.scalar(
        select(scheduler_state.c.cursor).where(scheduler_state.c.key == f"operation:{operation_id}")
    )
    return json.loads(value) if value else {}


def save_checkpoint(conn, operation_id, meta):
    values = {"cursor": canonical(meta), "updated_at": utcnow()}
    conn.execute(
        sqlite_insert(scheduler_state)
        .values(key=f"operation:{operation_id}", **values)
        .on_conflict_do_update(index_elements=["key"], set_=values)
    )


def audit(conn, row, status, meta, error=None):
    rule_id = (
        conn.scalar(
            select(automation_runs.c.rule_id)
            .join(
                automation_action_runs,
                automation_action_runs.c.run_id == automation_runs.c.id,
            )
            .where(automation_action_runs.c.id == row["action_run_id"])
        )
        if row["action_run_id"]
        else None
    )
    conn.execute(
        insert(audit_events).values(
            id=new_id(),
            event_type=f"operation.{status.lower()}",
            actor_type=meta.get(
                "actor", "automation_rule" if row["action_run_id"] else "background_task"
            ),
            asset_id=row["asset_id"],
            operation_id=row["id"],
            rule_id=rule_id,
            detail_json=canonical(
                {"status": status, "operation_type": row["operation_type"], "error_code": error}
            ),
            created_at=utcnow(),
        )
    )


def conflict():
    return ApiError(
        409, "OPERATION_UNDO_CONFLICT", "The original path, content, or operation has changed."
    )


def entry(fd, name):
    try:
        return os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None


def identity(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def check_digest(fd, name, row):
    before = entry(fd, name)
    if before is None:
        raise FileNotFoundError(name)
    if not stat.S_ISREG(before.st_mode):
        raise ApiError(403, "UNSAFE_ORGANIZE_PATH", "The managed path must be a regular file.")
    if before.st_size != row["size_bytes"]:
        raise ApiError(
            409, "OPERATION_HASH_MISMATCH", "The file no longer matches the recorded size."
        )
    digest = hashlib.sha256()
    with os.fdopen(
        os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb"
    ) as stream:
        if identity(os.fstat(stream.fileno())) != identity(before):
            raise ApiError(409, "OPERATION_FILE_CHANGED", "The managed file changed.")
        while chunk := stream.read(256 * 1024):
            digest.update(chunk)
        after = os.fstat(stream.fileno())
    if (
        identity(after) != identity(before)
        or after.st_ctime_ns != before.st_ctime_ns
        or not os.path.samestat(after, entry(fd, name) or before)
        or digest.hexdigest() != row["sha256"]
    ):
        raise ApiError(
            409, "OPERATION_HASH_MISMATCH", "The file no longer matches its recorded hash."
        )
    return after


def same_link(src, name, dest, temporary):
    os.link(name, temporary, src_dir_fd=src, dst_dir_fd=dest, follow_symlinks=False)


def stage_file(src, name, dest, temporary, source_info):
    try:
        same_link(src, name, dest, temporary)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        # The incomplete file is always on the destination filesystem.
        try:
            with os.fdopen(
                os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=src), "rb"
            ) as original:
                if identity(os.fstat(original.fileno())) != identity(source_info):
                    raise ApiError(409, "OPERATION_FILE_CHANGED", "The source file changed.")
                with os.fdopen(
                    os.open(
                        temporary,
                        os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY,
                        0o600,
                        dir_fd=dest,
                    ),
                    "wb",
                ) as output:
                    remaining = source_info.st_size
                    while remaining and (chunk := original.read(min(remaining, 256 * 1024))):
                        output.write(chunk)
                        remaining -= len(chunk)
                    if remaining or original.read(1):
                        raise ApiError(
                            409, "OPERATION_FILE_CHANGED", "The source file size changed."
                        )
                    output.flush()
                    os.fsync(output.fileno())
                os.utime(
                    temporary,
                    ns=(source_info.st_atime_ns, source_info.st_mtime_ns),
                    dir_fd=dest,
                    follow_symlinks=False,
                )
        except FileExistsError:
            raise
    with os.fdopen(
        os.open(temporary, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dest), "rb"
    ) as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ApiError(409, "OPERATION_FILE_CHANGED", "The staged file is unsafe.")
        os.fsync(stream.fileno())


def remove_link(fd, name, linked):
    current = entry(fd, name)
    if current and linked and stat.S_ISREG(current.st_mode) and os.path.samestat(current, linked):
        os.unlink(name, dir_fd=fd)
        os.fsync(fd)


class AssetOperations:
    def __init__(self, db, guard):
        self.db, self.guard = db, guard
        self.owner = new_id()

    @contextmanager
    def restore_barrier(self):
        with LOCK:
            yield

    def change(self, conn, row, status, meta, **values):
        if row["worker_id"] and row["worker_id"] != self.owner:
            raise ApiError(409, "OPERATION_BUSY", "The asset operation is owned by another worker.")
        changed = conn.execute(
            update(operations)
            .where(
                operations.c.id == row["id"],
                operations.c.fence == row["fence"],
            )
            .values(status=status, updated_at=utcnow(), **values)
        )
        if changed.rowcount != 1:
            raise ApiError(409, "OPERATION_BUSY", "The asset operation was reclaimed.")
        save_checkpoint(conn, row["id"], meta)
        audit(conn, row, status, meta, values.get("error_message"))
        return get(conn, row["id"])

    def target(self, conn, row, dirs, name, strict):
        stem, suffix = os.path.splitext(name)
        for ordinal in count(1):
            if ordinal > 1:
                if strict:
                    raise ApiError(
                        409, "INBOX_TARGET_CONFLICT", "The archive destination is occupied."
                    )
                tail = f" ({ordinal}){suffix}"
                room = 255 - len(tail.encode())
                if room < 1:
                    raise ApiError(
                        400, "INVALID_ORGANIZE_PATH", "The destination name is too long."
                    )
                name = (stem.encode()[:room].decode(errors="ignore") or "_") + tail
            relative = Path(*dirs, name).as_posix()
            path = self.guard.upload_root / relative
            self.guard.check(path)
            if path.resolve(strict=False) != path:
                if strict:
                    raise ApiError(
                        409, "INBOX_TARGET_CONFLICT", "The archive destination is unsafe."
                    )
                # A symlink on a directory component is not fixable by changing the filename.
                if path.parent.resolve(strict=False) != path.parent:
                    raise ApiError(
                        403, "UNSAFE_ORGANIZE_PATH", "The destination directory is unsafe."
                    )
                continue
            existing = conn.scalar(
                select(assets.c.id).where(
                    assets.c.source_id == row["source_id"],
                    assets.c.relative_path == relative,
                    assets.c.id != row["id"],
                )
            )
            if not existing and (relative == row["relative_path"] or not path.exists()):
                return relative

    def move(
        self,
        asset_id,
        *,
        action,
        options=None,
        expected=None,
        job_id=None,
        expected_move_id=None,
        strict_target=False,
        undo_operation_id=None,
        actor=None,
    ):
        options = options or {}
        with LOCK:
            with self.db.write() as conn:
                row = organize.managed_asset(conn, self.guard, asset_id)
                if expected and (row["updated_at"], row["relative_path"]) != expected:
                    raise ApiError(409, "ORGANIZE_ASSET_CHANGED", "The managed asset changed.")
                if job_id and jobs.row(conn, job_id)["status"] not in jobs.RUNNING:
                    raise ApiError(409, "ORGANIZE_ASSET_CHANGED", "The indexing task stopped.")
                settings = preferences(conn)
                depth = settings["ai_max_folder_depth"]
                if action == "undo":
                    original = (
                        get(conn, undo_operation_id)
                        if undo_operation_id
                        else self.previous(conn, row)
                    )
                    if original:
                        if (
                            original["status"] != "COMMITTED"
                            or original["asset_id"] != asset_id
                            or original["to_path"] != row["relative_path"]
                            or original["sha256"] != row["sha256"]
                        ):
                            raise conflict()
                        if (
                            expected_move_id
                            and organize.choose_undo(conn, row, depth, expected_move_id) is None
                        ):
                            raise conflict()
                        parts = path_parts(original["from_path"])
                        dirs, name = parts[:-1], parts[-1]
                    else:
                        dirs, name = organize.choose_undo(conn, row, depth, expected_move_id)
                else:
                    original = None
                    target = options.get("target_folder", row["suggested_folder"])
                    if not target:
                        raise ApiError(
                            400, "ORGANIZE_FOLDER_REQUIRED", "Choose a destination folder."
                        )
                    dirs = organize.safe_parts(target, depth)
                    name = organize.safe_parts(row["filename"], 1)[0]
                    if action == "auto_move":
                        organize.verify_auto_destination(self.guard, dirs, options, settings)
                relative = self.target(conn, row, dirs, name, strict_target)
                claimed = conn.scalar(
                    select(operations.c.id)
                    .where(
                        operations.c.asset_id == asset_id,
                        operations.c.status.in_(ACTIVE),
                    )
                    .limit(1)
                )
                if claimed:
                    raise ApiError(409, "OPERATION_BUSY", "Another operation requires attention.")
                now = utcnow()
                key = new_id()
                fields = {
                    "id": key,
                    "idempotency_key": f"managed:{key}",
                    "asset_id": asset_id,
                    "source_id": row["source_id"],
                    "operation_type": action,
                    "status": "PLANNED",
                    "from_path": row["relative_path"],
                    "to_path": relative,
                    "sha256": row["sha256"],
                    "size_bytes": row["size_bytes"],
                    "undo_of": original["id"] if original else None,
                    "worker_id": self.owner,
                    "lease_until": now + LEASE,
                    "fence": 1,
                    "created_at": now,
                    "updated_at": now,
                }
                meta = {
                    "action": action,
                    "options": options,
                    "job_id": job_id,
                    "actor": actor or ("background_task" if action == "auto_move" else "user_web"),
                    "catalog_committed": False,
                    "expected": timestamp(row["updated_at"]),
                    "job_fence": [jobs.row(conn, job_id)[name] for name in ("worker_id", "fence")]
                    if job_id
                    else None,
                }
                conn.execute(insert(operations).values(**fields))
                new = get(conn, key)
                save_checkpoint(conn, key, meta)
                audit(conn, new, "PLANNED", meta)
                if original:
                    conn.execute(
                        update(operations)
                        .where(operations.c.id == original["id"])
                        .values(status="UNDO_PENDING", updated_at=now)
                    )
                    audit(conn, original, "UNDO_PENDING", meta)
            return self.execute(key)

    def previous(self, conn, asset):
        return (
            conn.execute(
                select(operations)
                .where(
                    operations.c.asset_id == asset["id"],
                    operations.c.to_path == asset["relative_path"],
                    operations.c.operation_type != "undo",
                    operations.c.status == "COMMITTED",
                )
                .order_by(operations.c.created_at.desc())
                .limit(1)
            )
            .mappings()
            .first()
        )

    def undo(self, operation_id, actor="user_web"):
        with self.db.read() as conn:
            row = get(conn, operation_id)
            if (
                row["status"] != "COMMITTED"
                or row["operation_type"] == "undo"
                or row["from_path"] == row["to_path"]
            ):
                raise conflict()
            asset_id = row["asset_id"]
        try:
            self.move(
                asset_id,
                action="undo",
                strict_target=True,
                undo_operation_id=operation_id,
                actor=actor,
            )
        except (ApiError, OSError, ValueError) as exc:
            if isinstance(exc, ApiError) and exc.code == "READ_ONLY_SOURCE":
                raise
            raise conflict() from exc
        with self.db.read() as conn:
            return dict(get(conn, operation_id))

    def step(self):
        with LOCK:
            with self.db.read() as conn:
                ready = conn.scalar(
                    select(operations.c.id)
                    .where(
                        operations.c.status == "PLANNED",
                        operations.c.worker_id.is_(None),
                    )
                    .order_by(operations.c.created_at)
                    .limit(1)
                )
            if not ready:
                return False
            with self.db.write() as conn:
                now = utcnow()
                claimed = conn.scalar(
                    update(operations)
                    .where(
                        operations.c.id == ready,
                        operations.c.status == "PLANNED",
                        operations.c.worker_id.is_(None),
                    )
                    .values(
                        worker_id=self.owner, lease_until=now + LEASE, fence=operations.c.fence + 1
                    )
                    .returning(operations.c.id)
                )
            if not claimed:
                return False
            try:
                self.execute(ready)
            except (ApiError, OSError):
                pass
            return True

    def execute(self, key, *, recovering=False):
        current = None
        meta = {}
        status = "FAILED"
        try:
            with self.db.read() as conn:
                current = get(conn, key)
                meta = checkpoint(conn, key)
                sibling = conn.scalar(
                    select(operations.c.id)
                    .where(
                        operations.c.asset_id == current["asset_id"],
                        operations.c.id != key,
                        operations.c.id != (current["undo_of"] or ""),
                        operations.c.status.in_(
                            ("VALIDATED", "EXECUTING", "RECOVERY_REQUIRED", "UNDO_PENDING")
                        ),
                    )
                    .limit(1)
                )
                if sibling:
                    raise ApiError(409, "OPERATION_BUSY", "Another operation requires attention.")
                asset = organize.managed_asset(conn, self.guard, current["asset_id"])
                source = sources.row(conn, asset["source_id"])
                sources.require_enabled(source)
                _, patterns = sources.policy(conn, self.guard, source)
                policy = preferences(conn)
            if asset["source_id"] != current["source_id"] or not current["sha256"]:
                raise ApiError(
                    409, "OPERATION_SOURCE_CHANGED", "The source asset no longer matches."
                )
            if (
                not meta.get("catalog_committed")
                and asset["relative_path"] != current["from_path"]
                or meta.get("catalog_committed")
                and asset["relative_path"] != current["to_path"]
            ):
                raise ApiError(
                    409, "OPERATION_SOURCE_CHANGED", "The source asset changed location."
                )
            src_rel, dst_rel = (
                Path(*path_parts(current[field])) for field in ("from_path", "to_path")
            )
            if current["action_run_id"] and (
                dst_rel.parts[0] not in policy["managed_top_folders"]
                or INBOX in dst_rel.parts[:-1]
                or len(dst_rel.parts) - 1 > policy["ai_max_folder_depth"]
            ):
                raise ApiError(
                    403, "OPERATION_TARGET_DENIED", "The archive destination is no longer allowed."
                )
            if excluded(src_rel, patterns) or excluded(dst_rel, patterns):
                raise ApiError(403, "PATH_EXCLUDED", "The managed path is excluded.")
            root = self.guard.upload_root
            source_path, dest_path = root / src_rel, root / dst_rel
            self.guard.check(source_path)
            self.guard.check(dest_path)
            return self.transfer(current, meta, source, source_path, dest_path, recovering)
        except Exception as exc:
            if current is not None:
                if (
                    meta.get("catalog_committed")
                    or recovering
                    or isinstance(exc, OSError)
                    and exc.errno
                    in {
                        errno.EIO,
                        errno.ENODEV,
                        errno.ESTALE,
                    }
                ):
                    status = "RECOVERY_REQUIRED"
                code = exc.code if isinstance(exc, ApiError) else "OPERATION_IO_FAILED"
                with self.db.write() as conn:
                    self.change(
                        conn,
                        get(conn, key),
                        status,
                        meta,
                        worker_id=None,
                        lease_until=None,
                        error_message=code,
                    )
                    self.finish_original(conn, current, meta, success=False)
            if isinstance(exc, FileNotFoundError):
                raise ApiError(
                    404, "ORGANIZE_FILE_MISSING", "The original file is unavailable."
                ) from exc
            if isinstance(exc, OSError):
                raise ApiError(
                    409, "ORGANIZE_MOVE_FAILED", "The file could not be moved safely."
                ) from exc
            raise

    def transfer(self, row, meta, source, source_path, dest_path, recovering):
        action = meta.get("action", "accept_review")
        options, job_id = meta.get("options", {}), meta.get("job_id")
        key = row["id"]
        temporary = f".lifevault-operation-{key}.part"
        with ExitStack() as stack:
            root_fd = stack.enter_context(self.guard.open_upload_root())
            require_mount(source, root_fd)
            src, old_name = stack.enter_context(parent_fd(source_path))
            dest, new_name = stack.enter_context(
                parent_fd(dest_path, create_missing=not recovering)
            )
            organize.ensure_directory(source_path.parent, src)
            organize.ensure_directory(dest_path.parent, dest)
            no_move = source_path == dest_path
            src_info = None
            staged = None
            published = False
            try:
                if not recovering:
                    src_info = check_digest(src, old_name, row)
                    if not no_move and entry(dest, new_name):
                        raise ApiError(
                            409, "INBOX_TARGET_CONFLICT", "The archive destination is occupied."
                        )
                    meta.update(
                        source_identity=identity(src_info),
                        root_identity=mount_identity(root_fd),
                        catalog_committed=False,
                    )
                    with self.db.write() as conn:
                        self.change(
                            conn,
                            get(conn, key),
                            "VALIDATED",
                            meta,
                            from_device_id=mount_identity(src),
                            to_device_id=mount_identity(dest),
                            staged_path=dest_path.with_name(temporary)
                            .relative_to(self.guard.upload_root)
                            .as_posix(),
                        )
                        self.change(conn, get(conn, key), "EXECUTING", meta)
                    if not no_move:
                        stage_file(src, old_name, dest, temporary, src_info)
                        staged = check_digest(dest, temporary, row)
                        organize.ensure_directory(self.guard.upload_root, root_fd)
                        require_mount(source, root_fd)
                        os.link(
                            temporary,
                            new_name,
                            src_dir_fd=dest,
                            dst_dir_fd=dest,
                            follow_symlinks=False,
                        )
                        published = True
                        os.fsync(dest)
                else:
                    if (
                        mount_identity(root_fd) != meta.get("root_identity")
                        or mount_identity(src) != row["from_device_id"]
                        or mount_identity(dest) != row["to_device_id"]
                    ):
                        raise ApiError(
                            409, "STORAGE_UNAVAILABLE", "The operation device has changed."
                        )
                    staged = entry(dest, temporary)
                    destination = entry(dest, new_name)
                    if (
                        not no_move
                        and not meta.get("catalog_committed")
                        and staged is None
                        and destination is None
                        and identity(check_digest(src, old_name, row))
                        == meta.get("source_identity")
                    ):
                        # The process stopped before creating a destination file.
                        return self.transfer(row, meta, source, source_path, dest_path, False)
                    if not (meta.get("catalog_committed") or no_move) and (
                        staged is None
                        or destination is None
                        or not stat.S_ISREG(staged.st_mode)
                        or not os.path.samestat(staged, destination)
                    ):
                        raise ApiError(
                            409,
                            "OPERATION_RECOVERY_REQUIRED",
                            "The published file ownership is uncertain.",
                        )
                if mount_identity(root_fd) != meta.get("root_identity"):
                    raise ApiError(409, "STORAGE_UNAVAILABLE", "The operation device has changed.")
                final = check_digest(dest, new_name, row)
                if staged and not os.path.samestat(final, staged):
                    raise ApiError(
                        409, "OPERATION_FILE_CHANGED", "The published file was replaced."
                    )
                if not meta.get("catalog_committed"):
                    with self.db.write() as conn:
                        asset = organize.managed_asset(conn, self.guard, row["asset_id"])
                        task = jobs.row(conn, job_id) if job_id else None
                        if (
                            asset["relative_path"] != row["from_path"]
                            or asset["sha256"] != row["sha256"]
                            or meta.get("expected")
                            and meta["expected"] != timestamp(asset["updated_at"])
                            or task
                            and (
                                task["status"] not in jobs.RUNNING
                                or [task["worker_id"], task["fence"]] != meta.get("job_fence")
                            )
                        ):
                            raise ApiError(
                                409,
                                "OPERATION_SOURCE_CHANGED",
                                "The source asset changed during the move.",
                            )
                        result = organize.update_catalogue(
                            conn, self.guard, asset, row["to_path"], final, action, options, job_id
                        )
                        save_checkpoint(conn, key, {**meta, "catalog_committed": True})
                    meta["catalog_committed"] = True
                else:
                    result = None
                if not no_move and entry(src, old_name):
                    old = check_digest(src, old_name, row)
                    if identity(old) != meta["source_identity"]:
                        raise ApiError(
                            409, "OPERATION_FILE_CHANGED", "The original file was replaced."
                        )
                    organize.ensure_directory(source_path.parent, src)
                    organize.ensure_directory(dest_path.parent, dest)
                    organize.ensure_directory(self.guard.upload_root, root_fd)
                    require_mount(source, root_fd)
                    if not os.path.samestat(final, entry(dest, new_name) or os.fstat(dest)):
                        raise ApiError(
                            409, "OPERATION_FILE_CHANGED", "The published file was replaced."
                        )
                    remove_link(src, old_name, old)
                remove_link(dest, temporary, staged)
                organize.ensure_directory(dest_path.parent, dest)
                published_info = entry(dest, new_name)
                if published_info is None or identity(published_info) != identity(final):
                    raise ApiError(
                        409, "OPERATION_FILE_CHANGED", "The published file was replaced."
                    )
                with self.db.write() as conn:
                    asset = organize.managed_asset(conn, self.guard, row["asset_id"])
                    if asset["relative_path"] != row["to_path"] or asset["sha256"] != row["sha256"]:
                        raise ApiError(409, "OPERATION_SOURCE_CHANGED", "The asset record changed.")
                    metadata = json.loads(asset["metadata_json"])
                    # Retiring hard links changes ctime even though the bytes and mtime are unchanged.
                    metadata["_ctime_ns"] = published_info.st_ctime_ns
                    conn.execute(
                        update(assets)
                        .where(assets.c.id == row["asset_id"])
                        .values(
                            metadata_json=json.dumps(metadata),
                        )
                    )
                    self.change(
                        conn, get(conn, key), "COMMITTED", meta, worker_id=None, lease_until=None
                    )
                    self.finish_original(conn, row, meta, success=True)
                return result
            except Exception:
                if not meta.get("catalog_committed") and not recovering:
                    with suppress(OSError):
                        if published:
                            remove_link(dest, new_name, staged)
                        remove_link(dest, temporary, staged or entry(dest, temporary))
                raise

    def finish_original(self, conn, row, meta, *, success):
        if row["undo_of"]:
            original = get(conn, row["undo_of"])
            status = "UNDONE" if success else "UNDO_FAILED"
            conn.execute(
                update(operations)
                .where(operations.c.id == original["id"])
                .values(status=status, updated_at=utcnow())
            )
            audit(conn, original, status, meta)

    def recover(self):
        with LOCK:
            with self.db.read() as conn:
                rows = (
                    conn.execute(
                        select(operations).where(
                            operations.c.status.in_(("PLANNED", "VALIDATED", "EXECUTING")),
                            (operations.c.worker_id.is_not(None))
                            | (operations.c.status != "PLANNED"),
                        )
                    )
                    .mappings()
                    .all()
                )
            for row in rows:
                with self.db.write() as conn:
                    conn.execute(
                        update(operations)
                        .where(operations.c.id == row["id"])
                        .values(
                            worker_id=self.owner,
                            fence=operations.c.fence + 1,
                            lease_until=utcnow() + LEASE,
                        )
                    )
                try:
                    self.execute(row["id"], recovering=row["status"] == "EXECUTING")
                except Exception:
                    logger.warning("An interrupted asset operation needs review.")
