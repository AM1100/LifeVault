import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.core.errors import ApiError
from app.core.path_guard import PathGuard, open_directory_at, parent_fd

SENTINEL = ".lifevault-source"
EMPTY_ROOT_ERROR = (
    "Empty root circuit breaker triggered: refusing to delete existing indexed assets"
)


class MountProblem(ApiError):
    def __init__(self, source_status: str, message: str):
        super().__init__(409, "SOURCE_UNAVAILABLE", message)
        self.source_status = source_status


def access_problem(exc: Exception) -> MountProblem:
    if isinstance(exc, PermissionError) or isinstance(exc.__cause__, PermissionError):
        return MountProblem("permission_denied", "The source directory is not readable.")
    if isinstance(exc, FileNotFoundError) or isinstance(exc.__cause__, FileNotFoundError):
        return MountProblem("unmounted", "The source directory is missing or unmounted.")
    return MountProblem(
        "inaccessible", "The source directory is inaccessible or no longer authorized."
    )


@contextmanager
def source_mount(
    guard: PathGuard, root_path: str, require_sentinel: bool
) -> Iterator[tuple[Path, int]]:
    try:
        root = guard.source(root_path, registered=True)
        with parent_fd(root) as (parent, name):
            directory = open_directory_at(parent, name)
    except (ApiError, OSError) as exc:
        raise access_problem(exc) from exc
    try:
        if require_sentinel:
            try:
                info = os.stat(SENTINEL, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError as exc:
                raise MountProblem(
                    "unmounted", "The required .lifevault-source marker is missing."
                ) from exc
            except OSError as exc:
                raise access_problem(exc) from exc
            if not stat.S_ISREG(info.st_mode):
                raise MountProblem("unmounted", "The required .lifevault-source marker is invalid.")
        yield root, directory
    finally:
        os.close(directory)


def mount_identity(fd):
    info = os.fstat(fd)
    return f"{info.st_dev}:{info.st_ino}:{getattr(os.fstatvfs(fd), 'f_fsid', 0)}"
