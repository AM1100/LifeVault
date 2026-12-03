"""Transactional domain event publishing and bounded facts for matching."""

import json
from collections.abc import Mapping

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert

from app.automation.rules import (
    BOOLEAN_FIELDS,
    MAX_DEPTH,
    MAX_INPUT_LENGTH,
    NUMBER_FIELDS,
    TEXT_FIELDS,
    TRIGGERS,
    canonical,
)
from app.database.engine import new_id, timestamp, utcnow
from app.models.tables import asset_contents, asset_tags, assets, automation_events, tags

EXTRA_TEXT = frozenset({"asset_id", "job_id", "relative_path", "day", "sha256", "inbox_item_id"})
FACT_FIELDS = TEXT_FIELDS | NUMBER_FIELDS | BOOLEAN_FIELDS | EXTRA_TEXT | {"tags"}


def bounded_facts(payload, keys=FACT_FIELDS):
    cleaned = {}
    for key in keys & payload.keys():
        value = payload[key]
        if key in BOOLEAN_FIELDS and type(value) is bool:
            cleaned[key] = value
        if key in NUMBER_FIELDS and type(value) in {int, float} and abs(value) <= 10**16:
            cleaned[key] = value
        if key in (TEXT_FIELDS | EXTRA_TEXT) and isinstance(value, str):
            cleaned[key] = value[:MAX_INPUT_LENGTH]
        if key == "tags" and isinstance(value, list):
            cleaned[key] = [item[:100] for item in value[:50] if isinstance(item, str)]
    return cleaned


def event_row(conn, event_id):
    return (
        conn.execute(select(automation_events).where(automation_events.c.id == event_id))
        .mappings()
        .first()
    )


def ancestors(conn, event):
    seen = set()
    while event is not None and event["id"] not in seen and len(seen) <= MAX_DEPTH + 1:
        seen.add(event["id"])
        yield event
        event = event_row(conn, event["parent_id"]) if event["parent_id"] else None


def publish(
    conn,
    event_type,
    event_key,
    payload,
    *,
    parent_id=None,
    origin_rule_id=None,
    target_rule_id=None,
    at=None,
):
    if (
        event_type not in TRIGGERS
        or not isinstance(event_key, str)
        or not 1 <= len(event_key) <= 380
    ):
        raise ValueError("Unknown automation event or invalid event key.")
    payload = bounded_facts(payload)
    depth = 0
    if parent_id:
        parent = event_row(conn, parent_id)
        if parent is None:
            raise ValueError("Unknown parent automation event.")
        depth = parent["depth"] + 1
        if depth > MAX_DEPTH:
            return None
        for ancestor in ancestors(conn, parent):
            if ancestor["event_type"] == event_type:
                return None

    result = conn.scalar(
        insert(automation_events)
        .values(
            id=new_id(),
            event_key=event_key,
            event_type=event_type,
            payload_json=canonical(payload),
            parent_id=parent_id,
            origin_rule_id=origin_rule_id,
            target_rule_id=target_rule_id,
            depth=depth,
            created_at=at or utcnow(),
        )
        .on_conflict_do_nothing(index_elements=["event_key"])
        .returning(automation_events.c.id)
    )
    if result is None:
        previous = conn.execute(
            select(automation_events.c.id, automation_events.c.event_type).where(
                automation_events.c.event_key == event_key
            )
        ).first()
        if previous.event_type != event_type:
            raise ValueError("An event key cannot identify multiple event types.")
        return previous.id
    return result


def asset_facts(conn, asset_id):
    asset = (
        conn.execute(
            select(
                assets,
                asset_contents.c.char_count,
                asset_contents.c.ocr_status,
            )
            .outerjoin(asset_contents)
            .where(assets.c.id == asset_id)
        )
        .mappings()
        .first()
    )
    if asset is None:
        return {}
    duplicate = (
        bool(asset["sha256"])
        and conn.scalar(
            select(assets.c.id)
            .where(assets.c.sha256 == asset["sha256"], assets.c.id != asset_id)
            .limit(1)
        )
        is not None
    )
    labels = conn.scalars(
        select(tags.c.name)
        .join(asset_tags)
        .where(asset_tags.c.asset_id == asset_id)
        .order_by(tags.c.name)
        .limit(50)
    ).all()
    return {
        "asset_id": asset_id,
        "source_id": asset["source_id"],
        "filename": asset["filename"],
        "file_type": asset["category"],
        "extension": asset["extension"],
        "size_bytes": asset["size_bytes"],
        "relative_path": asset["relative_path"],
        "sha256": asset["sha256"],
        "tags": list(labels),
        "has_text": (asset["char_count"] or 0) > 0,
        "ocr_completed": asset["ocr_status"] == "completed",
        "is_duplicate": duplicate,
        "ai_confidence": asset["organize_confidence"],
        "created_at": timestamp(asset["created_at"]),
        "pending_seconds": max(0, int((utcnow() - asset["updated_at"]).total_seconds())),
    }


def facts_for(conn, event: Mapping, asset_id=None):
    payload = json.loads(event["payload_json"])
    return bounded_facts({**asset_facts(conn, asset_id or payload.get("asset_id")), **payload})


def oldest_review_seconds(conn, at):
    oldest = conn.scalar(
        select(func.min(assets.c.updated_at)).where(assets.c.organize_status == "pending_review")
    )
    return max(0, int((at - oldest).total_seconds())) if oldest else 0


def publish_for_job(conn, job_id, event_type, event_key, payload):
    from app.models.tables import automation_action_runs, automation_runs

    origin = conn.execute(
        select(automation_runs.c.event_id, automation_runs.c.rule_id)
        .join(automation_action_runs, automation_action_runs.c.run_id == automation_runs.c.id)
        .join(automation_events, automation_events.c.id == automation_runs.c.event_id)
        .where(automation_action_runs.c.job_id == job_id)
        .order_by(automation_events.c.depth.desc(), automation_action_runs.c.created_at)
        .limit(1)
    ).first()
    return publish(
        conn,
        event_type,
        event_key,
        payload,
        parent_id=origin.event_id if origin else None,
        origin_rule_id=origin.rule_id if origin else None,
    )
