import os
import re
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
from errno import ELOOP, ENOTDIR
from itertools import count
from pathlib import Path
from unicodedata import category

from sqlalchemy import insert
from starlette.datastructures import UploadFile

from app.automation.events import publish
from app.core.errors import ApiError
from app.core.multipart import upload_too_large
from app.core.path_guard import PathGuard, excluded, open_directory_at, sensitive
from app.database.engine import Database, new_id, utcnow
from app.extractors.formats import asset_type
from app.models.tables import inbox_items
from app.repositories import jobs, sources
from app.schemas.output import UploadedFile, UploadResponse

SUBDIR = re.compile(r"[A-Za-z0-9_-]{1,40}")
WRITE_EXCLUSIVE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
CHUNK_BYTES = 256 * 1024
MAX_NAME_BYTES = 255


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
def target_directory(guard: PathGuard, subdir: str) -> Iterator[tuple[int, int]]:
    try:
        with guard.open_upload_root() as root_fd:
            try:
                directory_fd = open_directory_at(root_fd, subdir, create_missing=True)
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


def stage_upload(
    directory_fd: int, stack: ExitStack, upload: UploadFile, max_bytes: int
) -> tuple[str, int]:
    temporary = f".lifevault-upload-{new_id()}.part"
    fd = os.open(temporary, WRITE_EXCLUSIVE, mode=0o600, dir_fd=directory_fd)
    stack.callback(remove_upload, directory_fd, temporary)
    size = 0
    with os.fdopen(fd, "wb") as output:
        while chunk := upload.file.read(CHUNK_BYTES):
            size += len(chunk)
            if size > max_bytes:
                raise upload_too_large()
            output.write(chunk)
    return temporary, size


def publish_upload(
    directory_fd: int, temporary: str, name: str, subdir: str, patterns: list[str]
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


def save_uploads(
    db: Database,
    guard: PathGuard,
    max_bytes: int,
    files: list[UploadFile],
    subdir: str | None,
    *,
    after_publish=None,
    channel="web_upload",
    origin_key=None,
) -> UploadResponse:
    folder = upload_subdir(subdir)
    names = [upload_name(file.filename) for file in files]
    root = guard.upload_root
    if root is None:
        raise ApiError(400, "UPLOAD_DISABLED", "File uploads are disabled.")
    guard.check(root / folder)
    uploaded = []
    with target_directory(guard, folder) as (root_fd, directory_fd), ExitStack() as staging:
        verify_destination(guard, root_fd, directory_fd, folder)
        staged = [stage_upload(directory_fd, staging, file, max_bytes) for file in files]
        with ExitStack() as rollback:
            with db.write() as conn:
                source = sources.by_root(conn, root)
                if source is None:
                    source = sources.create(conn, root, "Uploads")
                elif not source["enabled"]:
                    raise ApiError(
                        409, "UPLOAD_SOURCE_DISABLED", "Enable the upload source before uploading."
                    )
                _, patterns = sources.policy(conn, guard, source)
                verify_destination(guard, root_fd, directory_fd, folder)
                for original, (temporary, size) in zip(names, staged, strict=True):
                    filename = publish_upload(directory_fd, temporary, original, folder, patterns)
                    rollback.callback(remove_upload, directory_fd, filename)
                    uploaded.append(
                        UploadedFile(
                            filename=filename,
                            relative_path=f"{folder}/{filename}",
                            size_bytes=size,
                        )
                    )
                # Removing staged hard links can change ctime of the published files.
                staging.close()
                verify_destination(guard, root_fd, directory_fd, folder)
                job = jobs.queue(conn, source["id"], "incremental")
                for ordinal, item in enumerate(uploaded):
                    receipt = new_id()
                    key = f"{origin_key}:{ordinal}" if origin_key else receipt
                    category, mime_type = asset_type(Path(item.filename).suffix.lower(), folder)
                    now = utcnow()
                    conn.execute(
                        insert(inbox_items).values(
                            id=receipt,
                            channel=channel,
                            origin_key=key,
                            source_id=source["id"],
                            status="RECEIVED",
                            filename=item.filename,
                            relative_path=item.relative_path,
                            size_bytes=item.size_bytes,
                            mime_type=mime_type,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    publish(
                        conn,
                        "asset.received",
                        f"asset.received:{receipt}",
                        {
                            "inbox_item_id": receipt,
                            "source_id": source["id"],
                            "job_id": job["id"],
                            "channel": channel,
                            "filename": item.filename,
                            "relative_path": item.relative_path,
                            "size_bytes": item.size_bytes,
                            "file_type": category,
                            "extension": Path(item.filename).suffix.lower(),
                        },
                        at=now,
                    )
                if after_publish is not None:
                    after_publish(conn, source["id"], job["id"], uploaded)
            rollback.pop_all()
    return UploadResponse(source_id=source["id"], job_id=job["id"], uploaded=uploaded)
