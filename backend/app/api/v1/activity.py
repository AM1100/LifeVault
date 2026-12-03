"""Append-only activity projections and managed operation APIs."""

import csv
import json
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import func, select

from app.api.v1.dependencies import runtime
from app.api.v1.duplicates import csv_cell
from app.core.path_guard import sensitive
from app.database.engine import timestamp
from app.models.tables import (
    asset_operations,
    audit_events,
    automation_action_runs,
    automation_runs,
)
from app.schemas.input import Identifier
from app.services.asset_operations import checkpoint, get

router = APIRouter(tags=["activity"])
ROWS = 2000
LIMIT = Annotated[int, Query(ge=1, le=100)]
OFFSET = Annotated[int, Query(ge=0, le=10_000)]
DETAIL_KEYS = {
    "status",
    "error_code",
    "operation_type",
    "action",
    "trigger",
    "channel",
    "item_id",
    "run_id",
    "incident_id",
    "notification_id",
}


def operation_info(conn, row):
    meta = checkpoint(conn, row["id"])
    rule = (
        conn.execute(
            select(automation_runs.c.rule_id, automation_runs.c.rule_version)
            .join(automation_action_runs, automation_action_runs.c.run_id == automation_runs.c.id)
            .where(automation_action_runs.c.id == row["action_run_id"])
        ).first()
        if row["action_run_id"]
        else None
    )
    final = row["status"] in {"COMMITTED", "UNDONE", "UNDO_FAILED"}
    return {
        "operation_id": row["id"],
        "asset_id": row["asset_id"],
        "operation_type": row["operation_type"],
        "source_path": safe_path(row["from_path"]),
        "destination_path": safe_path(row["to_path"]),
        "sha256_before": row["sha256"],
        "sha256_after": row["sha256"] if final else None,
        "actor_type": meta.get("actor", "automation_rule" if rule else "background_task"),
        "rule_id": rule.rule_id if rule else None,
        "rule_version": rule.rule_version if rule else None,
        "status": row["status"],
        "undo_deadline": None,
        "undo_supported": row["status"] == "COMMITTED"
        and row["operation_type"] != "undo"
        and row["from_path"] != row["to_path"],
        "failure_reason": row["error_message"],
        "created_at": timestamp(row["created_at"]),
        "completed_at": timestamp(row["updated_at"]) if final else None,
    }


def safe_path(value):
    path = Path(value)
    return value if not (path.is_absolute() or ".." in path.parts or sensitive(path)) else None


def event_info(conn, row):
    details = {
        key: value
        for key, value in json.loads(row["detail_json"]).items()
        if key in DETAIL_KEYS
        and (
            value is None
            or isinstance(value, str)
            and len(value) <= 128
            and value.replace("_", "").replace("-", "").replace(".", "").isalnum()
        )
    }
    operation = (
        operation_info(conn, get(conn, row["operation_id"])) if row["operation_id"] else None
    )
    return {
        "id": row["id"],
        "event_type": row["event_type"],
        "actor_type": row["actor_type"],
        "actor_id": None,
        "asset_id": row["asset_id"],
        "operation_id": row["operation_id"],
        "rule_id": row["rule_id"] or (operation["rule_id"] if operation else None),
        "rule_version": operation["rule_version"] if operation else None,
        "summary": row["event_type"],
        "details": details,
        "undo_supported": bool(
            row["event_type"] == "operation.committed" and operation and operation["undo_supported"]
        ),
        "undone": bool(operation and operation["status"] == "UNDONE"),
        "created_at": timestamp(row["created_at"]),
    }


def naive(value):
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value


def query_events(asset_id, event_type, actor_type, rule_id, since, until):
    query = select(audit_events)
    for name, value in (
        ("asset_id", asset_id),
        ("event_type", event_type),
        ("actor_type", actor_type),
        ("rule_id", rule_id),
    ):
        if value:
            query = query.where(audit_events.c[name] == value)
    if since:
        query = query.where(audit_events.c.created_at >= naive(since))
    if until:
        query = query.where(audit_events.c.created_at <= naive(until))
    return query


@router.get("/activity")
def activity(
    request: Request,
    asset_id: Identifier | None = None,
    event_type: Identifier | None = None,
    actor_type: Identifier | None = None,
    rule_id: Identifier | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: LIMIT = 25,
    offset: OFFSET = 0,
):
    query = query_events(asset_id, event_type, actor_type, rule_id, since, until)
    with runtime(request).db.read() as conn:
        total = conn.scalar(select(func.count()).select_from(query.subquery()))
        rows = conn.execute(
            query.order_by(audit_events.c.created_at.desc(), audit_events.c.id)
            .limit(limit)
            .offset(offset)
        ).mappings()
        return {"items": [event_info(conn, row) for row in rows], "total": total}


@router.get("/activity/export")
def export(
    request: Request,
    format: Literal["json", "csv"] = "json",
    asset_id: Identifier | None = None,
    event_type: Identifier | None = None,
    actor_type: Identifier | None = None,
    rule_id: Identifier | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
):
    query = query_events(asset_id, event_type, actor_type, rule_id, since, until)
    with runtime(request).db.read() as conn:
        rows = conn.execute(
            query.order_by(audit_events.c.created_at.desc(), audit_events.c.id).limit(ROWS)
        ).mappings()
        items = [event_info(conn, row) for row in rows]
    headers = {"Content-Disposition": f'attachment; filename="lifevault-activity.{format}"'}
    if format == "json":
        return Response(
            json.dumps(items, ensure_ascii=False), media_type="application/json", headers=headers
        )
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    fields = ("id", "event_type", "actor_type", "asset_id", "operation_id", "rule_id", "created_at")
    writer.writerow(fields)
    writer.writerows([csv_cell(str(row[field] or "")) for field in fields] for row in items)
    return Response(stream.getvalue(), media_type="text/csv", headers=headers)


@router.get("/operations")
def listing(
    request: Request,
    status: Identifier | None = None,
    asset_id: Identifier | None = None,
    limit: LIMIT = 25,
    offset: OFFSET = 0,
):
    query = select(asset_operations)
    if status:
        query = query.where(asset_operations.c.status == status)
    if asset_id:
        query = query.where(asset_operations.c.asset_id == asset_id)
    with runtime(request).db.read() as conn:
        total = conn.scalar(select(func.count()).select_from(query.subquery()))
        rows = conn.execute(
            query.order_by(asset_operations.c.created_at.desc(), asset_operations.c.id)
            .limit(limit)
            .offset(offset)
        ).mappings()
        return {"items": [operation_info(conn, row) for row in rows], "total": total}


@router.post("/operations/{operation_id}/undo")
def undo(operation_id: Identifier, request: Request):
    state = runtime(request)
    row = state.operations.undo(operation_id)
    state.runner.notify()
    with state.db.read() as conn:
        return operation_info(conn, row)
