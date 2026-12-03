"""Allowlisted effects. Clients and the filesystem are handled by downstream workers."""

from datetime import timedelta
from pathlib import PurePosixPath
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.ai.embedding_jobs import refresh_photo_embeddings
from app.ai.ocr_jobs import enqueue as enqueue_ocr
from app.ai.organize_jobs import enqueue as enqueue_organize
from app.automation.events import asset_facts, publish
from app.automation.rules import canonical
from app.core.errors import ApiError
from app.core.organize_paths import INBOX, path_parts
from app.database.engine import new_id
from app.models.tables import (
    asset_operations,
    asset_tags,
    assets,
    audit_events,
    inbox_items,
    index_jobs,
    notification_outbox,
    tags,
)
from app.repositories import jobs, sources
from app.repositories.settings import preferences
from app.services.organize import managed_asset


def require_asset(conn, facts):
    row = (
        conn.execute(select(assets).where(assets.c.id == facts.get("asset_id"))).mappings().first()
    )
    if row is None:
        raise ApiError(409, "AUTOMATION_ASSET_REQUIRED", "The action requires an existing asset.")
    return row


def require_source(conn, facts):
    if not facts.get("source_id"):
        raise ApiError(409, "AUTOMATION_SOURCE_REQUIRED", "The action requires a data source.")
    source = sources.row(conn, facts["source_id"])
    sources.require_enabled(source)
    return source


def audit(conn, event_type, facts, now, *, rule_id, detail):
    audit_id = new_id()
    conn.execute(
        insert(audit_events).values(
            id=audit_id,
            event_type=event_type,
            actor_type="automation",
            asset_id=facts.get("asset_id"),
            rule_id=rule_id,
            detail_json=canonical(detail),
            created_at=now,
        )
    )
    return audit_id


class Actions:
    def __init__(self, config, guard):
        self.config = config
        self.guard = guard

    def execute(self, conn, action, event, facts, now):
        kind = action["action_type"]
        params = action["params"]
        if kind in {"index", "embed_text", "duplicate_report"}:
            source = require_source(conn, facts)
            job_type = {"index": "scan", "duplicate_report": "dedup"}.get(kind, kind)
            # Legacy uploads already schedule a scan in the receive transaction.
            job_id = facts.get("job_id") if kind == "index" and event == "asset.received" else None
            existing = (
                conn.scalar(
                    select(index_jobs.c.id).where(
                        index_jobs.c.id == job_id,
                        index_jobs.c.source_id == source["id"],
                        index_jobs.c.job_type == "scan",
                        index_jobs.c.status.not_in(("failed", "cancelled")),
                    )
                )
                if job_id
                else None
            )
            if existing:
                return {"job_id": existing}
            return {
                "job_id": jobs.queue(conn, source["id"], "incremental", job_type=job_type)["id"]
            }
        if kind == "ocr":
            asset = require_asset(conn, facts)
            source = require_source(conn, asset)
            if facts.get("ocr_completed") or facts.get("has_text"):
                return {"skipped": "ocr_not_needed"}
            return {"job_id": enqueue_ocr(conn, source["id"], [asset["id"]])["id"]}
        if kind in {"organize", "suggest_archive"}:
            if not self.config.agy_bridge_url or not self.config.agy_bridge_token:
                raise ApiError(
                    409, "AGY_UNAVAILABLE", "The configured AI organizer is unavailable."
                )
            asset = require_asset(conn, facts)
            job = enqueue_organize(conn, self.guard, [asset["id"]])
            return {"job_id": job["id"], "asset_id": asset["id"]}
        if kind == "add_tags":
            asset = require_asset(conn, facts)
            for name in params["tags"]:
                conn.execute(
                    sqlite_insert(tags)
                    .values(
                        id=new_id(),
                        name=name,
                        created_at=now,
                    )
                    .on_conflict_do_nothing(index_elements=["name"])
                )
                tag_id = conn.scalar(select(tags.c.id).where(tags.c.name == name))
                conn.execute(
                    sqlite_insert(asset_tags)
                    .values(
                        asset_id=asset["id"],
                        tag_id=tag_id,
                        source="ai",
                    )
                    .on_conflict_do_nothing()
                )
            refresh_photo_embeddings(conn, [asset["id"]])
            return {"asset_id": asset["id"], "tags": params["tags"]}
        if kind == "request_review":
            asset = managed_asset(conn, self.guard, facts.get("asset_id"))
            if asset["organize_status"] not in {
                "auto_organized",
                "manual_organized",
                "pending_review",
            }:
                conn.execute(
                    update(assets)
                    .where(assets.c.id == asset["id"])
                    .values(
                        organize_status="pending_review",
                        updated_at=now,
                    )
                )
                conn.execute(
                    update(inbox_items)
                    .where(
                        inbox_items.c.asset_id == asset["id"],
                        inbox_items.c.status.in_(("RECEIVED", "PROCESSING")),
                    )
                    .values(status="PENDING_REVIEW", updated_at=now)
                )
                publish(
                    conn,
                    "asset.pending_review",
                    f"review:{action['idempotency_key']}",
                    asset_facts(conn, asset["id"]),
                    parent_id=action["event_id"],
                    origin_rule_id=action["rule_id"],
                    at=now,
                )
            return {"asset_id": asset["id"]}
        if kind == "archive":
            return self.plan_archive(conn, action, facts, params, now)
        if kind == "notify_feishu":
            return self.queue_notification(conn, action, event, params, now)
        if kind == "generate_brief":
            return self.brief(conn, now)
        if kind == "audit":
            return {
                "audit_id": audit(
                    conn,
                    "automation.audit",
                    facts,
                    now,
                    rule_id=action["rule_id"],
                    detail={"trigger": event},
                )
            }
        raise ApiError(422, "AUTOMATION_RULE_INVALID", "The action is unavailable.")

    def plan_archive(self, conn, action, facts, params, now):
        asset = managed_asset(conn, self.guard, facts.get("asset_id"))
        source = require_source(conn, asset)
        if any(facts.get(key) and facts[key] != asset[key] for key in ("sha256", "relative_path")):
            raise ApiError(409, "AUTOMATION_ASSET_CHANGED", "The asset changed since the event.")
        if source["status"] != "healthy" or not asset["sha256"]:
            raise ApiError(
                409, "STORAGE_UNAVAILABLE", "The managed asset is not ready for archive."
            )
        settings = preferences(conn, self.config)
        target = params.get("target_folder") or asset["suggested_folder"]
        try:
            parts = path_parts(target, settings["ai_max_folder_depth"]) if target else ()
        except (ValueError, UnicodeError):
            parts = ()
        if not parts or INBOX in parts or parts[0] not in settings["managed_top_folders"]:
            raise ApiError(422, "AUTOMATION_RULE_INVALID", "The archive target is not allowlisted.")
        operation_id = new_id()
        conn.execute(
            insert(asset_operations).values(
                id=operation_id,
                idempotency_key=action["idempotency_key"],
                asset_id=asset["id"],
                source_id=source["id"],
                operation_type="archive",
                status="PLANNED",
                from_path=asset["relative_path"],
                to_path=str(PurePosixPath(*parts, asset["filename"])),
                from_device_id=source["expected_device_id"],
                to_device_id=source["expected_device_id"],
                sha256=asset["sha256"],
                size_bytes=asset["size_bytes"],
                action_run_id=action["id"],
                created_at=now,
                updated_at=now,
            )
        )
        return {"operation_id": operation_id, "status": "PLANNED"}

    def queue_notification(self, conn, action, event, params, now):
        allowed = self.config.feishu_allowed_chat_ids
        recipient = params.get("recipient") or (next(iter(allowed)) if len(allowed) == 1 else None)
        if recipient not in allowed:
            raise ApiError(
                403, "AUTOMATION_RECIPIENT_NOT_ALLOWED", "Choose an allowlisted Feishu chat."
            )
        key = action["idempotency_key"]
        outbox_id = new_id()
        conn.execute(
            insert(notification_outbox).values(
                id=outbox_id,
                dedup_key=key,
                provider_uuid=str(uuid5(NAMESPACE_URL, key)),
                recipient=recipient,
                kind="automation",
                payload_json=canonical({"event_type": event}),
                available_at=now,
                created_at=now,
                updated_at=now,
            )
        )
        return {"outbox_id": outbox_id, "status": "PENDING"}

    def brief(self, conn, now):
        recently_indexed = conn.scalar(
            select(func.count())
            .select_from(assets)
            .where(assets.c.created_at >= now - timedelta(days=1))
        )
        pending_review = conn.scalar(
            select(func.count())
            .select_from(assets)
            .where(assets.c.organize_status == "pending_review")
        )
        return {"recently_indexed": recently_indexed, "pending_review": pending_review}
