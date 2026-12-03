from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from threading import Barrier
from time import sleep

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import func, select, text

from app.automation import repository
from app.automation.engine import Engine, action_key, manual
from app.automation.events import publish
from app.automation.rules import ACTIONS, TRIGGERS
from app.automation.schedule import schedule_daily
from app.core.path_guard import PathGuard
from app.database.engine import Database
from app.models.tables import (
    asset_operations,
    audit_events,
    automation_action_runs,
    automation_events,
    automation_rules,
    automation_runs,
    index_jobs,
    notification_outbox,
    scheduler_state,
)
from app.services.backups import BackupService
from tests import test_upload
from tests.conftest import API

managed_vault = test_upload.upload_vault

NOW = datetime(2026, 12, 4, 13)
BASE = f"{API}/automations"


class Harness:
    def __init__(self, db, config):
        self.db = db
        self.config = config
        self.guard = PathGuard(config)
        self.engine = Engine(db, config, self.guard)

    def revise(self, rule, **patch):
        with self.db.write() as connection:
            return repository.revise(connection, rule, patch, self.guard, self.config)

    def enable(self, rule, **patch):
        return self.revise(
            rule,
            **{
                "enabled": True,
                "dry_run": False,
                "conditions": None,
                "actions": [{"type": "audit"}],
                "cooldown_seconds": 0,
                **patch,
            },
        )

    def emit(self, kind, key, **payload):
        with self.db.write() as connection:
            return publish(connection, kind, key, payload, at=NOW)

    def drain(self, now=NOW):
        for _ in range(40):
            if not self.engine.step(now):
                return
        pytest.fail("Automation queue did not settle.")

    def all(self, table):
        with self.db.read() as connection:
            return list(connection.execute(select(table)).mappings())


@pytest.fixture
def automation(config):
    db = Database(config.db_path)
    db.migrate()
    try:
        yield Harness(db, config)
    finally:
        db.engine.dispose()


def test_0007_adds_tables_and_inactive_templates_without_changing_0006_data(config):
    db = Database(config.db_path)
    alembic = AlembicConfig(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    try:
        with db.write() as conn:
            alembic.attributes["connection"] = conn
            command.upgrade(alembic, "0006")
            conn.execute(
                text("INSERT INTO settings VALUES ('automation-test', 'true', CURRENT_TIMESTAMP)")
            )
            command.upgrade(alembic, "head")
            command.check(alembic)
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0007"
            assert (
                conn.scalar(text("SELECT value_json FROM settings WHERE key='automation-test'"))
                == "true"
            )
            assert conn.exec_driver_sql("PRAGMA integrity_check").scalar() == "ok"
            assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            assert conn.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
            rows = repository.rows(conn)
            assert len(rows) == 8 and all(not row["enabled"] and row["dry_run"] for row in rows)
            assert all(row["trigger"] in TRIGGERS for row in rows)
            assert len(TRIGGERS) == 13 and len(ACTIONS) == 12
    finally:
        db.engine.dispose()


def test_single_event_deduplication_and_action_key(automation):
    automation.enable("pdf-ocr")
    event_id = automation.emit("asset.indexed", "asset:1")
    assert automation.emit("asset.indexed", "asset:1") == event_id
    automation.drain()
    (run,) = automation.all(automation_runs)
    (action,) = automation.all(automation_action_runs)
    assert run["status"] == "completed" and action["status"] == "succeeded"
    assert action["idempotency_key"] == action_key(event_id, "pdf-ocr", 2, 0)
    assert action["attempt_count"] == 1


def test_multirule_priority_and_and_or_conditions(automation):
    automation.enable(
        "pdf-ocr",
        priority=20,
        conditions={
            "and": [
                {"field": "has_text", "op": "eq", "value": True},
                {
                    "or": [
                        {"field": "extension", "op": "eq", "value": ".pdf"},
                        {"field": "filename", "op": "regex", "value": r"^notes-.*\.md$"},
                    ]
                },
            ]
        },
    )
    automation.enable("feishu-organize", priority=10)
    automation.emit("asset.indexed", "no-condition-match", has_text=False, extension=".pdf")
    automation.drain()
    assert [row["rule_id"] for row in automation.all(automation_runs)] == ["feishu-organize"]
    automation.emit("asset.indexed", "matches-both", has_text=True, filename="notes-test.md")
    automation.drain()
    executed = [
        row["rule_id"]
        for row in automation.all(audit_events)
        if row["event_type"] == "automation.audit"
    ]
    assert executed == ["feishu-organize", "feishu-organize", "pdf-ocr"]


def test_disabled_cooldown_and_max_executions(automation):
    automation.emit("asset.indexed", "disabled")
    automation.drain()
    assert not automation.all(automation_runs)
    automation.enable("pdf-ocr", cooldown_seconds=60, max_executions=2)
    for index, seconds in enumerate((0, 10, 60, 130)):
        automation.emit("asset.indexed", f"event:{index}")
        automation.drain(NOW + timedelta(seconds=seconds))
    assert len(automation.all(automation_runs)) == 2


def test_durable_dry_run_records_plan_without_effects(automation):
    automation.enable(
        "pdf-ocr",
        dry_run=True,
        actions=[{"type": "notify_feishu"}, {"type": "audit"}],
    )
    automation.emit("asset.indexed", "dry-run")
    automation.drain()
    assert automation.all(automation_runs)[0]["status"] == "dry_run"
    assert automation.all(automation_action_runs)[0]["status"] == "dry_run"
    for table in (audit_events, notification_outbox, asset_operations):
        assert not automation.all(table)


def test_per_event_action_limit_and_cycle_depth(automation):
    automation.enable("pdf-ocr", actions=[{"type": "audit"}] * 8)
    automation.enable("feishu-organize")
    parent = automation.emit("asset.indexed", "parent")
    with automation.db.write() as conn:
        child = publish(
            conn,
            "asset.pending_review",
            "child",
            {},
            parent_id=parent,
            origin_rule_id="pdf-ocr",
            at=NOW,
        )
        grandchild = publish(conn, "task.failed", "grandchild", {}, parent_id=child, at=NOW)
        assert publish(conn, "asset.indexed", "cycle", {}, parent_id=child, at=NOW) is None
        assert publish(conn, "backup.failed", "too-deep", {}, parent_id=grandchild, at=NOW) is None
    automation.drain()
    assert len(automation.all(automation_action_runs)) == 8
    assert {r["error_message"] for r in automation.all(automation_runs)} == {
        None,
        "event_action_limit",
    }
    assert sorted(r["depth"] for r in automation.all(automation_events)) == [0, 1, 2]


def test_restart_and_rule_version_snapshot_between_actions(automation):
    previous = automation.enable(
        "daily-brief", actions=[{"type": "audit"}, {"type": "generate_brief"}]
    )
    automation.emit("schedule.daily", "restart")
    assert automation.engine.step(NOW)
    assert automation.engine.step(NOW)
    assert (
        len([r for r in automation.all(automation_action_runs) if r["status"] == "succeeded"]) == 1
    )

    automation.revise("daily-brief", actions=[{"type": "audit"}])
    automation.db.engine.dispose()
    automation.engine = Engine(automation.db, automation.config, automation.guard)
    automation.drain()
    (run,) = automation.all(automation_runs)
    assert run["rule_version"] == previous["version"]
    assert all(r["attempt_count"] == 1 for r in automation.all(automation_action_runs))
    with automation.db.read() as conn:
        assert len(repository.versions(conn, "daily-brief")) == 3
        serialized = repository.list_runs(conn, limit=10, offset=0)["items"][0]
    assert serialized["rule_snapshot"]["actions"][1]["type"] == "generate_brief"
    assert serialized["actions_succeeded"] == 2


def test_partial_failure_savepoint_and_bounded_backoff(automation, monkeypatch):
    automation.enable("daily-brief", actions=[{"type": "generate_brief"}, {"type": "audit"}])
    automation.emit("schedule.daily", "partial")
    original = automation.engine.actions.execute

    def execute(conn, action, event, facts, now):
        if action["action_type"] == "generate_brief":
            conn.execute(automation_rules.update().values(last_failure_reason="must roll back"))
            raise OSError("temporary fixture")
        return original(conn, action, event, facts, now)

    monkeypatch.setattr(automation.engine.actions, "execute", execute)
    automation.drain()
    assert [row["attempt_count"] for row in automation.all(automation_action_runs)] == [1, 0]
    assert not any(r["last_failure_reason"] for r in automation.all(automation_rules))
    automation.drain(NOW + timedelta(seconds=2))
    automation.drain(NOW + timedelta(seconds=6))
    assert automation.all(automation_runs)[0]["status"] == "partial_failed"
    assert [row["attempt_count"] for row in automation.all(automation_action_runs)] == [3, 1]


def test_competing_workers_claim_single_action(automation):
    automation.enable("daily-brief")
    automation.emit("schedule.daily", "workers")
    barrier = Barrier(2)

    def worker():
        engine = Engine(Database(automation.db.path), automation.config, automation.guard)
        try:
            barrier.wait(timeout=5)
            for _ in range(4):
                engine.step(NOW)
        finally:
            engine.db.engine.dispose()

    with ThreadPoolExecutor(max_workers=2) as pool:
        workers = [pool.submit(worker) for _ in range(2)]
        for future in workers:
            future.result(timeout=10)
    assert len(automation.all(automation_runs)) == 1
    assert automation.all(automation_action_runs)[0]["attempt_count"] == 1
    assert (
        sum(event["event_type"] == "automation.audit" for event in automation.all(audit_events))
        == 1
    )


def test_scheduler_cursor_is_durable_and_emits_once_per_day(automation):
    schedule_daily(automation.db, NOW)
    schedule_daily(Database(automation.db.path), NOW + timedelta(minutes=15))
    schedule_daily(automation.db, NOW + timedelta(days=1))
    events = automation.all(automation_events)
    assert [event["event_key"] for event in events] == ["daily:2026-12-04", "daily:2026-12-05"]
    assert len(automation.all(scheduler_state)) == 1


@pytest.mark.parametrize(
    "patch",
    [
        {"actions": [{"type": "shell", "params": {"command": "id"}}]},
        {"actions": [{"type": "audit"}] * 9},
        {"actions": [{"type": "notify_feishu", "params": {"recipient": "unapproved-chat"}}]},
        {"actions": [{"type": "archive", "params": {"target_folder": "../escape"}}]},
        {"conditions": {"field": "filename", "op": "regex", "value": "(x+)+"}},
        {"conditions": {"field": "filename", "op": "regex", "value": "x" * 129}},
        {"conditions": {"and": [{"field": "has_text", "op": "eq", "value": True}] * 17}},
    ],
)
def test_rule_patch_rejects_illegal_actions_and_invalid_conditions(vault, patch):
    response = vault.client.patch(f"{BASE}/rules/pdf-ocr", json=patch, headers=vault.csrf)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "AUTOMATION_RULE_INVALID"


def test_authenticated_api_lists_versions_previews_and_triggers(vault):
    assert (
        vault.client.patch(f"{BASE}/rules/daily-brief", json={"enabled": True}).status_code == 403
    )
    rules = vault.client.get(f"{BASE}/rules").json()["items"]
    assert len(rules) == 8
    route = f"{BASE}/rules/daily-brief"
    response = vault.client.patch(
        route, json={"enabled": True, "dry_run": False}, headers=vault.csrf
    )
    assert response.status_code == 200
    detail = vault.client.get(route).json()
    assert [item["version"] for item in detail["versions"]] == [2, 1]

    with vault.client.app.state.db.read() as conn:
        before = conn.scalar(select(func.count()).select_from(automation_runs))
    simulated = vault.client.post(f"{route}/dry-run", headers=vault.csrf).json()
    assert (
        simulated["matched"] and simulated["planned_actions"][0]["action_type"] == "generate_brief"
    )
    with vault.client.app.state.db.read() as conn:
        assert conn.scalar(select(func.count()).select_from(automation_runs)) == before

    headers = {**vault.csrf, "Idempotency-Key": "run-today"}
    triggered = vault.client.post(f"{route}/trigger", headers=headers)
    assert triggered.status_code == 202
    rerun = vault.client.post(f"{route}/trigger", headers=headers)
    assert triggered.json()["run_id"] == rerun.json()["run_id"]
    runs = vault.client.get(f"{BASE}/runs", params={"rule_id": "daily-brief", "dry_run": "false"})
    assert runs.status_code == 200
    assert runs.json()["total"] >= 1
    assert triggered.json()["run_id"] in [row["run_id"] for row in runs.json()["items"]]


def test_web_receipt_reuses_scan_and_indexed_event_plans_safe_archive(managed_vault):
    client, csrf = managed_vault.client, managed_vault.csrf
    for rule_id, action in (
        ("image-index", {"type": "index"}),
        ("pdf-ocr", {"type": "archive", "params": {"target_folder": "Documents"}}),
    ):
        patched = client.patch(
            f"{BASE}/rules/{rule_id}",
            headers=csrf,
            json={"enabled": True, "dry_run": False, "conditions": None, "actions": [action]},
        )
        assert patched.status_code == 200, patched.text

    uploaded = test_upload.upload(managed_vault, ("report.txt", b"phase-two automation receipt"))
    assert uploaded.status_code == 201, uploaded.text
    payload = uploaded.json()
    managed_vault.wait(payload["job_id"])
    db = client.app.state.db
    for _ in range(100):
        with db.read() as conn:
            operation = conn.execute(select(asset_operations)).mappings().first()
            if operation and operation["status"] == "COMMITTED":
                assert (
                    conn.scalar(
                        select(func.count())
                        .select_from(index_jobs)
                        .where(
                            index_jobs.c.job_type == "scan",
                            index_jobs.c.source_id == payload["source_id"],
                        )
                    )
                    == 1
                )
                break
        sleep(0.04)
    else:
        pytest.fail("The asset.indexed event did not complete a managed archive.")

    assert operation["from_path"] == "_inbox/report.txt"
    assert operation["to_path"] == "Documents/report.txt"
    assert operation["status"] == "COMMITTED"
    assert (
        managed_vault.root / operation["to_path"]
    ).read_bytes() == b"phase-two automation receipt"
    assert not (managed_vault.root / operation["from_path"]).exists()


def test_outbox_is_idempotent_and_snapshot_restore_quarantines_historical_work(automation):
    config = replace(automation.config, feishu_allowed_chat_ids=frozenset({"oc_fixture"}))
    automation.engine = Engine(automation.db, config, automation.guard)
    automation.enable("storage-alert", actions=[{"type": "notify_feishu"}])
    event = automation.emit("storage.low_space", "low-space")
    assert automation.emit("storage.low_space", "low-space") == event
    automation.drain()
    (queued,) = automation.all(notification_outbox)
    assert queued["recipient"] == "oc_fixture"
    assert queued["status"] == "PENDING"

    automation.enable("daily-brief")
    automation.emit("schedule.daily", "pending-unscheduled-event")
    with automation.db.write() as conn:
        manual(conn, "daily-brief", now=NOW, key="snapshot-fixture")
    backup = BackupService(automation.db, config.backup_dir, automation.guard)
    record = backup.create(7)
    automation.drain()
    backup.restore(record["id"])

    notifications = automation.all(notification_outbox)
    assert len(notifications) == 1 and notifications[0]["status"] == "DELIVERY_UNKNOWN"
    assert {row["status"] for row in automation.all(automation_events)} == {
        "planned",
        "quarantined",
    }
    assert automation.engine.step(NOW) is False
    assert any(
        row["error_message"] == "AUTOMATION_RESTORE_REVIEW"
        for row in automation.all(automation_runs)
    )
