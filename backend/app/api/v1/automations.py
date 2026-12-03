"""Authenticated automation rule configuration, simulation, and run history."""

from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query, Request
from pydantic import Field, ValidationError
from sqlalchemy import select

from app.api.v1.dependencies import runtime
from app.automation import repository
from app.automation.engine import manual, preview
from app.automation.events import asset_facts, event_row
from app.automation.rules import canonical, invalid
from app.core.errors import ApiError
from app.models.tables import automation_events, automation_runs
from app.schemas.input import Identifier, Input

router = APIRouter(prefix="/automations", tags=["automations"])
RunStatus = Literal[
    "queued", "running", "completed", "partial_failed", "failed", "dry_run", "skipped"
]


class RulePatch(Input):
    name: Annotated[str | None, Field(min_length=1, max_length=120)] = None
    description: Annotated[str | None, Field(max_length=500)] = None
    trigger: Annotated[str | None, Field(min_length=1, max_length=80)] = None
    enabled: Annotated[bool | None, Field(strict=True)] = None
    priority: Annotated[int | None, Field(strict=True, ge=0, le=1000)] = None
    cooldown_seconds: Annotated[int | None, Field(strict=True, ge=0, le=2_592_000)] = None
    max_executions: Annotated[int | None, Field(strict=True, ge=1, le=1_000_000)] = None
    dry_run: Annotated[bool | None, Field(strict=True)] = None
    conditions: dict | None = None
    actions: Annotated[list[dict] | None, Field(min_length=1, max_length=8)] = None


class DryRunInput(Input):
    event_id: Identifier | None = None
    asset_id: Identifier | None = None


class TriggerInput(Input):
    asset_id: Identifier | None = None


@router.get("/rules")
def list_rules(request: Request):
    with runtime(request).db.read() as conn:
        return {"items": [repository.rule_view(row) for row in repository.rows(conn)]}


@router.get("/rules/{rule_id}")
def get_rule(rule_id: Identifier, request: Request):
    with runtime(request).db.read() as conn:
        row = repository.current(conn, rule_id)
        return {**repository.rule_view(row), "versions": repository.versions(conn, rule_id)}


@router.patch("/rules/{rule_id}")
def patch_rule(rule_id: Identifier, request: Request, body: dict):
    try:
        patch = RulePatch.model_validate(body).model_dump(exclude_unset=True)
    except ValidationError:
        raise invalid("The rule has unsupported or out-of-range settings.") from None
    state = runtime(request)
    with state.db.write() as conn:
        item = repository.revise(conn, rule_id, patch, state.guard, state.config)
    state.runner.notify()
    return item


@router.post("/rules/{rule_id}/dry-run")
def dry_run(rule_id: Identifier, request: Request, body: DryRunInput | None = None):
    body = body or DryRunInput()
    if body.asset_id and body.event_id:
        raise invalid("Choose either an event or an asset as the sample.")
    with runtime(request).db.read() as conn:
        rule = repository.current(conn, rule_id)
        event = None
        facts = {}
        if body.event_id:
            event = event_row(conn, body.event_id)
            if event is None:
                raise ApiError(404, "AUTOMATION_EVENT_NOT_FOUND", "Automation event not found.")
        elif body.asset_id:
            facts = asset_facts(conn, body.asset_id)
            if not facts:
                raise ApiError(404, "ASSET_NOT_FOUND", "Asset not found.")
        else:
            event = (
                conn.execute(
                    select(automation_events)
                    .where(automation_events.c.event_type == rule["trigger"])
                    .order_by(automation_events.c.created_at.desc(), automation_events.c.id)
                    .limit(1)
                )
                .mappings()
                .first()
            )
        return preview(
            conn,
            rule,
            event
            if event is not None
            else {
                "id": None,
                "event_type": rule["trigger"],
                "payload_json": canonical(facts),
            },
        )


@router.post("/rules/{rule_id}/trigger", status_code=202)
def trigger(
    rule_id: Identifier,
    request: Request,
    body: TriggerInput | None = None,
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=128)] = None,
):
    state = runtime(request)
    with state.db.write() as conn:
        run_id = manual(conn, rule_id, (body or TriggerInput()).asset_id, key=idempotency_key)
        row = conn.execute(
            select(automation_runs.c.status).where(automation_runs.c.id == run_id)
        ).one()
    state.runner.notify()
    return {"run_id": run_id, "status": row.status}


@router.get("/runs")
def runs(
    request: Request,
    rule_id: Identifier | None = None,
    status: RunStatus | None = None,
    dry_run: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
):
    with runtime(request).db.read() as conn:
        return repository.list_runs(
            conn, rule_id=rule_id, status=status, dry_run=dry_run, limit=limit, offset=offset
        )
