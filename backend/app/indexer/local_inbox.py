"""Explicitly configured, read-only local drop directory polling."""

import hashlib
import os
import stat
from contextlib import suppress
from time import time_ns

from sqlalchemy import select
from starlette.datastructures import UploadFile

from app.core.errors import ApiError
from app.core.path_guard import DIRECTORY_FLAGS, parent_fd, sensitive
from app.models.tables import inbox_items

STABLE_NS = 1_000_000_000
PER_POLL = 16


def fingerprint(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def already_received(service, key):
    with service.db.read() as conn:
        row = conn.execute(
            select(inbox_items.c.status, inbox_items.c.error_message).where(
                inbox_items.c.channel == "local_watch",
                inbox_items.c.origin_key == f"{key}:0",
            )
        ).first()
        return row and (
            row.status != "FAILED"
            or row.error_message
            not in {
                "INBOX_DISK_FULL",
                "INBOX_RECEIVE_FAILED",
                "RECOVERY_REQUIRED",
            }
        )


def receive_local(service, path, max_bytes, *, at=None):
    """Copy only stable regular files from the authorized directory, preserving originals."""
    now = time_ns() if at is None else at
    received = 0
    attempts = 0
    with parent_fd(path) as (parent, name):
        fd = os.open(name, DIRECTORY_FLAGS, dir_fd=parent)
        try:
            with os.scandir(fd) as entries:
                for entry in entries:
                    if attempts >= PER_POLL:
                        break
                    if entry.name.startswith(".") or sensitive(path / entry.name):
                        continue
                    with suppress(ApiError, OSError):
                        initial = entry.stat(follow_symlinks=False)
                        if (
                            not stat.S_ISREG(initial.st_mode)
                            or now - initial.st_ctime_ns < STABLE_NS
                        ):
                            continue
                        initial_key = fingerprint(initial)
                        key = hashlib.sha256(repr((entry.name, *initial_key)).encode()).hexdigest()
                        if already_received(service, key):
                            continue
                        source = os.open(
                            entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd
                        )
                        with os.fdopen(source, "rb") as stream:

                            def verify():
                                if fingerprint(os.fstat(stream.fileno())) != initial_key or (
                                    fingerprint(
                                        os.stat(entry.name, dir_fd=fd, follow_symlinks=False)
                                    )
                                    != initial_key
                                ):
                                    raise ApiError(
                                        409, "INBOX_SOURCE_CHANGED", "The dropped file changed."
                                    )

                            verify()
                            attempts += 1
                            service.ingest(
                                max_bytes,
                                [UploadFile(stream, filename=entry.name)],
                                None,
                                channel="local_watch",
                                origin_key=key,
                                verify_input=verify,
                            )
                        received += 1
        finally:
            os.close(fd)
    return received
