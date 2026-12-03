import hashlib
import json
import os
import re
from collections import defaultdict
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import or_, select, update

from app.ai.embedding_jobs import queue_new_embeddings
from app.ai.organize_jobs import queue_inbox
from app.automation.events import asset_facts, publish_for_job
from app.core.errors import ApiError
from app.core.path_guard import DIRECTORY_FLAGS, parent_fd
from app.core.source_mount import (
    EMPTY_ROOT_ERROR,
    MountProblem,
    access_problem,
    mount_identity,
    source_mount,
)
from app.database.engine import new_id, utcnow
from app.extractors.base import Extraction
from app.extractors.formats import asset_type, extractor_for
from app.inbox.state import transition
from app.indexer.leases import CURRENT
from app.models.tables import asset_operations, assets, data_sources, inbox_items, index_jobs
from app.repositories import sources
from app.repositories.assets import put_indexed_asset, remove_assets, utf8_filename
from app.search.tokenizer import segment

CACHE_ENTRY = re.compile(r"(?:[0-9a-f-]{36}-[0-9a-f]{64}\.(?:webp|png)|\.[0-9a-f-]{36}\.tmp)")


class JobStopped(Exception):
    pass


class FileChanged(Exception):
    pass


def same_file(first: os.stat_result, second: os.stat_result) -> bool:
    return (
        first.st_dev,
        first.st_ino,
        first.st_size,
        first.st_mtime_ns,
        first.st_ctime_ns,
    ) == (
        second.st_dev,
        second.st_ino,
        second.st_size,
        second.st_mtime_ns,
        second.st_ctime_ns,
    )


def hash_stream(stream, limit: int, check_cancel: Callable) -> str:
    digest = hashlib.sha256()
    consumed = 0
    while block := stream.read(512 * 1024):
        check_cancel()
        consumed += len(block)
        if consumed > limit:
            raise FileChanged
        digest.update(block)
    stream.seek(0)
    return digest.hexdigest()


def verify_snapshot(stream, expected):
    if not same_file(os.fstat(stream.fileno()), expected):
        raise FileChanged


def delta(files, prior, obscured):
    gone = [
        relative
        for relative in prior
        if relative not in files
        and not any(Path(relative).is_relative_to(parent) for parent in obscured)
    ]
    added = [relative for relative in files if relative not in prior]
    modified = [
        relative
        for relative, info in files.items()
        if relative in prior
        and (
            prior[relative]["size_bytes"] != info.st_size
            or prior[relative]["mtime_ns"] != info.st_mtime_ns
            or json.loads(prior[relative]["metadata_json"]).get("_ctime_ns") != info.st_ctime_ns
            or (
                prior[relative]["extraction_status"] == "unsupported"
                and extractor_for(prior[relative]["extension"]) is not None
            )
        )
    ]
    return gone, added, modified


class Scanner:
    def __init__(self, db, config, guard, parser):
        self.db = db
        self.config = config
        self.guard = guard
        self.parser = parser

    def snapshot(self, source_id: str, check_cancel: Callable):
        with self.db.read() as conn:
            source = sources.row(conn, source_id)
            sources.require_enabled(source)
            patterns = sources.patterns(conn, source)
            prior = {
                row["relative_path"]: row
                for row in conn.execute(
                    select(assets).where(
                        assets.c.source_id == source_id,
                    )
                ).mappings()
            }
        with source_mount(self.guard, source["root_path"], source["require_sentinel"]) as (
            root,
            mounted,
        ):
            observed = mount_identity(mounted)
            if source["expected_device_id"] and source["expected_device_id"] != observed:
                raise MountProblem("unmounted", "The source device has changed.")
            try:
                files, obscured = self.guard.walk(root, patterns, check_cancel)
            except (ApiError, OSError) as exc:
                raise access_problem(exc) from exc
            with source_mount(self.guard, source["root_path"], source["require_sentinel"]) as (
                _,
                checked,
            ):
                if not os.path.samestat(os.fstat(mounted), os.fstat(checked)):
                    raise MountProblem("unmounted", "The source mount changed during the scan.")
        with self.db.read() as conn:
            moving = conn.execute(
                select(asset_operations.c.from_path, asset_operations.c.to_path).where(
                    asset_operations.c.source_id == source_id,
                    asset_operations.c.status.in_(("VALIDATED", "EXECUTING", "RECOVERY_REQUIRED")),
                )
            ).all()
        for from_path, to_path in moving:
            for relative in {from_path, to_path}:
                files.pop(relative, None)
                prior.pop(relative, None)
        return root, patterns, prior, files, delta(files, prior, obscured), observed

    def check(self, source_id: str) -> dict:
        _, _, _, files, (gone, added, modified), _ = self.snapshot(source_id, lambda: None)
        return {
            "source_id": source_id,
            "total_files": len(files),
            "missing": sorted(gone),
            "added": sorted(added),
            "modified": sorted(modified),
        }

    def moves(self, root, patterns, prior, files, gone, added, check_cancel):
        previous = defaultdict(list)
        possible_sizes = set()
        for relative in gone:
            asset = prior[relative]
            if asset["sha256"]:
                key = (asset["size_bytes"], asset["sha256"])
                previous[key].append(relative)
                possible_sizes.add(asset["size_bytes"])
        incoming = defaultdict(list)
        for relative in added:
            check_cancel()
            info = files[relative]
            if info.st_size not in possible_sizes or info.st_size > self.config.max_bytes:
                continue
            try:
                with self.guard.open_asset(root, relative, patterns) as stream:
                    verify_snapshot(stream, info)
                    digest = hash_stream(stream, self.config.max_bytes, check_cancel)
                    verify_snapshot(stream, info)
            except (ApiError, OSError, FileChanged):
                continue
            incoming[(info.st_size, digest)].append(relative)
        return {
            target[0]: previous[key][0]
            for key, target in incoming.items()
            if len(target) == 1 and len(previous[key]) == 1
        }

    def run(self, job, check_cancel):
        job_id, source_id = job["id"], job["source_id"]
        root, patterns, prior, files, (gone, added, modified), device = self.snapshot(
            source_id, check_cancel
        )
        if prior and not files:
            raise MountProblem("unmounted", EMPTY_ROOT_ERROR)
        renames = self.moves(root, patterns, prior, files, gone, added, check_cancel)
        changed = set(added) | set(modified)
        pending_deletions = set(gone) - set(renames.values())
        self.begin_parsing(
            job_id,
            len(files) if job["mode"] == "full" else len(changed),
            [prior[relative]["id"] for relative in pending_deletions],
            device,
        )

        for relative, info in files.items():
            check_cancel()
            previous = prior.get(relative)
            moved = renames.get(relative)
            if moved:
                previous = prior[moved]
            if job["mode"] != "full" and relative not in changed:
                if previous["index_status"] == "failed":
                    self.update_total(job_id)
                else:
                    continue
            self.index_file(
                job, root, patterns, relative, info, previous, bool(moved), check_cancel
            )

        self.complete(job_id, source_id)
        self.prune_thumbnails()

    def update_total(self, job_id):
        with self.db.write() as conn:
            self.require_running(conn, job_id)
            conn.execute(
                update(index_jobs)
                .where(index_jobs.c.id == job_id)
                .values(
                    total_files=index_jobs.c.total_files + 1,
                )
            )

    def begin_parsing(self, job_id, count, deletions, device):
        with self.db.write() as conn:
            self.require_running(conn, job_id)
            source_id = conn.scalar(select(index_jobs.c.source_id).where(index_jobs.c.id == job_id))
            source = sources.row(conn, source_id)
            with source_mount(self.guard, source["root_path"], source["require_sentinel"]) as (
                _,
                fd,
            ):
                if device != mount_identity(fd) or source["expected_device_id"] not in (
                    None,
                    device,
                ):
                    raise MountProblem(
                        "unmounted", "The source device changed before index updates."
                    )
            if source["expected_device_id"] is None:
                conn.execute(
                    update(data_sources)
                    .where(data_sources.c.id == source_id)
                    .values(expected_device_id=device)
                )
            remove_assets(conn, deletions)
            conn.execute(
                update(index_jobs)
                .where(index_jobs.c.id == job_id)
                .values(
                    status="parsing",
                    total_files=count,
                )
            )

    def complete(self, job_id, source_id):
        now = utcnow()
        with self.db.write() as conn:
            self.require_running(conn, job_id)
            conn.execute(
                update(index_jobs)
                .where(index_jobs.c.id == job_id)
                .values(
                    status="completed",
                    finished_at=now,
                )
            )
            was_unavailable = conn.scalar(
                select(data_sources.c.status).where(data_sources.c.id == source_id)
            ) in {"unmounted", "permission_denied", "inaccessible"}
            conn.execute(
                update(data_sources)
                .where(data_sources.c.id == source_id)
                .values(
                    last_scanned_at=now,
                    status="healthy",
                    last_error=None,
                )
            )
            if was_unavailable:
                publish_for_job(
                    conn,
                    job_id,
                    "storage.recovered",
                    f"storage.recovered:{job_id}",
                    {
                        "source_id": source_id,
                        "storage_status": "healthy",
                    },
                )
            queue_new_embeddings(conn, source_id)
            queue_inbox(conn, self.guard, source_id, self.config)

    @staticmethod
    def require_running(conn, job_id):
        found = conn.execute(
            select(index_jobs.c.status, index_jobs.c.worker_id, index_jobs.c.fence).where(
                index_jobs.c.id == job_id
            )
        ).first()
        expected = CURRENT.get()
        if (
            found is None
            or found.status not in {"scanning", "parsing"}
            or (expected is not None and expected != (job_id, found.worker_id, found.fence))
        ):
            raise JobStopped

    def index_file(self, job, root, patterns, relative, info, previous, moved, check_cancel):
        filename, directory, extension = utf8_filename(relative)
        category, mime_type = asset_type(extension, directory)
        digest, extraction = self.read_file(root, patterns, relative, info, extension, check_cancel)
        # A rename candidate can change between the move check and extraction.
        stale_move = previous if moved and digest != previous["sha256"] else None
        if stale_move:
            previous = None
        now = utcnow()
        asset_id = previous["id"] if previous else new_id()
        old_thumbnail = previous["thumbnail_path"] if previous else None
        thumbnail = None
        status = "failed" if extraction.status == "failed" else "indexed"
        values = {
            "id": asset_id,
            "source_id": job["source_id"],
            "relative_path": relative,
            "directory": directory,
            "filename": filename,
            "extension": extension,
            "mime_type": mime_type,
            "category": category,
            "size_bytes": info.st_size,
            "mtime_ns": info.st_mtime_ns,
            "modified_at": datetime.fromtimestamp(info.st_mtime, UTC).replace(tzinfo=None),
            "sha256": digest,
            "index_status": status,
            "extraction_status": extraction.status,
            "error_message": extraction.error,
            "metadata_json": json.dumps({**extraction.metadata, "_ctime_ns": info.st_ctime_ns}),
            "thumbnail_path": None,
            "created_at": previous["created_at"] if previous else now,
            "updated_at": now,
        }
        segmented = {
            "filename_seg": segment(filename),
            "path_seg": segment(relative),
            "content_seg": segment(extraction.text),
        }
        try:
            with self.db.write() as conn:
                self.require_running(conn, job["id"])
                if extraction.thumbnail:
                    with suppress(OSError):
                        thumbnail = self.save_thumbnail(asset_id, digest, extraction)
                        values["thumbnail_path"] = thumbnail
                if stale_move:
                    remove_assets(conn, [stale_move["id"]])
                put_indexed_asset(conn, previous, values, extraction, segmented)
                receipt = conn.execute(
                    select(inbox_items.c.id, inbox_items.c.channel)
                    .where(
                        inbox_items.c.source_id == job["source_id"],
                        inbox_items.c.relative_path == relative,
                        or_(inbox_items.c.asset_id.is_(None), inbox_items.c.asset_id == asset_id),
                        inbox_items.c.status.in_(("RECEIVED", "PROCESSING")),
                    )
                    .order_by(inbox_items.c.created_at.desc())
                    .limit(1)
                ).first()
                if receipt:
                    conn.execute(
                        update(inbox_items)
                        .where(inbox_items.c.id == receipt.id)
                        .values(asset_id=asset_id, sha256=digest or None, updated_at=now)
                    )
                    transition(
                        conn,
                        asset_id,
                        "PENDING_REVIEW" if status == "indexed" else "FAILED",
                        error=None if status == "indexed" else "INBOX_INDEX_FAILED",
                    )
                if status == "indexed":
                    facts = asset_facts(conn, asset_id)
                    if receipt:
                        facts.update(channel=receipt.channel, inbox_item_id=receipt.id)
                    publish_for_job(
                        conn,
                        job["id"],
                        "asset.indexed",
                        f"asset.indexed:{job['id']}:{asset_id}",
                        facts,
                    )
                    if facts["is_duplicate"]:
                        publish_for_job(
                            conn,
                            job["id"],
                            "asset.duplicate_detected",
                            f"asset.duplicate_detected:{asset_id}:{digest}",
                            facts,
                        )
                counter = (
                    index_jobs.c.failed_files
                    if status == "failed"
                    else index_jobs.c.succeeded_files
                )
                conn.execute(
                    update(index_jobs)
                    .where(index_jobs.c.id == job["id"])
                    .values(
                        {
                            index_jobs.c.processed_files: index_jobs.c.processed_files + 1,
                            counter: counter + 1,
                        }
                    )
                )
        except BaseException:
            if thumbnail and thumbnail != old_thumbnail:
                self.remove_thumbnail(thumbnail)
            raise

    def read_file(self, root, patterns, relative, info, extension, check_cancel):
        if info.st_size > self.config.max_bytes:
            return "", Extraction(status="failed", error="File exceeds the configured size limit.")
        digest = ""
        try:
            with self.guard.open_asset(root, relative, patterns) as stream:
                verify_snapshot(stream, info)
                digest = hash_stream(stream, self.config.max_bytes, check_cancel)
                extraction = self.parser.extract(stream, extension, check_cancel)
                verify_snapshot(stream, info)
                if not same_file(info, self.guard.info(root, relative, patterns)):
                    raise FileChanged
        except FileChanged:
            return "", Extraction(status="failed", error="File changed during indexing.")
        except (ApiError, OSError):
            return "", Extraction(
                status="failed", error="File is no longer available for indexing."
            )
        return digest, extraction

    def save_thumbnail(self, asset_id, digest, extraction):
        name = f"{asset_id}-{digest}{extraction.thumbnail_extension}"
        temporary = f".{new_id()}.tmp"
        with parent_fd(self.guard.cache_root) as (parent, directory):
            fd = os.open(directory, DIRECTORY_FLAGS, dir_fd=parent)
            try:
                file_fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
                try:
                    with os.fdopen(file_fd, "wb") as output:
                        output.write(extraction.thumbnail)
                    os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
                finally:
                    with suppress(FileNotFoundError):
                        os.unlink(temporary, dir_fd=fd)
            finally:
                os.close(fd)
        return name

    def remove_thumbnail(self, name):
        with suppress(OSError), parent_fd(self.guard.cache_root / name) as (parent, filename):
            os.unlink(filename, dir_fd=parent)

    def prune_thumbnails(self):
        with self.db.read() as conn:
            used = set(
                conn.scalars(
                    select(assets.c.thumbnail_path).where(
                        assets.c.thumbnail_path.is_not(None),
                    )
                )
            )
        with suppress(OSError), parent_fd(self.guard.cache_root) as (parent, directory):
            fd = os.open(directory, DIRECTORY_FLAGS, dir_fd=parent)
            try:
                with os.scandir(fd) as entries:
                    for entry in entries:
                        if entry.name not in used and CACHE_ENTRY.fullmatch(entry.name):
                            with suppress(OSError):
                                os.unlink(entry.name, dir_fd=fd)
            finally:
                os.close(fd)
