import os
import stat
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from errno import ENOENT
from fnmatch import fnmatchcase
from pathlib import Path
from typing import BinaryIO

from app.core.config import SQLITE_SIDECAR_SUFFIXES, Config, overlap
from app.core.errors import ApiError

DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC

SENSITIVE_DIRECTORIES = {
    ".git",
    ".ssh",
    ".gnupg",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".cache",
    "cache",
    ".mozilla",
    ".thunderbird",
}
SENSITIVE_PROFILES = {
    (".config", "google-chrome"),
    (".config", "chromium"),
    (".config", "brave-browser"),
    (".config", "microsoft-edge"),
    (".config", "vivaldi"),
}
SENSITIVE_FILENAMES = (
    ".env",
    ".env.*",
    "id_rsa*",
    "id_ed25519*",
    "id_ecdsa*",
    "id_dsa*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.kdbx",
    "*credentials*",
    "*secret*",
    "*token*.json",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".lifevault-upload-*.part",
    ".lifevault-delete-*.part",
    ".lifevault-source",
)


def excluded(path: Path, patterns: Sequence[str]) -> bool:
    if not patterns:
        return False
    return any(
        fnmatchcase(parent.as_posix(), pattern) or fnmatchcase(parent.name, pattern)
        for parent in (path, *path.parents)
        if parent != Path(".")
        for pattern in patterns
    )


def sensitive(path: Path) -> bool:
    parts = tuple(part.casefold() for part in path.parts)
    return (
        any(part in SENSITIVE_DIRECTORIES for part in parts)
        or any(pair in SENSITIVE_PROFILES for pair in zip(parts, parts[1:], strict=False))
        or any(fnmatchcase(part, pattern) for part in parts for pattern in SENSITIVE_FILENAMES)
    )


def normalized(path: str | Path) -> Path:
    raw = os.fspath(path)
    parsed = Path(raw)
    if not raw or "\x00" in raw or ".." in parsed.parts:
        raise ApiError(400, "INVALID_PATH", "Path contains an invalid component.")
    return parsed


@contextmanager
def parent_fd(path: Path, *, create_missing: bool = False) -> Iterator[tuple[int, str]]:
    fd = os.open("/", DIRECTORY_FLAGS)
    try:
        for part in path.parts[1:-1]:
            next_fd = open_directory_at(fd, part, create_missing=create_missing)
            os.close(fd)
            fd = next_fd
        yield fd, path.name or "."
    finally:
        os.close(fd)


def open_directory_at(parent: int, name: str, *, create_missing: bool = False) -> int:
    try:
        return os.open(name, DIRECTORY_FLAGS, dir_fd=parent)
    except FileNotFoundError:
        if not create_missing:
            raise
        with suppress(FileExistsError):
            os.mkdir(name, mode=0o700, dir_fd=parent)
        return os.open(name, DIRECTORY_FLAGS, dir_fd=parent)


class PathGuard:
    def __init__(self, config: Config):
        roots = [normalized(root) for root in config.allowed_roots]
        if any(not root.is_absolute() for root in roots):
            raise ValueError("LIFEVAULT_ALLOWED_ROOTS requires absolute paths")
        canonical = [path.resolve() for path in roots if not sensitive(path)]
        self.upload_root = config.upload_dir
        if self.upload_root is not None:
            if sensitive(self.upload_root) or any(
                root != self.upload_root and root.is_relative_to(self.upload_root)
                for root in canonical
            ):
                raise ValueError("LIFEVAULT_UPLOAD_DIR overlaps a protected source path.")
            canonical.append(self.upload_root)
        self.allowed_roots = tuple(dict.fromkeys(canonical))
        self.lexical_roots = (*self.allowed_roots, *(path for path in roots if not sensitive(path)))
        self.state_root = config.data_dir.resolve() if config.data_dir else None
        self.cache_root = config.thumbnail_dir.resolve()
        self.managed_roots = (config.backup_dir, config.models_dir)
        if any(
            root.is_relative_to(managed)
            for root in self.allowed_roots
            for managed in self.managed_roots
        ):
            raise ValueError("Backup and model directories must be separate from source roots.")
        db_path = config.db_path.resolve()
        self.private_paths = {Path(f"{db_path}{suffix}") for suffix in SQLITE_SIDECAR_SUFFIXES}
        if any(root.is_relative_to(self.cache_root) for root in self.allowed_roots):
            raise ValueError("The thumbnail directory cannot contain an allowed source root.")

    def overlaps_writable_storage(self, root: Path) -> bool:
        return (
            self.cache_root.is_relative_to(root)
            or root.is_relative_to(self.cache_root)
            or any(path.is_relative_to(root) for path in self.private_paths)
            or any(overlap(root, path) for path in self.managed_roots)
            or (
                self.upload_root is not None
                and root != self.upload_root
                and self.upload_root.is_relative_to(root)
            )
        )

    @contextmanager
    def open_upload_root(self, *, create_missing: bool = False) -> Iterator[int]:
        root = self.upload_root
        if root is None:
            raise ApiError(400, "UPLOAD_DISABLED", "File uploads are disabled.")
        with parent_fd(root, create_missing=create_missing) as (parent, name):
            fd = open_directory_at(parent, name, create_missing=create_missing)
            try:
                yield fd
            finally:
                os.close(fd)

    @staticmethod
    def canonical(path: Path) -> Path:
        try:
            return Path(os.path.realpath(path, strict=True))
        except (OSError, ValueError) as exc:
            raise ApiError(404, "PATH_UNAVAILABLE", "Path is missing or unreadable.") from exc

    def check(self, path: Path, *, registration: bool = False) -> None:
        roots = self.lexical_roots if registration else self.allowed_roots
        if not any(path.is_relative_to(root) for root in roots):
            raise ApiError(
                403,
                "PATH_OUTSIDE_ALLOWLIST",
                "Requested path is outside authorized data source roots.",
            )
        if (
            sensitive(path)
            or path in self.private_paths
            or path.is_relative_to(self.cache_root)
            or any(path.is_relative_to(root) for root in self.managed_roots)
            or (
                self.state_root is not None
                and path.is_relative_to(self.state_root)
                and (self.upload_root is None or not path.is_relative_to(self.upload_root))
            )
        ):
            raise ApiError(403, "PATH_EXCLUDED", "Requested path is excluded.")

    def source(self, raw: str | Path, *, registered: bool = False) -> Path:
        path = normalized(raw)
        if not path.is_absolute():
            raise ApiError(400, "INVALID_PATH", "Data source paths must be absolute.")
        self.check(path, registration=not registered)
        canonical = self.canonical(path)
        self.check(canonical)
        if registered and canonical != path:
            raise ApiError(403, "SOURCE_ROOT_CHANGED", "The registered source path has changed.")
        if self.overlaps_writable_storage(canonical):
            raise ApiError(
                403, "PATH_EXCLUDED", "The source overlaps LifeVault's writable storage."
            )
        try:
            with parent_fd(canonical) as (fd, name):
                directory = os.open(name, DIRECTORY_FLAGS, dir_fd=fd)
                os.close(directory)
        except NotADirectoryError as exc:
            raise ApiError(400, "NOT_A_DIRECTORY", "Data source path must be a directory.") from exc
        except OSError as exc:
            raise ApiError(404, "PATH_UNAVAILABLE", "Path is missing or unreadable.") from exc
        return canonical

    def target(self, root: Path, relative: str | Path, patterns: Sequence[str]) -> Path:
        relative = normalized(relative)
        if relative.is_absolute() or relative == Path("."):
            raise ApiError(400, "INVALID_PATH", "Asset path must be relative to its source.")
        if excluded(relative, patterns):
            raise ApiError(403, "PATH_EXCLUDED", "Requested path is excluded.")
        lexical = root / relative
        self.check(lexical)
        canonical = self.canonical(lexical)
        if not canonical.is_relative_to(root):
            raise ApiError(403, "PATH_OUTSIDE_SOURCE", "Requested path is outside the source.")
        self.check(canonical)
        if excluded(canonical.relative_to(root), patterns):
            raise ApiError(403, "PATH_EXCLUDED", "Requested path is excluded.")
        return canonical

    def info(self, root: Path, relative: str | Path, patterns: Sequence[str]) -> os.stat_result:
        target = self.target(root, relative, patterns)
        try:
            with parent_fd(target) as (fd, name):
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except OSError as exc:
            raise ApiError(404, "PATH_UNAVAILABLE", "Path is missing or unreadable.") from exc
        if not stat.S_ISREG(info.st_mode):
            raise ApiError(404, "NOT_A_FILE", "Requested path is not a regular file.")
        return info

    @staticmethod
    def open_regular(target: Path) -> BinaryIO:
        try:
            with parent_fd(target) as (fd, name):
                file_fd = os.open(name, FILE_FLAGS, dir_fd=fd)
            try:
                if stat.S_ISREG(os.fstat(file_fd).st_mode):
                    return os.fdopen(file_fd, "rb")
            except BaseException:
                os.close(file_fd)
                raise
            os.close(file_fd)
        except OSError as exc:
            raise ApiError(404, "PATH_UNAVAILABLE", "Path is missing or unreadable.") from exc
        raise ApiError(404, "NOT_A_FILE", "Requested path is not a regular file.")

    def open_asset(self, root: Path, relative: str | Path, patterns: Sequence[str]) -> BinaryIO:
        return self.open_regular(self.target(root, relative, patterns))

    def upload_asset_path(self, relative: str) -> Path:
        path = normalized(relative)
        if self.upload_root is None or path.is_absolute() or path == Path("."):
            raise ApiError(403, "DELETE_UNSAFE_PATH", "The file must be inside the upload root.")
        target = self.upload_root / path
        self.check(target)
        return target

    def thumbnail_path(self, name: str) -> Path:
        if Path(name).name != name or Path(name).suffix not in {".webp", ".png"} or "\x00" in name:
            raise ApiError(404, "THUMBNAIL_NOT_FOUND", "Thumbnail not found.")
        return self.cache_root / name

    def open_thumbnail(self, name: str) -> BinaryIO:
        return self.open_regular(self.thumbnail_path(name))

    @staticmethod
    @contextmanager
    def list_directory(target: Path):
        with parent_fd(target) as (fd, name):
            directory_fd = os.open(name, DIRECTORY_FLAGS, dir_fd=fd)
        try:
            with os.scandir(directory_fd) as entries:
                yield entries
        finally:
            os.close(directory_fd)

    def walk(
        self,
        root: Path,
        patterns: Sequence[str],
        check_cancel: Callable[[], None],
    ) -> tuple[dict[str, os.stat_result], set[Path]]:
        files: dict[str, os.stat_result] = {}
        unreadable = set()
        pending = [Path(".")]
        while pending:
            check_cancel()
            relative = pending.pop()
            try:
                target = root if relative == Path(".") else self.target(root, relative, patterns)
                if target != root / relative:
                    continue
                with self.list_directory(target) as entries:
                    for entry in entries:
                        self.collect_entry(root, relative, entry, patterns, pending, files)
            except ApiError as exc:
                if relative == Path("."):
                    raise
                if exc.status == 404:
                    unreadable.add(relative)
            except OSError:
                if relative == Path("."):
                    raise
                unreadable.add(relative)
        return files, unreadable

    def watch_stat(self, root: Path, patterns: Sequence[str], raw: str) -> os.stat_result:
        path = Path(raw)
        relative = path.relative_to(root)
        try:
            self.check(path)
            if excluded(relative, patterns):
                raise FileNotFoundError(ENOENT, "Path is excluded.")
            with parent_fd(path) as (fd, name):
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode) and path != root:
                return self.info(root, relative, patterns)
            if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                raise FileNotFoundError(ENOENT, "Path is unavailable.")
            return info
        except ApiError as exc:
            raise FileNotFoundError(ENOENT, "Path is unavailable.") from exc

    def collect_entry(self, root, relative, entry, patterns, pending, files):
        candidate = relative / entry.name
        if excluded(candidate, patterns) or sensitive(root / candidate):
            return
        try:
            candidate.as_posix().encode("utf-8")
            if entry.is_dir(follow_symlinks=False):
                pending.append(candidate)
            elif entry.is_symlink():
                files[candidate.as_posix()] = self.info(root, candidate, patterns)
            elif entry.is_file(follow_symlinks=False):
                self.check(root / candidate)
                files[candidate.as_posix()] = entry.stat(follow_symlinks=False)
        except (ApiError, OSError, UnicodeError):
            return
