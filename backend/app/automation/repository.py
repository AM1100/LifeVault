"""Immutable rule versions and automation API representations."""

import json

from sqlalchemy import func, insert, select, update

from app.automation.rules import TRIGGERS, canonical, invalid, validate_actions, validate_conditions
from app.core.errors import ApiError
from app.core.organize_paths import path_parts
from app.database.engine import timestamp, utcnow
from app.models.tables import automation_action_runs, automation_rules, automation_runs
from app.repositories.settings import preferences

RULE_FIELDS = (
    "name",
    "description",
    "enabled",
    "priority",
    "trigger",
    "version",
    "cooldown_seconds",
    "max_executions",
    "dry_run",
)
PATCH_FIELDS = frozenset(RULE_FIELDS) - {"version"}


def rule_view(row):
    return {
        **{key: row[key] for key in RULE_FIELDS},
        "id": row["id"],
        "rule_id": row["id"],
        "conditions": json.loads(row["conditions_json"]) if row["conditions_json"] else None,
        "actions": json.loads(row["actions_json"]),
        "execution_count": row["execution_count"],
        "last_executed_at": timestamp(row["last_executed_at"]),
        "last_failure_reason": row["last_failure_reason"],
        "last_error": row["last_failure_reason"],
        "created_at": timestamp(row["created_at"]),
        "updated_at": timestamp(row["updated_at"]),
    }


def rows(conn, *, trigger=None):
    query = select(automation_rules).where(automation_rules.c.current.is_(True))
    if trigger is not None:
        query = query.where(
            automation_rules.c.trigger == trigger, automation_rules.c.enabled.is_(True)
        )
    return (
        conn.execute(query.order_by(automation_rules.c.priority, automation_rules.c.id))
        .mappings()
        .all()
    )


def current(conn, rule_id):
    row = (
        conn.execute(
            select(automation_rules).where(
                automation_rules.c.id == rule_id, automation_rules.c.current.is_(True)
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        raise ApiError(404, "AUTOMATION_RULE_NOT_FOUND", "Automation rule not found.")
    return row


def versions(conn, rule_id):
    query = select(automation_rules).where(automation_rules.c.id == rule_id)
    return [
        rule_view(row)
        for row in conn.execute(query.order_by(automation_rules.c.version.desc())).mappings()
    ]


def revise(conn, rule_id, patch, guard, config):
    previous = current(conn, rule_id)
    if not patch:
        raise invalid("Provide one or more rule settings.")
    values = dict(previous)
    for key in PATCH_FIELDS & patch.keys():
        if patch[key] is None and key != "max_executions":
            raise invalid("A rule setting cannot be null.")
        values[key] = patch[key]
    if values["trigger"] not in TRIGGERS:
        raise invalid("The automation trigger is unavailable.")
    if "conditions" in patch:
        validate_conditions(patch["conditions"])
        values["conditions_json"] = (
            canonical(patch["conditions"]) if patch["conditions"] is not None else None
        )
    if "actions" in patch:
        checked = validate_actions(patch["actions"])
        for action in checked:
            if action["type"] == "archive" and guard.upload_root is None:
                raise invalid("Archive actions require configured managed storage.")
            target = action["params"].get("target_folder")
            if target is not None:
                settings = preferences(conn, config)
                try:
                    parts = path_parts(target, settings["ai_max_folder_depth"])
                except ValueError:
                    raise invalid("The archive folder exceeds the managed folder depth.") from None
                if parts[0] not in settings["managed_top_folders"]:
                    raise invalid("The archive folder is outside the managed folder allowlist.")
            recipient = action["params"].get("recipient")
            if recipient is not None and recipient not in config.feishu_allowed_chat_ids:
                raise invalid("Notifications require an allowlisted Feishu recipient.")
        values["actions_json"] = canonical(checked)

    if all(values[key] == previous[key] for key in values):
        return rule_view(previous)
    conn.execute(
        update(automation_rules)
        .where(automation_rules.c.id == rule_id, automation_rules.c.current.is_(True))
        .values(current=False)
    )
    conn.execute(
        insert(automation_rules).values(
            **{**values, "version": previous["version"] + 1, "updated_at": utcnow()},
        )
    )
    return rule_view(current(conn, rule_id))


def list_runs(conn, *, limit, offset, rule_id=None, status=None, dry_run=None):
    query = select(automation_runs)
    if rule_id is not None:
        query = query.where(automation_runs.c.rule_id == rule_id)
    if status is not None:
        query = query.where(automation_runs.c.status == status)
    if dry_run is not None:
        query = query.where(automation_runs.c.dry_run == dry_run)
    total = conn.scalar(select(func.count()).select_from(query.subquery()))
    page = (
        conn.execute(
            query.order_by(automation_runs.c.created_at.desc(), automation_runs.c.id)
            .limit(limit)
            .offset(offset)
        )
        .mappings()
        .all()
    )
    actions = (
        conn.execute(
            select(automation_action_runs)
            .where(automation_action_runs.c.run_id.in_([r["id"] for r in page]))
            .order_by(automation_action_runs.c.ordinal)
        )
        .mappings()
        .all()
    )
    grouped = {}
    for action in actions:
        grouped.setdefault(action["run_id"], []).append(
            {
                "id": action["id"],
                "ordinal": action["ordinal"],
                "type": action["action_type"],
                "idempotency_key": action["idempotency_key"],
                "status": action["status"],
                "attempt_count": action["attempt_count"],
                "job_id": action["job_id"],
                "result": json.loads(action["result_json"]) if action["result_json"] else None,
                "error_message": action["error_message"],
                "finished_at": timestamp(action["finished_at"]),
            }
        )
    return {
        "items": [run_view(row, grouped.get(row["id"], [])) for row in page],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def run_view(row, actions):
    snapshot = json.loads(row["rule_snapshot_json"])
    return {
        **{
            key: row[key]
            for key in (
                "id",
                "event_id",
                "rule_id",
                "rule_version",
                "dry_run",
                "status",
                "error_message",
            )
        },
        "run_id": row["id"],
        "rule_name": snapshot["name"],
        "rule_snapshot": snapshot,
        "matched": row["matched"],
        "actions_planned": len(actions),
        "actions_succeeded": sum(action["status"] == "succeeded" for action in actions),
        "actions_failed": sum(action["status"] == "failed" for action in actions),
        "created_at": timestamp(row["created_at"]),
        "finished_at": timestamp(row["finished_at"]),
        "started_at": timestamp(row["started_at"]),
        "actions": actions,
    }
