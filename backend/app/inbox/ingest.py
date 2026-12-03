import hashlib
import logging
import os
import re
import stat
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
from errno import ELOOP, ENOSPC, ENOTDIR
from itertools import count, islice
from pathlib import Path
from threading import BoundedSemaphore
from unicodedata import category

from PIL import Image, UnidentifiedImageError
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from starlette.datastructures import UploadFile

from app.automation.events import publish
from app.core.errors import ApiError
from app.core.multipart import upload_too_large
from app.core.path_guard import PathGuard, excluded, open_directory_at, sensitive
from app.core.source_mount import SENTINEL, mount_identity
from app.database.engine import Database, new_id, utcnow
from app.extractors.formats import asset_type
from app.models.tables import assets, audit_events, automation_events, data_sources, inbox_items
from app.repositories import jobs, sources
from app.repositories.settings import preferences
from app.schemas.output import UploadedFile, UploadResponse

SUBDIR = re.compile(r"[A-Za-z0-9_-]{1,40}")
WRITE_EXCLUSIVE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
CHUNK_BYTES = 256 * 1024
MAX_NAME_BYTES = 255
RESERVE_BYTES = 1024 * 1024
RECEIVE_SLOTS = BoundedSemaphore(1)
CHANNELS = {"web_upload", "feishu_file", "feishu_image", "feishu_note", "local_watch"}
logger = logging.getLogger(__name__)
PART = re.compile(r"\.lifevault-upload-[a-f0-9-]{36}\.part")


def upload_subdir(value: str | None) -> str:
    if value is None:
        return "_inbox"
    if not SUBDIR.fullmatch(value) or sensitive(Path(value)):
        raise ApiError(
            400,
            "UPLOAD_INVALID_SUBDIR",
            "Choose a single folder name using letters, digits, _ or -.",
        )
    return value


def upload_name(value: str | None) -> str:
    raw = value or ""
    name = raw.replace("\\", "/").rsplit("/", 1)[-1]
    if (
        not name.strip()
        or name in {".", ".."}
        or any(category(char) in {"Cc", "Cs"} for char in raw)
        or len(name.encode()) > MAX_NAME_BYTES
        or name.casefold().startswith(".env")
        or sensitive(Path(name))
    ):
        raise ApiError(
            400, "UPLOAD_INVALID_FILENAME", "An uploaded filename is invalid or excluded."
        )
    return name


def upload_path_changed() -> ApiError:
    return ApiError(
        400,
        "UPLOAD_INVALID_SUBDIR",
        "The upload folder must be a real directory inside the upload root.",
    )


@contextmanager
def target_directory(
    guard: PathGuard, subdir: str, *, check_root=None, create=True
) -> Iterator[tuple[int, int]]:
    try:
        with guard.open_upload_root() as root_fd:
            if check_root is not None:
                check_root(root_fd)
            try:
                directory_fd = open_directory_at(root_fd, subdir, create_missing=create)
            except OSError as exc:
                if exc.errno in {ENOTDIR, ELOOP}:
                    raise upload_path_changed() from exc
                raise
            try:
                yield root_fd, directory_fd
            finally:
                os.close(directory_fd)
    except OSError as exc:
        raise ApiError(
            503, "UPLOAD_STORAGE_UNAVAILABLE", "Unable to write to upload storage."
        ) from exc


def verify_destination(guard: PathGuard, root_fd: int, directory_fd: int, subdir: str) -> None:
    path = guard.upload_root / subdir
    try:
        valid = (
            guard.canonical(path) == path
            and os.path.samestat(
                os.stat(guard.upload_root, follow_symlinks=False), os.fstat(root_fd)
            )
            and os.path.samestat(
                os.stat(subdir, dir_fd=root_fd, follow_symlinks=False), os.fstat(directory_fd)
            )
        )
    except (ApiError, OSError) as exc:
        raise upload_path_changed() from exc
    if not valid:
        raise upload_path_changed()


def remove_upload(directory_fd: int, name: str) -> None:
    with suppress(FileNotFoundError):
        os.unlink(name, dir_fd=directory_fd)


def remove_owned_upload(directory_fd, name, expected):
    with suppress(FileNotFoundError):
        info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        if os.path.samestat(info, expected):
            os.unlink(name, dir_fd=directory_fd)


def ensure_space(directory_fd, size=0):
    available = os.fstatvfs(directory_fd)
    if available.f_bavail * available.f_frsize < size + RESERVE_BYTES:
        raise ApiError(507, "INBOX_DISK_FULL", "Not enough space to receive the file.")


class ChunkReader:
    """Expose an iterator of bounded transport chunks as a forward-only file."""

    def __init__(self, chunks):
        self.chunks = iter(chunks)
        self.remainder = memoryview(b"")
        self.prefix = b""

    def read(self, size):
        result = bytearray(self.prefix[:size])
        self.prefix = self.prefix[size:]
        while len(result) < size:
            if not self.remainder:
                chunk = next(self.chunks, None)
                if chunk is None:
                    break
                self.remainder = memoryview(chunk)
            take = size - len(result)
            result.extend(self.remainder[:take])
            self.remainder = self.remainder[take:]
        return bytes(result)

    def peek(self, size):
        self.prefix = self.read(size) + self.prefix
        return self.prefix[:size]


def image_extension(prefix):
    if prefix.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if prefix.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if prefix[:4] == b"RIFF" and prefix[8:12] == b"WEBP":
        return ".webp"
    if prefix.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if prefix.startswith(b"BM"):
        return ".bmp"
    if prefix.startswith((b"II*\x00", b"MM\x00*")):
        return ".tiff"
    if prefix.startswith(b"\x00\x00\x01\x00"):
        return ".ico"
    return None


def validate_image(fd, name):
    try:
        with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd), "rb") as file:
            with Image.open(file) as image:
                if image.width * image.height > 24_000_000 or max(image.size) > (
                    2000 if image.format == "GIF" else 12000
                ):
                    raise ValueError
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        raise ApiError(
            415, "INBOX_TYPE_MISMATCH", "The received image is invalid or too large."
        ) from None


def file_mime(filename, folder, prefix, *, image_only=False):
    extension = Path(filename).suffix.lower()
    kind, mime = asset_type(extension, folder)
    actual = None
    if prefix.startswith(b"\x89PNG\r\n\x1a\n"):
        actual = "image/png"
    elif prefix.startswith(b"\xff\xd8\xff"):
        actual = "image/jpeg"
    elif prefix[:4] == b"RIFF" and prefix[8:12] == b"WEBP":
        actual = "image/webp"
    elif b"%PDF-" in prefix[:1024]:
        actual = "application/pdf"
    elif prefix.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        actual = "application/zip"
    elif prefix.startswith((b"\x7fELF", b"MZ", b"\xca\xfe\xba\xbe")):
        actual = "application/x-executable"
    ooxml = extension in {".docx", ".xlsx", ".pptx"}
    checked = extension in {".jpg", ".jpeg", ".png", ".webp", ".pdf", ".zip"} or ooxml
    expected = "application/zip" if ooxml or extension == ".zip" else mime
    if image_only and image_extension(prefix) != (".jpg" if extension == ".jpeg" else extension):
        raise ApiError(415, "INBOX_TYPE_MISMATCH", "The received image format does not match.")
    if (checked and actual != expected) or (actual is not None and not checked):
        raise ApiError(415, "INBOX_TYPE_MISMATCH", "The file content does not match its type.")
    return kind, mime


def stage_upload(directory_fd, stack, upload, max_bytes, temporary):
    ensure_space(directory_fd)
    fd = os.open(temporary, WRITE_EXCLUSIVE, mode=0o600, dir_fd=directory_fd)
    stack.callback(remove_upload, directory_fd, temporary)
    size = 0
    prefix = bytearray()
    digest = hashlib.sha256()
    with os.fdopen(fd, "wb") as output:
        while chunk := upload.file.read(CHUNK_BYTES):
            size += len(chunk)
            if size > max_bytes:
                raise upload_too_large()
            ensure_space(directory_fd, len(chunk))
            prefix.extend(chunk[: max(0, 1024 - len(prefix))])
            digest.update(chunk)
            output.write(chunk)
        output.flush()
        os.fsync(output.fileno())
        info = os.fstat(output.fileno())
    return size, digest.hexdigest(), prefix, info


def publish_upload(
    directory_fd: int, temporary: str, name: str, subdir: str, patterns: list[str], remember
) -> str:
    stem, extension = os.path.splitext(name)
    for index in count():
        if index:
            suffix = f"-{index}{extension}"
            room = MAX_NAME_BYTES - len(suffix.encode())
            if room < 1:
                raise ApiError(
                    400, "UPLOAD_INVALID_FILENAME", "The filename is too long to auto-rename."
                )
            prefix = stem.encode()[:room].decode(errors="ignore") or "_"
            candidate = prefix + suffix
        else:
            candidate = name
        if excluded(Path(subdir, candidate), patterns):
            raise ApiError(
                400, "UPLOAD_PATH_EXCLUDED", "The upload path matches a source exclusion."
            )
        try:
            # Publish the complete staged file atomically. A hard link fails if the
            # destination exists, including a symlink, and never replaces an entry.
            remember(candidate)
            os.link(
                temporary,
                candidate,
                src_dir_fd=directory_fd,
                dst_dir_fd=directory_fd,
                follow_symlinks=False,
            )
        except FileExistsError:
            continue
        return candidate
    raise AssertionError("The filename candidate sequence cannot end.")


def require_mount(source, fd):
    if source["expected_device_id"] and source["expected_device_id"] != mount_identity(fd):
        raise ApiError(409, "STORAGE_UNAVAILABLE", "The managed upload device has changed.")
    if source["require_sentinel"]:
        try:
            sentinel = os.stat(SENTINEL, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISREG(sentinel.st_mode):
                raise OSError
        except OSError:
            raise ApiError(
                409, "STORAGE_UNAVAILABLE", "The managed upload marker is unavailable."
            ) from None


def receipt_audit(conn, row, transition, *, error=None):
    import json

    conn.execute(
        insert(audit_events).values(
            id=new_id(),
            event_type=f"inbox.{transition.lower()}",
            actor_type={"local_watch": "background_task", "web_upload": "user_web"}.get(
                row["channel"], "user_feishu"
            ),
            asset_id=row.get("asset_id"),
            detail_json=json.dumps(
                {
                    "item_id": row["id"],
                    "channel": row["channel"],
                    "status": transition,
                    "error_code": error,
                }
            ),
            created_at=utcnow(),
        )
    )


def queue_receipts(conn, source_id, rows, *, after_publish=None):
    """Attach complete files and release one durable indexing job for the batch."""
    now = utcnow()
    job = jobs.queue(conn, source_id, "incremental")
    uploaded = []
    for row in rows:
        folder, filename = row["relative_path"].rsplit("/", 1)
        extension = Path(filename).suffix.lower()
        kind, mime = asset_type(extension, folder)
        existing = conn.scalar(
            select(assets.c.id).where(
                assets.c.source_id == source_id,
                assets.c.relative_path == row["relative_path"],
            )
        )
        asset_id = existing or new_id()
        dup = conn.scalar(
            select(assets.c.id)
            .where(
                assets.c.sha256 == row["sha256"],
                assets.c.id != asset_id,
            )
            .order_by(assets.c.created_at, assets.c.id)
            .limit(1)
        )
        if existing is None:
            conn.execute(
                insert(assets).values(
                    id=asset_id,
                    source_id=source_id,
                    relative_path=row["relative_path"],
                    directory=folder,
                    filename=filename,
                    extension=extension,
                    mime_type=mime,
                    category=kind,
                    size_bytes=row["size_bytes"],
                    mtime_ns=-1,
                    modified_at=now,
                    sha256=row["sha256"],
                    index_status="pending",
                    extraction_status="unsupported",
                    created_at=now,
                    updated_at=now,
                )
            )
        conn.execute(
            update(inbox_items)
            .where(inbox_items.c.id == row["id"])
            .values(
                asset_id=asset_id,
                duplicate_of_asset_id=dup,
                status="RECEIVED",
                filename=filename,
                mime_type=mime,
                updated_at=now,
                error_message=None,
            )
        )
        uploaded.append(
            UploadedFile(
                filename=filename, relative_path=row["relative_path"], size_bytes=row["size_bytes"]
            )
        )
        receipt_audit(conn, {**row, "asset_id": asset_id}, "RECEIVED")
        publish(
            conn,
            "asset.received",
            f"asset.received:{row['id']}",
            {
                "inbox_item_id": row["id"],
                "source_id": source_id,
                "job_id": job["id"],
                "asset_id": asset_id,
                "channel": row["channel"],
                "filename": filename,
                "relative_path": row["relative_path"],
                "size_bytes": row["size_bytes"],
                "sha256": row["sha256"],
                "file_type": kind,
                "extension": extension,
            },
            at=now,
        )
    if after_publish:
        after_publish(conn, source_id, job["id"], uploaded)
    return UploadResponse(source_id=source_id, job_id=job["id"], uploaded=uploaded)


class InboxIngestService:
    def __init__(self, db: Database, guard: PathGuard):
        self.db = db
        self.guard = guard

    def source_for(self, fd):
        with self.db.write() as conn:
            source = sources.by_root(conn, self.guard.upload_root)
            created = source is None
            if source is None:
                source = sources.create(conn, self.guard.upload_root, "Uploads")
            if not source["enabled"]:
                raise ApiError(
                    409, "UPLOAD_SOURCE_DISABLED", "Enable the upload source before uploading."
                )
            require_mount(source, fd)
            if not source["expected_device_id"]:
                conn.execute(
                    update(data_sources)
                    .where(data_sources.c.id == source["id"])
                    .values(expected_device_id=mount_identity(fd))
                )
            return source, created

    def reserve(self, source, folder, names, channel, origin):
        now = utcnow()
        with self.db.write() as conn:
            rows = []
            for ordinal, filename in enumerate(names):
                receipt_id = new_id()
                key = f"{origin}:{ordinal}" if origin else receipt_id
                row = (
                    conn.execute(
                        select(inbox_items).where(
                            inbox_items.c.channel == channel,
                            inbox_items.c.origin_key == key,
                        )
                    )
                    .mappings()
                    .first()
                )
                if row and (row["asset_id"] or row["status"] != "FAILED"):
                    if row["status"] == "RECEIVING":
                        raise ApiError(409, "INBOX_RECEIVING", "The same item is being received.")
                    rows.append({**row, "replayed": True})
                    continue
                item_id = row["id"] if row else receipt_id
                values = {
                    "source_id": source["id"],
                    "status": "RECEIVING",
                    "filename": filename,
                    "staged_relative_path": f"{folder}/.lifevault-upload-{item_id}.part",
                    "relative_path": None,
                    "error_message": None,
                    "updated_at": now,
                }
                if row:
                    conn.execute(
                        update(inbox_items).where(inbox_items.c.id == item_id).values(**values)
                    )
                else:
                    conn.execute(
                        insert(inbox_items).values(
                            id=item_id, channel=channel, origin_key=key, created_at=now, **values
                        )
                    )
                rows.append({**values, "id": item_id, "channel": channel, "asset_id": None})
            _, patterns = sources.policy(conn, self.guard, source)
        return rows, patterns

    def persist(self, row, **values):
        with self.db.write() as conn:
            conn.execute(
                update(inbox_items)
                .where(inbox_items.c.id == row["id"])
                .values(**values, updated_at=utcnow())
            )
        row.update(values)

    def replay(self, conn, rows, source_id, after_publish):
        key = f"asset.received:{rows[0]['id']}"
        job_id = conn.scalar(
            select(func.json_extract(automation_events.c.payload_json, "$.job_id")).where(
                automation_events.c.event_key == key
            )
        )
        if job_id is None:
            job_id = jobs.queue(conn, source_id, "incremental")["id"]
        uploaded = [
            UploadedFile(
                filename=row["filename"],
                relative_path=row["relative_path"],
                size_bytes=row["size_bytes"],
            )
            for row in rows
        ]
        if after_publish:
            after_publish(conn, source_id, job_id, uploaded)
        return UploadResponse(source_id=source_id, job_id=job_id, uploaded=uploaded)

    def ingest(
        self,
        max_bytes,
        files,
        subdir,
        *,
        after_publish=None,
        channel="web_upload",
        origin_key=None,
        verify_input=None,
    ):
        folder = upload_subdir(subdir)
        if channel not in CHANNELS or (channel != "web_upload" and folder != "_inbox"):
            raise ApiError(
                400, "INBOX_INVALID_CHANNEL", "This receive channel requires the managed inbox."
            )
        if self.guard.upload_root is None:
            raise ApiError(400, "UPLOAD_DISABLED", "File uploads are disabled.")
        names = [upload_name(file.filename) for file in files]
        if not names or len(names) > 50:
            raise ApiError(400, "INBOX_BATCH_SIZE", "Choose between one and 50 files.")
        if origin_key is not None and not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", origin_key):
            raise ApiError(400, "INBOX_ORIGIN_INVALID", "The idempotency key is invalid.")
        self.guard.check(self.guard.upload_root / folder)
        with self.db.read() as conn:
            max_bytes = min(max_bytes, preferences(conn)["inbox_max_file_mb"] * 1024 * 1024)
        source = None
        created = False

        def check_root(fd):
            nonlocal source, created
            source, created = self.source_for(fd)

        with (
            RECEIVE_SLOTS,
            target_directory(self.guard, folder, check_root=check_root) as (root_fd, folder_fd),
        ):
            verify_destination(self.guard, root_fd, folder_fd, folder)
            rows, patterns = self.reserve(source, folder, names, channel, origin_key)
            new_rows = [row for row in rows if not row.get("replayed")]
            if not new_rows:
                with self.db.write() as conn:
                    return self.replay(conn, rows, source["id"], after_publish)
            try:
                with ExitStack() as staging, ExitStack() as rollback:
                    staged_inodes = {}
                    for row, file in zip(rows, files, strict=True):
                        if row.get("replayed"):
                            continue
                        temporary = Path(row["staged_relative_path"]).name
                        size, digest, prefix, info = stage_upload(
                            folder_fd, staging, file, max_bytes, temporary
                        )
                        staged_inodes[row["id"]] = info
                        kind, mime = file_mime(
                            row["filename"], folder, prefix, image_only=channel == "feishu_image"
                        )
                        if channel == "feishu_image":
                            validate_image(folder_fd, temporary)
                        self.persist(row, sha256=digest, size_bytes=size, mime_type=mime)
                    if verify_input is not None:
                        verify_input()
                    verify_destination(self.guard, root_fd, folder_fd, folder)
                    require_mount(source, root_fd)
                    for row in new_rows:
                        temporary = Path(row["staged_relative_path"]).name
                        expected = staged_inodes[row["id"]]
                        if not os.path.samestat(
                            os.stat(temporary, dir_fd=folder_fd, follow_symlinks=False), expected
                        ):
                            raise ApiError(
                                409, "INBOX_STAGING_CHANGED", "The staged file has changed."
                            )
                        name = publish_upload(
                            folder_fd,
                            temporary,
                            row["filename"],
                            folder,
                            patterns,
                            lambda candidate, row=row: self.persist(
                                row, relative_path=f"{folder}/{candidate}"
                            ),
                        )
                        published = os.stat(name, dir_fd=folder_fd, follow_symlinks=False)
                        rollback.callback(remove_owned_upload, folder_fd, name, published)
                        if not os.path.samestat(published, expected):
                            raise ApiError(
                                409, "INBOX_STAGING_CHANGED", "The published file has changed."
                            )
                        row["filename"] = name
                    os.fsync(folder_fd)
                    with self.db.write() as conn:
                        current = sources.row(conn, source["id"])
                        sources.require_enabled(current)
                        require_mount(current, root_fd)
                        verify_destination(self.guard, root_fd, folder_fd, folder)
                        result = queue_receipts(
                            conn,
                            source["id"],
                            new_rows,
                            after_publish=after_publish if len(rows) == len(new_rows) else None,
                        )
                        if len(rows) != len(new_rows):
                            uploaded = [
                                UploadedFile(
                                    filename=row["filename"],
                                    relative_path=row["relative_path"],
                                    size_bytes=row["size_bytes"],
                                )
                                for row in rows
                            ]
                            if after_publish:
                                after_publish(conn, source["id"], result.job_id, uploaded)
                            result = UploadResponse(
                                source_id=source["id"], job_id=result.job_id, uploaded=uploaded
                            )
                    rollback.pop_all()
            except Exception as exc:
                code = (
                    exc.code
                    if isinstance(exc, ApiError)
                    else (
                        "INBOX_DISK_FULL"
                        if getattr(exc, "errno", None) == ENOSPC
                        else "INBOX_RECEIVE_FAILED"
                    )
                )
                with self.db.write() as conn:
                    for row in new_rows:
                        conn.execute(
                            update(inbox_items)
                            .where(inbox_items.c.id == row["id"])
                            .values(
                                status="FAILED",
                                error_message=code,
                                staged_relative_path=None,
                                updated_at=utcnow(),
                            )
                        )
                        receipt_audit(conn, row, "FAILED", error=code)
                    if created:
                        conn.execute(
                            delete(data_sources).where(
                                data_sources.c.id == source["id"],
                                ~select(assets.c.id)
                                .where(assets.c.source_id == source["id"])
                                .exists(),
                                ~select(inbox_items.c.id)
                                .where(
                                    inbox_items.c.source_id == source["id"],
                                    inbox_items.c.status != "FAILED",
                                )
                                .exists(),
                            )
                        )
                if code == "INBOX_DISK_FULL" and not isinstance(exc, ApiError):
                    raise ApiError(507, code, "Not enough space to receive the file.") from exc
                raise
            with self.db.write() as conn:
                conn.execute(
                    update(inbox_items)
                    .where(inbox_items.c.id.in_([r["id"] for r in new_rows]))
                    .values(staged_relative_path=None)
                )
            return result

    def recover(self):
        if self.guard.upload_root is None:
            return
        with self.db.read() as conn:
            pending = (
                conn.execute(
                    select(inbox_items).where(
                        inbox_items.c.staged_relative_path.is_not(None),
                    )
                )
                .mappings()
                .all()
            )
        for row in pending:
            try:
                self.recover_receipt(dict(row))
            except (ApiError, OSError):
                # Leave an unavailable device's journal in place for a later recovery.
                logger.warning("Unable to access a managed inbox recovery entry.")
        try:
            self.report_untracked()
        except (ApiError, OSError):
            logger.debug("The managed inbox could not be checked for untracked files.")

    def report_untracked(self):
        with self.db.read() as conn:
            source = sources.by_root(conn, self.guard.upload_root)
        if source is None or not source["expected_device_id"]:
            return
        with target_directory(self.guard, "_inbox", create=False) as (root_fd, fd):
            require_mount(source, root_fd)
            verify_destination(self.guard, root_fd, fd, "_inbox")
            with os.scandir(fd) as entries:
                files = [
                    entry.name
                    for entry in islice(entries, 500)
                    if entry.is_file(follow_symlinks=False)
                    and not sensitive(Path(entry.name))
                    and (not entry.name.startswith(".") or PART.fullmatch(entry.name))
                ]
        with self.db.write() as conn:
            for name in files:
                relative = f"_inbox/{name}"
                recorded = conn.scalar(
                    select(inbox_items.c.id)
                    .where(
                        inbox_items.c.source_id == source["id"],
                        (inbox_items.c.relative_path == relative)
                        | (inbox_items.c.staged_relative_path == relative),
                    )
                    .limit(1)
                ) or conn.scalar(
                    select(assets.c.id)
                    .where(
                        assets.c.source_id == source["id"],
                        assets.c.relative_path == relative,
                    )
                    .limit(1)
                )
                if recorded:
                    continue
                now = utcnow()
                key = hashlib.sha256(relative.encode()).hexdigest()
                row = {
                    "id": new_id(),
                    "channel": "local_watch",
                    "source_id": source["id"],
                    "origin_key": f"recovery:{key}",
                    "status": "FAILED",
                    "filename": name,
                    "relative_path": relative,
                    "error_message": "RECOVERY_REQUIRED",
                    "created_at": now,
                    "updated_at": now,
                }
                registered = conn.scalar(
                    sqlite_insert(inbox_items)
                    .values(**row)
                    .on_conflict_do_nothing()
                    .returning(inbox_items.c.id)
                )
                if registered:
                    receipt_audit(conn, row, "FAILED", error="RECOVERY_REQUIRED")

    def recover_receipt(self, row):
        staging_path = Path(row["staged_relative_path"])
        if len(staging_path.parts) != 2 or not PART.fullmatch(staging_path.name):
            return
        folder = upload_subdir(staging_path.parent.name)
        with self.db.read() as conn:
            source = sources.by_root(conn, self.guard.upload_root)
        if source is None or source["id"] != row["source_id"]:
            return
        try:
            with target_directory(self.guard, folder, create=False) as (root_fd, folder_fd):
                require_mount(source, root_fd)
                verify_destination(self.guard, root_fd, folder_fd, folder)
                self.reconcile_entry(source, row, staging_path.name, folder_fd, folder)
        except ApiError as exc:
            if not isinstance(exc.__cause__, FileNotFoundError):
                raise
            self.fail_recovery(row)

    def fail_recovery(self, row):
        if row["status"] != "RECEIVING":
            self.persist(row, staged_relative_path=None)
            return
        with self.db.write() as conn:
            conn.execute(
                update(inbox_items)
                .where(inbox_items.c.id == row["id"])
                .values(
                    status="FAILED",
                    error_message="RECOVERY_REQUIRED",
                    staged_relative_path=None,
                    updated_at=utcnow(),
                )
            )
            receipt_audit(conn, row, "FAILED", error="RECOVERY_REQUIRED")

    def reconcile_entry(self, source, row, temporary, fd, folder):
        candidate = Path(row["relative_path"]) if row["relative_path"] else None
        if row["status"] == "RECEIVING":
            finalized = False
            if (
                candidate
                and len(candidate.parts) == 2
                and candidate.parts[0] == folder
                and row["sha256"]
            ):
                try:
                    stage_info = os.stat(temporary, dir_fd=fd, follow_symlinks=False)
                    final_info = os.stat(candidate.name, dir_fd=fd, follow_symlinks=False)
                    if (
                        stat.S_ISREG(stage_info.st_mode)
                        and os.path.samestat(stage_info, final_info)
                        and stage_info.st_size == row["size_bytes"]
                    ):
                        digest = hashlib.sha256()
                        with os.fdopen(
                            os.open(temporary, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd), "rb"
                        ) as stream:
                            if not os.path.samestat(stage_info, os.fstat(stream.fileno())):
                                raise OSError("The staged file changed.")
                            while chunk := stream.read(CHUNK_BYTES):
                                digest.update(chunk)
                        if digest.hexdigest() == row["sha256"]:
                            with self.db.write() as conn:
                                queue_receipts(conn, source["id"], [row])
                            finalized = True
                except FileNotFoundError:
                    pass
            if not finalized:
                self.fail_recovery(row)
        # Only the transaction-owned name is removed. The destination is never deleted.
        remove_upload(fd, temporary)
        self.persist(row, staged_relative_path=None)


def save_uploads(
    db: Database,
    guard: PathGuard,
    max_bytes: int,
    files: list[UploadFile],
    subdir: str | None,
    **kwargs,
) -> UploadResponse:
    return InboxIngestService(db, guard).ingest(max_bytes, files, subdir, **kwargs)
