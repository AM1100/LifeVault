import logging
import os
import stat
from contextlib import ExitStack
from dataclasses import dataclass
from errno import ELOOP, ENOTDIR
from pathlib import Path

from app.core.errors import ApiError
from app.core.path_guard import PathGuard, parent_fd
from app.database.engine import Database, new_id
from app.repositories import jobs
from app.repositories.assets import remove_assets, rows_for_deletion, upload_source_id

logger = logging.getLogger(__name__)


def unsafe_path() -> ApiError:
    return ApiError(
        403, "DELETE_UNSAFE_PATH", "Only regular files in writable storage can be deleted."
    )


def inspect_file(path: Path, directory_fd: int) -> os.stat_result | None:
    try:
        info = os.stat(path.name, dir_fd=directory_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise unsafe_path()
    try:
        if Path(os.path.realpath(path, strict=True)) == path and os.path.samestat(
            info, path.lstat()
        ):
            return info
    except FileNotFoundError as exc:
        raise unsafe_path() from exc
    raise unsafe_path()


@dataclass(frozen=True)
class DeletionTarget:
    path: Path
    directory_fd: int
    info: os.stat_result

    def stage(self, rollback: ExitStack, cleanup: ExitStack) -> None:
        current = inspect_file(self.path, self.directory_fd)
        if current is None:
            return
        if not os.path.samestat(self.info, current):
            raise ApiError(
                409, "DELETE_FILE_CHANGED", "A file changed while the deletion was being prepared."
            )

        temporary = f".lifevault-delete-{new_id()}.part"
        try:
            os.rename(
                self.path.name,
                temporary,
                src_dir_fd=self.directory_fd,
                dst_dir_fd=self.directory_fd,
            )
        except FileNotFoundError:
            return
        rollback.callback(self.restore, temporary)
        cleanup.callback(self.finish, temporary)
        moved = os.stat(temporary, dir_fd=self.directory_fd, follow_symlinks=False)
        if not os.path.samestat(self.info, moved):
            raise ApiError(
                409, "DELETE_FILE_CHANGED", "A file changed while the deletion was being prepared."
            )

    def restore(self, temporary: str) -> None:
        try:
            # Preserve any new entry that appeared at the original name.
            os.link(
                temporary,
                self.path.name,
                src_dir_fd=self.directory_fd,
                dst_dir_fd=self.directory_fd,
                follow_symlinks=False,
            )
            os.unlink(temporary, dir_fd=self.directory_fd)
        except OSError:
            logger.error("A staged deletion could not be restored. The staged file was preserved.")

    def finish(self, temporary: str) -> None:
        try:
            os.unlink(temporary, dir_fd=self.directory_fd)
        except FileNotFoundError:
            pass
        except OSError:
            logger.error("Unable to remove a staged deletion from writable storage.")


def deletion_targets(paths: list[Path], handles: ExitStack) -> list[DeletionTarget]:
    directories: dict[Path, int] = {}
    targets = []
    for path in dict.fromkeys(paths):
        if path.parent not in directories:
            try:
                directory_fd, _ = handles.enter_context(parent_fd(path))
            except FileNotFoundError:
                continue
            directories[path.parent] = directory_fd
        directory_fd = directories[path.parent]
        info = inspect_file(path, directory_fd)
        if info is not None:
            targets.append(DeletionTarget(path, directory_fd, info))
    return targets


def delete_assets(db: Database, guard: PathGuard, asset_ids: list[str]) -> int:
    ids = list(dict.fromkeys(asset_ids))
    try:
        with ExitStack() as handles, ExitStack() as rollback:
            # Purge staged files only after the database transaction has committed.
            cleanup = ExitStack()
            with db.write() as conn:
                records = rows_for_deletion(conn, ids)
                writable_source = upload_source_id(conn, guard.upload_root)
                if writable_source is None or any(
                    row["source_id"] != writable_source for row in records
                ):
                    raise ApiError(
                        403,
                        "READ_ONLY_SOURCE",
                        "Only assets in the upload inbox can be deleted.",
                    )

                paths = [guard.upload_asset_path(row["relative_path"]) for row in records]
                paths += [
                    guard.thumbnail_path(row["thumbnail_path"])
                    for row in records
                    if row["thumbnail_path"] is not None
                ]
                for target in deletion_targets(paths, handles):
                    target.stage(rollback, cleanup)
                jobs.requeue_running(conn, writable_source)
                remove_assets(conn, ids)
            rollback.pop_all()
            cleanup.close()
    except OSError as exc:
        if exc.errno in {ELOOP, ENOTDIR}:
            raise unsafe_path() from exc
        raise ApiError(
            503, "DELETE_STORAGE_UNAVAILABLE", "Unable to delete files from writable storage."
        ) from exc
    return len(ids)
