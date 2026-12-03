"""Persistent planner and local, transactional action processor."""

import json
import logging
from datetime import timedelta
from hashlib import sha256

from sqlalchemy import and_, exists, func, insert, select, update
from sqlalchemy.exc import OperationalError

from app.automation import repository
from app.automation.actions import Actions, audit
from app.automation.events import ancestors, asset_facts, event_row, facts_for, publish
from app.automation.rules import MAX_ACTIONS, canonical, explain, matches
from app.core.errors import ApiError
from app.database.engine import new_id, utcnow
from app.models.tables import automation_action_runs as action_runs
from app.models.tables import automation_events, automation_rules, automation_runs

logger = logging.getLogger(__name__)
PENDING = ("pending", "retrying")
MAX_ATTEMPTS = 3


def preview(conn, rule, event):
    definition = repository.rule_view(rule)
    conditions = explain(definition["conditions"], facts_for(conn, event))
    matched = conditions is None or conditions["matched"]
    return {
        "rule_id": rule["id"],
        "rule_version": rule["version"],
        "event_id": event["id"],
        "matched": matched,
        "matched_conditions": conditions,
        "dry_run": True,
        "actions": definition["actions"] if matched else [],
        "planned_actions": [
            {
                "ordinal": ordinal,
                "action_type": action["type"],
                "params": action["params"],
                "would_execute": matched,
                "reason": None if matched else "conditions_not_met",
            }
            for ordinal, action in enumerate(definition["actions"])
        ],
    }


def action_key(event_id, rule_id, version, ordinal):
    digest = sha256(canonical([event_id, rule_id, version, ordinal]).encode()).hexdigest()
    return f"automation:{digest}"


def unavailable(rule, now):
    if not rule["enabled"]:
        return "rule_disabled"
    if rule["max_executions"] is not None and rule["execution_count"] >= rule["max_executions"]:
        return "max_executions"
    if rule["last_executed_at"] and now < rule["last_executed_at"] + timedelta(
        seconds=rule["cooldown_seconds"]
    ):
        return "cooldown"
    return None


def add_run(conn, event, rule, now, planned, reason, *, matched):
    run_id = new_id()
    conn.execute(
        insert(automation_runs).values(
            id=run_id,
            event_id=event["id"],
            rule_id=rule["id"],
            rule_version=rule["version"],
            rule_snapshot_json=canonical(repository.rule_view(rule)),
            dry_run=rule["dry_run"],
            matched=matched,
            status="skipped" if reason else ("dry_run" if rule["dry_run"] else "queued"),
            error_message=reason,
            created_at=now,
            finished_at=now if reason or rule["dry_run"] else None,
        )
    )
    if reason:
        return run_id
    conn.execute(
        insert(action_runs),
        [
            {
                "id": new_id(),
                "run_id": run_id,
                "ordinal": ordinal,
                "idempotency_key": action_key(event["id"], rule["id"], rule["version"], ordinal),
                "action_type": action["type"],
                "params_json": canonical(action["params"]),
                "status": "dry_run" if rule["dry_run"] else "pending",
                "available_at": now,
                "created_at": now,
                "finished_at": now if rule["dry_run"] else None,
            }
            for ordinal, action in enumerate(planned)
        ],
    )
    if not rule["dry_run"]:
        conn.execute(
            update(automation_rules)
            .where(
                automation_rules.c.id == rule["id"],
                automation_rules.c.version == rule["version"],
            )
            .values(execution_count=automation_rules.c.execution_count + 1, last_executed_at=now)
        )
    return run_id


def plan_event(conn, event, now):
    if event["status"] != "pending":
        return None
    facts = facts_for(conn, event)
    chain = {entry["origin_rule_id"] for entry in ancestors(conn, event)}
    target = event["target_rule_id"]
    rules = (
        [repository.current(conn, target)]
        if target
        else repository.rows(conn, trigger=event["event_type"])
    )
    capacity = MAX_ACTIONS
    run_id = None
    for rule in rules:
        definition = repository.rule_view(rule)
        matched = matches(definition["conditions"], facts)
        reason = unavailable(rule, now)
        if rule["id"] in chain:
            reason = "cycle"
        elif not matched:
            reason = reason or "conditions_not_met"
        if len(definition["actions"]) > capacity:
            reason = reason or "event_action_limit"
        if reason in {"conditions_not_met", "cooldown", "max_executions"} and not target:
            continue
        run_id = add_run(conn, event, rule, now, definition["actions"], reason, matched=matched)
        if not reason:
            capacity -= len(definition["actions"])
    conn.execute(
        update(automation_events)
        .where(automation_events.c.id == event["id"])
        .values(status="planned", planned_at=now)
    )
    return run_id


def manual(conn, rule_id, asset_id=None, *, now=None, key=None):
    rule = repository.current(conn, rule_id)
    now = now or utcnow()
    payload = {}
    if asset_id:
        payload = asset_facts(conn, asset_id)
        if not payload:
            raise ApiError(404, "ASSET_NOT_FOUND", "Asset not found.")
    key = sha256(canonical([rule_id, key]).encode()).hexdigest() if key else new_id()
    event_id = publish(
        conn, "manual.trigger", f"manual:{key}", payload, target_rule_id=rule["id"], at=now
    )
    event = event_row(conn, event_id)
    if json.loads(event["payload_json"]).get("asset_id") != asset_id:
        raise ApiError(409, "AUTOMATION_IDEMPOTENCY_CONFLICT", "The key belongs to another asset.")
    if event["status"] != "pending":
        return conn.scalar(
            select(automation_runs.c.id).where(automation_runs.c.event_id == event_id)
        )
    return plan_event(conn, event, now)


def next_action(conn, now):
    earlier = action_runs.alias("earlier")
    return (
        conn.execute(
            select(action_runs, automation_runs.c.rule_id, automation_runs.c.event_id)
            .join(automation_runs, automation_runs.c.id == action_runs.c.run_id)
            .join(
                automation_rules,
                and_(
                    automation_rules.c.id == automation_runs.c.rule_id,
                    automation_rules.c.version == automation_runs.c.rule_version,
                ),
            )
            .join(automation_events, automation_events.c.id == automation_runs.c.event_id)
            .where(
                action_runs.c.status.in_(PENDING),
                action_runs.c.available_at <= now,
                ~exists(
                    select(earlier.c.id).where(
                        earlier.c.run_id == action_runs.c.run_id,
                        earlier.c.ordinal < action_runs.c.ordinal,
                        earlier.c.status.in_(PENDING),
                    )
                ),
            )
            .order_by(
                automation_events.c.created_at,
                automation_rules.c.priority,
                automation_runs.c.rule_id,
                action_runs.c.ordinal,
                action_runs.c.id,
            )
            .limit(1)
        )
        .mappings()
        .first()
    )


def finish_run(conn, action, now):
    rows = conn.execute(
        select(action_runs.c.status, action_runs.c.error_message)
        .where(action_runs.c.run_id == action["run_id"])
        .order_by(action_runs.c.ordinal)
    ).all()
    states = {row.status for row in rows}
    if states.intersection(PENDING):
        conn.execute(
            update(automation_runs)
            .where(automation_runs.c.id == action["run_id"])
            .values(status="running")
        )
        return
    failure = next((row.error_message for row in rows if row.status == "failed"), None)
    status = "completed"
    if failure:
        status = "partial_failed" if "succeeded" in states else "failed"
    conn.execute(
        update(automation_runs)
        .where(automation_runs.c.id == action["run_id"])
        .values(status=status, error_message=failure, finished_at=now)
    )
    if failure:
        conn.execute(
            update(automation_rules)
            .where(
                automation_rules.c.id == action["rule_id"],
                automation_rules.c.current.is_(True),
            )
            .values(last_failure_reason=failure)
        )


class Engine:
    def __init__(self, db, config, guard):
        self.db = db
        self.actions = Actions(config, guard)

    def step(self, now=None):
        now = now or utcnow()
        with self.db.read() as conn:
            ready = conn.scalar(
                select(automation_events.c.id)
                .where(automation_events.c.status == "pending")
                .limit(1)
            ) or conn.scalar(
                select(action_runs.c.id)
                .where(
                    action_runs.c.status.in_(PENDING),
                    action_runs.c.available_at <= now,
                )
                .limit(1)
            )
        if ready is None:
            return False
        with self.db.write() as conn:
            action = next_action(conn, now)
            if action is not None:
                self.run_action(conn, action, now)
                return True
            event = (
                conn.execute(
                    select(automation_events)
                    .where(automation_events.c.status == "pending")
                    .order_by(automation_events.c.created_at, automation_events.c.id)
                    .limit(1)
                )
                .mappings()
                .first()
            )
            if event is None:
                return False
            plan_event(conn, event, now)
            return True

    def run_action(self, conn, action, now):
        event = event_row(conn, action["event_id"])
        facts = facts_for(conn, event)
        attempt = action["attempt_count"] + 1
        conn.execute(
            update(automation_runs)
            .where(automation_runs.c.id == action["run_id"])
            .values(started_at=func.coalesce(automation_runs.c.started_at, now))
        )
        try:
            # Each handler writes only local SQL. Its effects and the action's terminal state
            # share this outer transaction, so a crash cannot replay a committed effect.
            with conn.begin_nested():
                result = self.actions.execute(
                    conn,
                    {**action, "params": json.loads(action["params_json"])},
                    event["event_type"],
                    facts,
                    now,
                )
        except ApiError as exc:
            values = {"status": "failed", "error_message": exc.code, "finished_at": now}
        except (OperationalError, OSError):
            if attempt < MAX_ATTEMPTS:
                values = {
                    "status": "retrying",
                    "available_at": now + timedelta(seconds=2**attempt),
                    "error_message": "AUTOMATION_TEMPORARY_FAILURE",
                }
            else:
                values = {
                    "status": "failed",
                    "error_message": "AUTOMATION_RETRY_EXHAUSTED",
                    "finished_at": now,
                }
        except Exception:
            logger.error("An automation action failed.")
            values = {
                "status": "failed",
                "error_message": "AUTOMATION_ACTION_FAILED",
                "finished_at": now,
            }
        else:
            values = {
                "status": "succeeded",
                "result_json": canonical(result),
                "job_id": result.get("job_id"),
                "error_message": None,
                "finished_at": now,
            }

        conn.execute(
            update(action_runs)
            .where(action_runs.c.id == action["id"])
            .values(attempt_count=attempt, **values)
        )
        if values["status"] not in PENDING:
            audit(
                conn,
                "automation.action",
                facts,
                now,
                rule_id=action["rule_id"],
                detail={
                    "action": action["action_type"],
                    "status": values["status"],
                    "error_code": values["error_message"],
                    "run_id": action["run_id"],
                },
            )
        finish_run(conn, action, now)
