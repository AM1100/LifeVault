import json
import logging
import os
import stat
from contextlib import ExitStack
from itertools import count
from pathlib import Path

from sqlalchemy import delete, insert, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.ai.embedding_jobs import photo_description, refresh_photo_embeddings
from app.core.errors import ApiError, missing
from app.core.organize_paths import path_parts
from app.core.path_guard import excluded, parent_fd
from app.database.engine import new_id, timestamp, utcnow
from app.inbox.ingest import require_mount
from app.inbox.state import transition
from app.models.tables import asset_contents, asset_tags, assets, organize_logs, tags
from app.repositories import jobs, sources
from app.repositories.assets import summaries, sync_fts, upload_source_id
from app.repositories.settings import preferences
from app.search.tokenizer import segment

logger = logging.getLogger(__name__)
MOVE_ACTIONS = ("auto_move", "manual_move", "accept_review", "undo")


def managed_asset(conn, guard, asset_id):
    row = conn.execute(select(assets).where(assets.c.id == asset_id)).mappings().first()
    if row is None:
        raise missing("asset")
    if row["source_id"] != upload_source_id(conn, guard.upload_root):
        raise ApiError(403, "READ_ONLY_SOURCE", "Only assets in managed storage can be organized.")
    return row


def safe_parts(value, depth=None):
    try:
        return path_parts(value, depth)
    except ValueError as exc:
        raise ApiError(400, "INVALID_ORGANIZE_PATH", str(exc)) from exc


def stat_regular(path, fd):
    info = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
    if (
        not stat.S_ISREG(info.st_mode)
        or Path(os.path.realpath(path, strict=True)) != path
        or not os.path.samestat(info, path.lstat())
    ):
        raise ApiError(
            403, "UNSAFE_ORGANIZE_PATH", "The file must be a regular file in managed storage."
        )
    return info


def ensure_directory(path, fd):
    info = path.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or not os.path.samestat(info, os.fstat(fd))
        or (Path(os.path.realpath(path, strict=True)) != path)
    ):
        raise ApiError(403, "UNSAFE_ORGANIZE_PATH", "The destination directory is unsafe.")


def restore_move(src, source_fd, dest, dest_fd, expected):
    try:
        if not os.path.samestat(expected, os.stat(dest, dir_fd=dest_fd, follow_symlinks=False)):
            return
        try:
            os.link(dest, src, src_dir_fd=dest_fd, dst_dir_fd=source_fd, follow_symlinks=False)
        except FileExistsError:
            if not os.path.samestat(
                expected, os.stat(src, dir_fd=source_fd, follow_symlinks=False)
            ):
                raise
        os.unlink(dest, dir_fd=dest_fd)
    except OSError:
        logger.error("A managed file move could not be rolled back; the moved file was retained.")


def physical_move(
    conn, guard, row, directory, filename, patterns, handles, rollback, *, strict_target=False
):
    root = guard.upload_root
    old = root.joinpath(*safe_parts(row["relative_path"]))
    target_dir = root.joinpath(*directory)
    guard.check(old)
    guard.check(target_dir)
    if excluded(Path(*directory), patterns) or excluded(Path(row["relative_path"]), patterns):
        raise ApiError(403, "PATH_EXCLUDED", "The path is excluded from managed storage.")
    source_fd, old_name = handles.enter_context(parent_fd(old))
    before = stat_regular(old, source_fd)
    dest_fd, _ = handles.enter_context(parent_fd(target_dir / "_file", create_missing=True))
    ensure_directory(target_dir, dest_fd)
    if old == target_dir / filename:
        return old.relative_to(root).as_posix(), before

    stem, extension = os.path.splitext(filename)
    for index in count(1):
        if index == 1:
            name = filename
        else:
            if strict_target:
                raise ApiError(409, "INBOX_TARGET_CONFLICT", "The archive destination is occupied.")
            suffix = f" ({index}){extension}"
            room = 255 - len(suffix.encode())
            if room < 1:
                raise ApiError(400, "INVALID_ORGANIZE_PATH", "The filename is too long to rename.")
            name = (stem.encode()[:room].decode(errors="ignore") or "_") + suffix
        new = target_dir / name
        relative = new.relative_to(root).as_posix()
        guard.check(new)
        if excluded(Path(relative), patterns):
            raise ApiError(403, "PATH_EXCLUDED", "The destination is excluded.")
        if conn.scalar(
            select(assets.c.id).where(
                assets.c.source_id == row["source_id"],
                assets.c.relative_path == relative,
            )
        ):
            continue
        try:
            os.link(old_name, name, src_dir_fd=source_fd, dst_dir_fd=dest_fd, follow_symlinks=False)
        except FileExistsError:
            continue
        rollback.callback(restore_move, old_name, source_fd, name, dest_fd, before)
        if not os.path.samestat(before, stat_regular(old, source_fd)) or not os.path.samestat(
            before,
            stat_regular(new, dest_fd),
        ):
            raise ApiError(409, "ORGANIZE_FILE_CHANGED", "The file changed during the move.")
        ensure_directory(old.parent, source_fd)
        ensure_directory(target_dir, dest_fd)
        os.unlink(old_name, dir_fd=source_fd)
        return relative, stat_regular(new, dest_fd)
    raise AssertionError("The filename candidate sequence cannot end.")


def write_log(conn, row, action, to_path, operator, reason, confidence=None):
    conn.execute(
        insert(organize_logs).values(
            id=new_id(),
            asset_id=row["id"],
            action=action,
            from_path=row["relative_path"],
            to_path=to_path,
            operator=operator,
            reason=reason,
            confidence=confidence,
            created_at=utcnow(),
        )
    )


def apply_tags(conn, asset_id, names):
    names = list(dict.fromkeys(names))
    conn.execute(
        delete(asset_tags).where(asset_tags.c.asset_id == asset_id, asset_tags.c.source == "ai")
    )
    if not names:
        return
    conn.execute(
        sqlite_insert(tags).on_conflict_do_nothing(),
        [{"id": new_id(), "name": name, "created_at": utcnow()} for name in names],
    )
    tag_ids = conn.scalars(select(tags.c.id).where(tags.c.name.in_(names))).all()
    conn.execute(
        sqlite_insert(asset_tags).on_conflict_do_nothing(),
        [{"asset_id": asset_id, "tag_id": tag_id, "source": "ai"} for tag_id in tag_ids],
    )


def log_payload(log):
    return {**log, "created_at": timestamp(log["created_at"])}


def choose_undo(conn, row, depth, expected_move_id=None):
    latest = (
        conn.execute(
            select(organize_logs)
            .where(
                organize_logs.c.asset_id == row["id"],
                organize_logs.c.action.in_(MOVE_ACTIONS),
                organize_logs.c.from_path != organize_logs.c.to_path,
            )
            .order_by(organize_logs.c.created_at.desc(), organize_logs.c.id.desc())
            .limit(1)
        )
        .mappings()
        .first()
    )
    if (
        latest is None
        or latest["action"] == "undo"
        or latest["to_path"] != row["relative_path"]
        or (expected_move_id is not None and latest["id"] != expected_move_id)
    ):
        raise ApiError(409, "NOTHING_TO_UNDO", "There is no current move to undo.")
    parts = safe_parts(latest["from_path"], depth + 1)
    return parts[:-1], parts[-1]


def move_asset(
    db,
    guard,
    asset_id,
    *,
    action,
    options=None,
    expected=None,
    job_id=None,
    expected_move_id=None,
    strict_target=False,
):
    options = options or {}
    try:
        with ExitStack() as handles, ExitStack() as rollback:
            with db.write() as conn:
                row = managed_asset(conn, guard, asset_id)
                if (
                    job_id is not None and jobs.row(conn, job_id)["status"] not in jobs.RUNNING
                ) or (
                    expected is not None and (row["updated_at"], row["relative_path"]) != expected
                ):
                    raise ApiError(
                        409, "ORGANIZE_ASSET_CHANGED", "The asset changed during analysis."
                    )
                settings = preferences(conn)
                depth = settings["ai_max_folder_depth"]
                if action == "undo":
                    directories, filename = choose_undo(conn, row, depth, expected_move_id)
                else:
                    folder = options.get("target_folder", row["suggested_folder"])
                    if not folder:
                        raise ApiError(
                            400, "ORGANIZE_FOLDER_REQUIRED", "Choose a destination folder."
                        )
                    directories = safe_parts(folder, depth)
                    filename = safe_parts(row["filename"], 1)[0]
                if action == "auto_move":
                    verify_auto_destination(guard, directories, options, settings)
                source = sources.row(conn, row["source_id"])
                mount_fd = handles.enter_context(guard.open_upload_root())
                require_mount(source, mount_fd)
                _, patterns = sources.policy(conn, guard, source)
                relative, info = physical_move(
                    conn,
                    guard,
                    row,
                    directories,
                    filename,
                    patterns,
                    handles,
                    rollback,
                    strict_target=strict_target,
                )
                now = utcnow()
                path = Path(relative)
                metadata = json.loads(row["metadata_json"])
                metadata["_ctime_ns"] = info.st_ctime_ns
                status = {
                    "auto_move": "auto_organized",
                    "accept_review": "manual_organized",
                    "undo": "pending_review",
                }[action]
                values = {
                    "relative_path": relative,
                    "directory": "" if path.parent == Path(".") else path.parent.as_posix(),
                    "filename": path.name,
                    "mtime_ns": info.st_mtime_ns,
                    "metadata_json": json.dumps(metadata),
                    "organize_status": status,
                    "organized_at": now if action != "undo" else None,
                    "organize_error": None,
                    "updated_at": now,
                }
                previous_description = photo_description(conn, row)
                if action != "undo":
                    summary = options.get("summary", row["suggested_summary"])
                    values.update(
                        summary=summary,
                        summary_source=(
                            "ai" if action == "auto_move" or "summary" not in options else "manual"
                        )
                        if summary
                        else "none",
                    )
                    apply_tags(
                        conn, asset_id, options.get("tags", json.loads(row["suggested_tags_json"]))
                    )
                if action == "auto_move":
                    values.update(suggestion_values(options))
                conn.execute(update(assets).where(assets.c.id == asset_id).values(**values))
                transition(
                    conn,
                    asset_id,
                    "UNDONE" if action == "undo" else "ARCHIVED",
                    relative=relative,
                    filename=path.name,
                )
                stored_text = conn.scalar(
                    select(asset_contents.c.segmented_text).where(
                        asset_contents.c.asset_id == asset_id
                    )
                )
                sync_fts(
                    conn,
                    asset_id,
                    {
                        "filename_seg": segment(path.name),
                        "path_seg": segment(relative),
                        "content_seg": stored_text or "",
                    },
                )
                write_log(
                    conn,
                    row,
                    action,
                    relative,
                    "agy" if action == "auto_move" else "user",
                    "Undo the latest move."
                    if action == "undo"
                    else options.get("reason", row["organize_reason"]),
                    options.get("confidence", row["organize_confidence"])
                    if action != "undo"
                    else None,
                )
                if job_id is None:
                    jobs.requeue_running(conn, row["source_id"])
                updated = managed_asset(conn, guard, asset_id)
                if photo_description(conn, updated) != previous_description:
                    refresh_photo_embeddings(conn, [asset_id])
                response = summaries(conn, [updated], guard.upload_root)[0]
            rollback.pop_all()
    except FileNotFoundError as exc:
        raise ApiError(
            404, "ORGANIZE_FILE_MISSING", "The original managed file is unavailable."
        ) from exc
    except (NotADirectoryError, IsADirectoryError) as exc:
        raise ApiError(403, "UNSAFE_ORGANIZE_PATH", "A managed path is unsafe.") from exc
    except OSError as exc:
        raise ApiError(409, "ORGANIZE_MOVE_FAILED", "The file could not be moved safely.") from exc
    return response


def verify_auto_destination(guard, directories, options, settings):
    path = guard.upload_root.joinpath(*directories)
    new_subfolders = len(directories) > 1 and not path.is_dir()
    if (
        not settings["ai_organize_enabled"]
        or not settings["ai_auto_archive_enabled"]
        or options["confidence"] < settings["ai_confidence_threshold"]
        or not options["has_content"]
        or directories[0] not in settings["managed_top_folders"]
        or (
            (options["is_new_folder"] or new_subfolders) and not settings["ai_allow_new_subfolders"]
        )
    ):
        raise ApiError(409, "ORGANIZE_REVIEW_REQUIRED", "The suggestion requires manual review.")


def suggestion_values(suggestion):
    return {
        "suggested_folder": suggestion["target_folder"],
        "suggested_tags_json": json.dumps(suggestion["tags"], ensure_ascii=False),
        "suggested_summary": suggestion["summary"],
        "organize_confidence": suggestion["confidence"],
        "organize_reason": suggestion["reason"],
    }
