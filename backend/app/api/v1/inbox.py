"""Unified receipt listing and safe review operations."""

import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import Field
from sqlalchemy import func, select, update
from sqlalchemy.dialects.sqlite import insert

from app.ai.organize_jobs import enqueue
from app.api.v1.dependencies import runtime
from app.automation.rules import canonical
from app.core.errors import ApiError
from app.core.organize_paths import INBOX, path_parts
from app.database.engine import timestamp, utcnow
from app.inbox.state import transition
from app.models.tables import (
    asset_contents,
    asset_operations,
    assets,
    inbox_items,
    organize_logs,
    scheduler_state,
)
from app.repositories import jobs, sources
from app.repositories.settings import preferences
from app.schemas.input import Identifier, Input
from app.services.assets import open_original
from app.services.organize import managed_asset, move_asset, write_log

router = APIRouter(prefix="/inbox", tags=["inbox"])
State = Literal[
    "RECEIVING",
    "RECEIVED",
    "PROCESSING",
    "PENDING_REVIEW",
    "ARCHIVING",
    "ARCHIVED",
    "FAILED",
    "CANCELLED",
    "UNDONE",
]
Channel = Literal["feishu_file", "feishu_image", "feishu_note", "web_upload", "local_watch"]
REVIEW_STATES = {"PENDING_REVIEW", "UNDONE"}
FIELDS = (
    select(
        inbox_items,
        assets.c.index_status,
        assets.c.suggested_folder,
        assets.c.suggested_tags_json,
        assets.c.suggested_summary,
        assets.c.organize_confidence,
        assets.c.organize_status,
        asset_contents.c.ocr_status,
    )
    .outerjoin(assets, assets.c.id == inbox_items.c.asset_id)
    .outerjoin(
        asset_contents,
        asset_contents.c.asset_id == assets.c.id,
    )
)


class Confirm(Input):
    target_folder: Annotated[str, Field(min_length=1, max_length=240)] | None = None


class Batch(Input):
    item_ids: list[Identifier] = Field(min_length=1, max_length=50)
    action: Literal["confirm", "reject"]


def serialize(row):
    return {
        **{
            key: row[key]
            for key in (
                "channel",
                "relative_path",
                "sha256",
                "status",
                "asset_id",
                "duplicate_of_asset_id",
                "ocr_status",
                "index_status",
                "organize_status",
                "suggested_folder",
                "suggested_summary",
            )
        },
        "item_id": row["id"],
        "filename": row["filename"] or "",
        "size_bytes": row["size_bytes"] or 0,
        "suggested_tags": json.loads(row["suggested_tags_json"] or "[]"),
        "confidence": row["organize_confidence"],
        "failure_reason": row["error_message"],
        "created_at": timestamp(row["created_at"]),
        "updated_at": timestamp(row["updated_at"]),
    }


def receipt(conn, item_id):
    row = conn.execute(FIELDS.where(inbox_items.c.id == item_id)).mappings().first()
    if row is None:
        raise ApiError(404, "INBOX_ITEM_NOT_FOUND", "Inbox item not found.")
    return row


@router.get("/items")
def listing(
    request: Request,
    status: State | None = None,
    channel: Channel | None = None,
    since: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
):
    scope = select(inbox_items.c.id, inbox_items.c.status)
    if channel:
        scope = scope.where(inbox_items.c.channel == channel)
    if since is not None:
        since = since.astimezone(UTC).replace(tzinfo=None) if since.tzinfo else since
        scope = scope.where(inbox_items.c.created_at >= since)
    grouped = scope.subquery()
    with runtime(request).db.read() as conn:
        counts = dict(
            conn.execute(select(grouped.c.status, func.count()).group_by(grouped.c.status)).all()
        )
        filters = scope.where(inbox_items.c.status == status) if status else scope
        records = (
            conn.execute(
                FIELDS.where(
                    inbox_items.c.id.in_(filters.with_only_columns(inbox_items.c.id)),
                )
                .order_by(inbox_items.c.created_at.desc(), inbox_items.c.id)
                .limit(limit)
                .offset(offset)
            )
            .mappings()
            .all()
        )
    return {
        "items": [serialize(item) for item in records],
        "total": counts.get(status, 0) if status else sum(counts.values()),
        "counts": counts,
    }


@router.get("/items/{item_id}")
def detail(item_id: Identifier, request: Request):
    with runtime(request).db.read() as conn:
        row = receipt(conn, item_id)
        moves = (
            conn.execute(
                select(organize_logs)
                .where(
                    organize_logs.c.asset_id == row["asset_id"],
                )
                .order_by(organize_logs.c.created_at.desc())
                .limit(30)
            ).mappings()
            if row["asset_id"]
            else ()
        )
        operations = (
            conn.execute(
                select(asset_operations)
                .where(
                    asset_operations.c.asset_id == row["asset_id"],
                )
                .order_by(asset_operations.c.created_at.desc())
                .limit(30)
            ).mappings()
            if row["asset_id"]
            else ()
        )
        return {
            **serialize(row),
            "operations": [
                {
                    "operation_id": op["id"],
                    "action": op["action"],
                    "status": "COMMITTED",
                    "from_path": op["from_path"],
                    "to_path": op["to_path"],
                    "created_at": timestamp(op["created_at"]),
                }
                for op in moves
            ]
            + [
                {
                    "operation_id": op["id"],
                    "action": op["operation_type"],
                    "status": op["status"],
                    "from_path": op["from_path"],
                    "to_path": op["to_path"],
                    "created_at": timestamp(op["created_at"]),
                }
                for op in operations
            ],
        }


def prepare(conn, state, item_id, action, folder=None):
    row = receipt(conn, item_id)
    if not row["asset_id"]:
        raise ApiError(409, "INBOX_ASSET_REQUIRED", "Process the inbox file before reviewing it.")
    if row["status"] not in REVIEW_STATES:
        raise ApiError(409, "INBOX_STATE_CONFLICT", "This inbox item is not ready for review.")
    asset = managed_asset(conn, state.guard, row["asset_id"])
    with open_original(conn, state.guard, asset):
        pass
    if action == "reject":
        return row, asset, None
    folder = folder or asset["suggested_folder"]
    if not folder:
        raise ApiError(409, "INBOX_TARGET_REQUIRED", "Choose an archive destination.")
    settings = preferences(conn, state.config)
    try:
        parts = path_parts(folder, settings["ai_max_folder_depth"])
        if parts[0] not in settings["managed_top_folders"] or INBOX in parts:
            raise ValueError
        name = path_parts(asset["filename"], 1)[0]
    except ValueError:
        raise ApiError(
            422, "INBOX_TARGET_INVALID", "The archive destination is not allowlisted."
        ) from None
    relative = Path(*parts, name)
    destination = state.guard.upload_root / relative
    try:
        projected = destination.resolve(strict=False)
    except (OSError, RuntimeError):
        raise ApiError(409, "INBOX_TARGET_CONFLICT", "The archive destination is unsafe.") from None
    if projected != destination or destination.exists() or destination.is_symlink():
        raise ApiError(
            409, "INBOX_TARGET_CONFLICT", "The archive destination is occupied or unsafe."
        )
    state.guard.check(destination)
    return row, asset, relative


def apply_item(state, item_id, action, *, folder=None, snapshot=None, actor="user_web"):
    with state.db.read() as conn:
        row, asset, target = prepare(conn, state, item_id, action, folder)
        if snapshot is not None and versions(row, asset, target) != snapshot:
            raise ApiError(409, "INBOX_PREVIEW_STALE", "The inbox item changed after preview.")
    if action == "confirm":
        move_asset(
            state.db,
            state.guard,
            asset["id"],
            action="accept_review",
            options={"target_folder": target.parent.as_posix()},
            expected=(asset["updated_at"], asset["relative_path"]),
            strict_target=True,
            actor=actor,
        )
        state.runner.notify()
    else:
        with state.db.write() as conn:
            current, live, _ = prepare(conn, state, item_id, action)
            if versions(current, live, None) != versions(row, asset, None):
                raise ApiError(409, "INBOX_PREVIEW_STALE", "The inbox item changed during review.")
            conn.execute(
                update(assets)
                .where(assets.c.id == asset["id"])
                .values(
                    organize_status="ignored",
                    organize_error=None,
                    updated_at=utcnow(),
                )
            )
            transition(conn, asset["id"], "CANCELLED")
            write_log(
                conn,
                live,
                "ignore",
                live["relative_path"],
                "user",
                "Keep the file in its current location.",
            )
    with state.db.read() as conn:
        return serialize(receipt(conn, item_id))


@router.post("/items/{item_id}/confirm")
def confirm(item_id: Identifier, request: Request, body: Confirm | None = None):
    return apply_item(
        runtime(request), item_id, "confirm", folder=body.target_folder if body else None
    )


@router.post("/items/{item_id}/reject")
def reject(item_id: Identifier, request: Request):
    return apply_item(runtime(request), item_id, "reject")


@router.post("/items/{item_id}/retry")
def retry(item_id: Identifier, request: Request):
    state = runtime(request)
    with state.db.write() as conn:
        item = receipt(conn, item_id)
        if item["status"] != "FAILED":
            raise ApiError(409, "INBOX_STATE_CONFLICT", "Only failed inbox items can be retried.")
        if not item["asset_id"]:
            raise ApiError(
                409, "INBOX_REDELIVERY_REQUIRED", "Send the original file again to retry this item."
            )
        asset = managed_asset(conn, state.guard, item["asset_id"])
        with open_original(conn, state.guard, asset):
            pass
        sources.require_enabled(sources.row(conn, asset["source_id"]))
        if asset["index_status"] == "indexed":
            job = enqueue(conn, state.guard, [asset["id"]], requested_by_user=True)
        else:
            job = jobs.queue(conn, asset["source_id"], "full")
            transition(conn, asset["id"], "PROCESSING")
        result = serialize(receipt(conn, item_id))
    state.runner.notify()
    return {**result, "job_id": job["id"]}


def batch_key(request):
    return "inbox.preview:" + sha256(request.state.session["id"].encode()).hexdigest()


def versions(row, asset, target):
    return [
        timestamp(row["updated_at"]),
        timestamp(asset["updated_at"]),
        asset["relative_path"],
        target.as_posix() if target is not None else None,
    ]


@router.post("/batch/preview")
def batch_preview(body: Batch, request: Request):
    state = runtime(request)
    items, snapshots = [], {}
    ids = list(dict.fromkeys(body.item_ids))
    with state.db.write() as conn:
        for item_id in ids:
            try:
                row, asset, target = prepare(conn, state, item_id, body.action)
                snapshots[item_id] = versions(row, asset, target)
                items.append(
                    {
                        "item_id": item_id,
                        "filename": row["filename"],
                        "source_path": row["relative_path"],
                        "target_path": target.as_posix() if target is not None else None,
                        "conflict": None,
                        "can_apply": True,
                    }
                )
            except (ApiError, OSError) as exc:
                try:
                    row = receipt(conn, item_id)
                except ApiError:
                    row = {}
                items.append(
                    {
                        "item_id": item_id,
                        "filename": row.get("filename") or "",
                        "source_path": row.get("relative_path"),
                        "target_path": None,
                        "conflict": exc.code
                        if isinstance(exc, ApiError)
                        else "INBOX_SOURCE_UNAVAILABLE",
                        "can_apply": False,
                    }
                )
        now = utcnow()
        values = {
            "cursor": canonical({"action": body.action, "ids": sorted(ids), "items": snapshots}),
            "updated_at": now,
            "next_run_at": now + timedelta(minutes=10),
        }
        conn.execute(
            insert(scheduler_state)
            .values(key=batch_key(request), **values)
            .on_conflict_do_update(index_elements=["key"], set_=values)
        )
    return {"items": items}


@router.post("/batch/apply")
def batch_apply(body: Batch, request: Request):
    state = runtime(request)
    with state.db.write() as conn:
        key = batch_key(request)
        values = (
            conn.execute(
                select(scheduler_state).where(
                    scheduler_state.c.key == key,
                    scheduler_state.c.next_run_at > utcnow(),
                )
            )
            .mappings()
            .first()
        )
        if values is None:
            raise ApiError(
                409, "INBOX_PREVIEW_REQUIRED", "Preview these items before applying changes."
            )
        saved = json.loads(values["cursor"])
        if saved["action"] != body.action or saved["ids"] != sorted(set(body.item_ids)):
            raise ApiError(409, "INBOX_PREVIEW_REQUIRED", "Preview the same items and action.")
        conn.execute(scheduler_state.delete().where(scheduler_state.c.key == key))
    results = []
    for item_id in dict.fromkeys(body.item_ids):
        try:
            snapshot = saved["items"].get(item_id)
            if not snapshot:
                raise ApiError(409, "INBOX_PREVIEW_CONFLICT", "The preview reported a conflict.")
            apply_item(state, item_id, body.action, snapshot=snapshot)
            results.append({"item_id": item_id, "ok": True})
        except (ApiError, OSError) as exc:
            results.append(
                {
                    "item_id": item_id,
                    "ok": False,
                    "error": exc.code if isinstance(exc, ApiError) else "INBOX_SOURCE_UNAVAILABLE",
                }
            )
    applied = sum(row["ok"] for row in results)
    return {"applied": applied, "failed": len(results) - applied, "items": results}
