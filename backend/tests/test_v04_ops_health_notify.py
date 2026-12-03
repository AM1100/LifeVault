import errno
import json
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, insert, select, update

from app.core.errors import ApiError
from app.database.engine import utcnow
from app.feishu.transport import (
    FeishuDeliveryUnknown,
    FeishuRateLimited,
    FeishuSendRejected,
    Transport,
)
from app.health.monitor import severity
from app.models.tables import (
    asset_operations,
    assets,
    automation_events,
    data_sources,
    health_incidents,
    index_jobs,
    notification_outbox,
)
from app.notifications.outbox import Delivery, enqueue
from app.repositories.settings import DEFAULTS
from app.services import asset_operations as operations
from app.services import organize
from tests import test_upload as uploads
from tests import test_v03_feishu as feishu
from tests.conftest import API

managed = uploads.upload_vault
bot = feishu.bot
NOW = datetime(2026, 12, 4, 12)
CHAT = "oc_fixture_health"


@pytest.fixture
def indexed(managed):
    payload = uploads.upload(managed, ("report.txt", b"preserve original content")).json()
    managed.wait(payload["job_id"])
    [asset] = managed.assets()
    return managed, asset


def perform(vault, asset):
    return vault.client.app.state.operations.move(
        asset["id"],
        action="accept_review",
        options={"target_folder": "Documents"},
    )


def rows(vault, table):
    with vault.client.app.state.db.read() as conn:
        return list(conn.execute(select(table)).mappings())


def test_archive_undo_and_audit_survive_asset_deletion(indexed):
    vault, asset = indexed
    moved = perform(vault, asset)
    [operation] = rows(vault, asset_operations)
    assert operation["status"] == "COMMITTED"
    assert moved["relative_path"] == "Documents/report.txt"
    assert not (vault.root / asset["relative_path"]).exists()
    assert (vault.root / moved["relative_path"]).read_bytes() == b"preserve original content"
    listing = vault.client.get(f"{API}/operations").json()["items"]
    assert listing[0]["undo_supported"] and listing[0]["operation_id"] == operation["id"]
    url = f"{API}/operations/{operation['id']}/undo"
    restored = vault.client.post(url, headers=vault.csrf)
    assert restored.status_code == 200 and restored.json()["status"] == "UNDONE"
    assert (vault.root / asset["relative_path"]).exists()
    rejected = vault.client.post(url, headers=vault.csrf)
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "OPERATION_UNDO_CONFLICT"
    with vault.client.app.state.db.write() as conn:
        conn.execute(delete(assets).where(assets.c.id == asset["id"]))
    activity = vault.client.get(f"{API}/activity", params={"asset_id": asset["id"]}).json()
    assert any(event["event_type"] == "operation.undone" for event in activity["items"])
    exported = vault.client.get(f"{API}/activity/export?format=csv")
    assert "operation.committed" in exported.text and str(vault.root) not in exported.text


@pytest.mark.parametrize("conflict", ["occupied", "modified"])
def test_undo_conflict_preserves_both_files(indexed, conflict):
    vault, asset = indexed
    output = perform(vault, asset)
    [operation] = rows(vault, asset_operations)
    destination = vault.root / output["relative_path"]
    origin = vault.root / asset["relative_path"]
    if conflict == "occupied":
        origin.write_bytes(b"unrelated file")
    else:
        destination.write_bytes(b"new contents")
    response = vault.client.post(f"{API}/operations/{operation['id']}/undo", headers=vault.csrf)
    assert response.status_code == 409
    assert destination.read_bytes() == (
        b"new contents" if conflict == "modified" else b"preserve original content"
    )
    assert origin.exists() == (conflict == "occupied")


def test_cross_device_path_copies_verified_contents(indexed, monkeypatch):
    vault, asset = indexed
    source = vault.root / asset["relative_path"]
    original = source.stat()

    def cross_device(*args):
        raise OSError(errno.EXDEV, "fixture cross-device")

    monkeypatch.setattr(operations, "same_link", cross_device)
    output = perform(vault, asset)
    dest = vault.root / output["relative_path"]
    assert dest.read_bytes() == b"preserve original content"
    assert dest.stat().st_ino != original.st_ino and not source.exists()
    assert not list(dest.parent.glob(".lifevault-operation-*"))


@pytest.mark.parametrize("code", [errno.ENODEV, errno.EIO])
def test_copy_or_mount_failure_never_retires_source(indexed, monkeypatch, code):
    vault, asset = indexed

    def interrupted(*args):
        raise OSError(code, "fixture device failure")

    monkeypatch.setattr(operations, "stage_file", interrupted)
    with pytest.raises(ApiError):
        perform(vault, asset)
    assert (vault.root / asset["relative_path"]).read_bytes() == b"preserve original content"
    assert not (vault.root / "Documents/report.txt").exists()
    assert rows(vault, asset_operations)[0]["status"] == "RECOVERY_REQUIRED"


def test_database_failure_after_publish_leaves_original_authoritative(indexed, monkeypatch):
    vault, asset = indexed

    def fail(*args):
        assert (vault.root / "Documents/report.txt").exists()
        raise RuntimeError("fixture catalogue failure")

    monkeypatch.setattr(organize, "update_catalogue", fail)
    with pytest.raises(RuntimeError):
        perform(vault, asset)
    assert (vault.root / asset["relative_path"]).exists()
    assert not (vault.root / "Documents/report.txt").exists()
    assert rows(vault, asset_operations)[0]["status"] == "FAILED"


class ProcessStopped(BaseException):
    pass


@pytest.mark.parametrize("after_catalog", [False, True])
def test_startup_recovers_verified_publish_on_either_side_of_catalogue_commit(
    indexed, monkeypatch, after_catalog
):
    vault, asset = indexed

    def crash(*args):
        raise ProcessStopped

    with monkeypatch.context() as patch:
        if after_catalog:
            patch.setattr(operations, "remove_link", crash)
        else:
            patch.setattr(organize, "update_catalogue", crash)
        with pytest.raises(ProcessStopped):
            perform(vault, asset)
    [operation] = rows(vault, asset_operations)
    assert operation["status"] == "EXECUTING"
    assert (vault.root / asset["relative_path"]).exists()
    assert (vault.root / "Documents/report.txt").exists()
    state = vault.client.app.state
    recovery = operations.AssetOperations(state.db, state.guard)
    recovery.recover()
    recovery.recover()
    assert rows(vault, asset_operations)[0]["status"] == "COMMITTED"
    assert vault.assets()[0]["relative_path"] == "Documents/report.txt"
    assert not (vault.root / asset["relative_path"]).exists()


def test_read_only_and_hash_mismatch_rejected(vault, indexed):
    original = vault.root / "readonly.txt"
    original.write_text("preserved")
    vault.scan(vault.register())
    [asset] = vault.assets()
    with pytest.raises(ApiError) as denied:
        perform(vault, asset)
    assert denied.value.code == "READ_ONLY_SOURCE" and original.read_text() == "preserved"
    managed_vault, managed_asset = indexed
    (managed_vault.root / managed_asset["relative_path"]).write_bytes(b"same size bad contents!!!")
    with pytest.raises(ApiError) as mismatch:
        perform(managed_vault, managed_asset)
    assert mismatch.value.code == "OPERATION_HASH_MISMATCH"


def make_delivery(vault, sender):
    state = vault.client.app.state
    cfg = replace(vault.config, feishu_enabled=True, feishu_allowed_chat_ids=frozenset({CHAT}))
    return Delivery(state.db, cfg, SimpleNamespace(transport=SimpleNamespace(send=sender)))


def test_notification_dedup_cooldown_rate_limit_and_timeout(managed):
    sends = []
    faults = iter([FeishuRateLimited(15), None, TimeoutError()])

    def send(chat_id, message, key):
        sends.append((chat_id, message, key))
        error = next(faults)
        if error:
            raise error

    delivery = make_delivery(managed, send)
    with delivery.db.write() as conn:
        first = enqueue(conn, CHAT, "fixture-one", kind="disk", now=NOW)
        assert first == enqueue(conn, CHAT, "fixture-one", kind="disk", now=NOW)
    assert delivery.step(NOW)
    assert rows(managed, notification_outbox)[0]["status"] == "PENDING"
    assert not delivery.step(NOW + timedelta(seconds=14))
    assert delivery.step(NOW + timedelta(seconds=15))
    assert sends[0][2] == sends[1][2]
    with delivery.db.write() as conn:
        enqueue(conn, CHAT, "fixture-two", kind="disk", now=NOW)
        enqueue(conn, CHAT, "fixture-three", kind="backup", now=NOW)
    for _ in range(3):
        delivery.step(NOW + timedelta(seconds=20))
    result = {row["dedup_key"]: row["status"] for row in rows(managed, notification_outbox)}
    assert result == {
        "fixture-one": "SENT",
        "fixture-two": "SUPPRESSED",
        "fixture-three": "DELIVERY_UNKNOWN",
    }
    assert not delivery.step(NOW + timedelta(days=1)) and len(sends) == 3


def test_quiet_hours_allow_critical_and_daily_brief_crosses_midnight_once(managed):
    sends = []
    delivery = make_delivery(managed, lambda *msg: sends.append(msg))
    quiet = datetime(2026, 12, 4, 16)
    with delivery.db.write() as conn:
        enqueue(conn, CHAT, "warning", kind="disk", severity="WARNING", now=quiet)
        enqueue(conn, CHAT, "critical", kind="mount", severity="CRITICAL", now=quiet)
    for _ in range(2):
        delivery.step(quiet)
    assert len(sends) == 1
    assert {row["status"] for row in rows(managed, notification_outbox)} == {"PENDING", "SENT"}
    evening = datetime(2026, 12, 4, 13)
    delivery.schedule(evening)
    make_delivery(managed, lambda *a: None).schedule(evening)
    delivery.schedule(evening + timedelta(days=1))
    daily = [
        r["dedup_key"] for r in rows(managed, notification_outbox) if r["kind"] == "daily_brief"
    ]
    assert daily == [f"daily_brief:2026-12-04:{CHAT}", f"daily_brief:2026-12-05:{CHAT}"]


def test_transport_sends_allowlisted_chat_without_following_redirect(managed, monkeypatch):
    cfg = replace(managed.config, feishu_allowed_chat_ids=frozenset({CHAT}))
    transport = Transport(cfg)
    sent = []
    monkeypatch.setattr(transport, "authorization", lambda: {"Authorization": "fixture-only"})

    @contextmanager
    def request(method, path, **kwargs):
        sent.append((method, path, json.loads(kwargs["body"])))
        yield [b'{"code":0,"data":{"message_id":"fixture-message"}}']

    monkeypatch.setattr(transport, "request", request)
    key = "12345678-1234-1234-1234-123456789abc"
    assert transport.send(CHAT, "日常简报", key) == "fixture-message"
    assert sent[0][:2] == ("POST", "/open-apis/im/v1/messages?receive_id_type=chat_id")
    assert sent[0][2]["uuid"] == key
    with pytest.raises(FeishuSendRejected):
        transport.send("oc_other", "not allowed", key)
    assert len(sent) == 1

    @contextmanager
    def unknown(*args, **kwargs):
        raise TimeoutError
        yield

    monkeypatch.setattr(transport, "request", unknown)
    with pytest.raises(FeishuDeliveryUnknown):
        transport.send(CHAT, "日常简报", key)


@pytest.mark.parametrize(
    ("free", "inodes", "prior", "expected"),
    [
        (5, 80, None, "CRITICAL"),
        (15, 80, None, "WARNING"),
        (21, 80, "WARNING", "WARNING"),
        (23, 80, "WARNING", "HEALTHY"),
        (50, 1, None, "CRITICAL"),
        (50, 4, None, "WARNING"),
    ],
)
def test_disk_inode_and_hysteresis(free, inodes, prior, expected):
    info = SimpleNamespace(
        f_blocks=100, f_bavail=free, f_frsize=1024**3, f_files=100, f_favail=inodes
    )
    assert severity(info, DEFAULTS, prior) == expected


def test_health_detects_mount_swap_stall_backup_recovery_without_changing_liveness(
    indexed, monkeypatch
):
    vault, asset = indexed
    state = vault.client.app.state
    monitor = state.monitor
    current = utcnow()
    [source] = rows(vault, data_sources)
    trusted = source["expected_device_id"]
    with state.db.write() as conn:
        conn.execute(update(data_sources).values(expected_device_id="other-device"))
        conn.execute(
            update(index_jobs)
            .where(index_jobs.c.job_type == "scan")
            .values(
                status="scanning",
                worker_id="expired-worker",
                lease_until=current - timedelta(seconds=1),
                heartbeat_at=current - timedelta(minutes=10),
            )
        )
        conn.execute(
            insert(automation_events).values(
                id="backup-fixture",
                event_key="backup-fixture",
                event_type="backup.failed",
                payload_json="{}",
                created_at=current,
                status="planned",
            )
        )
    monkeypatch.setattr(state.runner.agy, "health", lambda: {"ok": False})
    monitor.check(now=current, force=True, provider=True)
    overview = monitor.overview(current)
    assert overview["overall_status"] == "DEGRADED" and overview["tasks"]["stalled"] == 1
    assert {row["category"] for row in overview["active_incidents"]} >= {"mount", "task", "backup"}
    assert vault.client.get(f"{API}/health").json()["status"] == "ok"
    assert (vault.root / asset["relative_path"]).exists()
    monitor.check(now=current + timedelta(seconds=1), force=True)
    assert sum(row["kind"] == "mount" for row in rows(vault, health_incidents)) == 1
    with state.db.write() as conn:
        conn.execute(update(data_sources).values(expected_device_id=trusted))
    monitor.check(now=current + timedelta(seconds=2), force=True)
    assert any(row["category"] == "mount" for row in monitor.overview()["recent_recoveries"])


def test_new_l0_commands_and_brief_api_never_call_agy(bot, monkeypatch):
    vault, worker = bot
    monkeypatch.setattr(worker.runner.agy, "request", lambda *a, **k: pytest.fail("L0 called AGY"))
    for ordinal, command in enumerate(
        ("待处理", "任务", "失败", "重复", "磁盘", "规则", "简报", "历史", "帮助")
    ):
        feishu.act(
            worker, command, message=f"om_local_report{ordinal}", event=f"local_report{ordinal}"
        )
        assert feishu.replies(worker)[-1][2].get("text")
    result = vault.client.post(f"{API}/notifications/brief/preview", headers=vault.csrf)
    assert result.status_code == 200 and result.json()["stats"]["received"] == 0
    denied = vault.client.post(
        f"{API}/notifications/brief/send", headers=vault.csrf, json={"chat_id": "oc_unapproved"}
    )
    assert denied.status_code == 403


def test_health_endpoints_report_optional_outages_and_database_liveness_failure(bot, monkeypatch):
    from sqlalchemy.exc import OperationalError

    vault, worker = bot
    state = vault.client.app.state
    worker.state = "disconnected"
    monkeypatch.setattr(state.runner.agy, "health", lambda: {"ok": False})
    response = vault.client.post(f"{API}/health/check", headers=vault.csrf)
    assert response.status_code == 200, response.text
    badges = {row["name"]: row["status"] for row in response.json()["services"]}
    assert (
        badges["sqlite"] == "HEALTHY" and badges["agy_bridge"] == badges["feishu_ws"] == "DEGRADED"
    )
    assert vault.client.get(f"{API}/health/incidents").status_code == 200
    assert vault.client.get(f"{API}/health").status_code == 200

    @contextmanager
    def unavailable():
        raise OperationalError("probe", {}, RuntimeError("fixture unavailable"))
        yield

    with monkeypatch.context() as patch:
        patch.setattr(state.db, "read", unavailable)
        assert vault.client.get(f"{API}/health").status_code == 503


def test_queue_backlog_incident_opens_and_recovers(indexed):
    from app.database.engine import new_id

    vault, _ = indexed
    state = vault.client.app.state
    state.runner.stop()
    [source] = rows(vault, data_sources)
    with state.db.write() as conn:
        conn.execute(
            insert(index_jobs),
            [
                {
                    "id": new_id(),
                    "source_id": source["id"],
                    "status": "pending",
                    "mode": "incremental",
                    "created_at": utcnow(),
                }
                for _ in range(31)
            ],
        )
    state.monitor.check(force=True)
    assert any(row["category"] == "queue" for row in state.monitor.overview()["active_incidents"])
    with state.db.write() as conn:
        conn.execute(
            update(index_jobs).where(index_jobs.c.status == "pending").values(status="cancelled")
        )
    state.monitor.check(force=True)
    assert any(row["category"] == "queue" for row in state.monitor.overview()["recent_recoveries"])


def test_delivered_brief_tombstone_is_preserved_after_restoring_older_backup(managed):
    state = managed.client.app.state
    old_snapshot = state.backups.create(7)
    delivered = []
    delivery = make_delivery(managed, lambda *msg: delivered.append(msg))
    now = utcnow().replace(hour=12, minute=0, second=0, microsecond=0)
    with state.db.write() as conn:
        enqueue(conn, CHAT, "brief-restore-fixture", kind="daily_brief", now=now)
    assert delivery.step(now) and len(delivered) == 1
    state.backups.restore(old_snapshot["id"])
    [record] = rows(managed, notification_outbox)
    assert record["status"] == "SENT"
    assert not delivery.step(now + timedelta(hours=1))


def test_proactive_transport_rejects_real_http_redirect_without_a_second_request(
    managed, monkeypatch
):
    from app.feishu import transport as transport_module

    cfg = replace(managed.config, feishu_allowed_chat_ids=frozenset({CHAT}))
    transport = Transport(cfg)
    sent_paths = []
    monkeypatch.setattr(transport, "authorization", lambda: {"Authorization": "fixture-only"})
    monkeypatch.setattr(transport_module, "resolve", lambda host: "198.18.5.134")

    class Redirect:
        status = 302

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    class Pinned:
        sock = SimpleNamespace(settimeout=lambda value: None)

        def __init__(self, address, deadline):
            assert address == "198.18.5.134"

        def remaining(self):
            return 1

        def request(self, method, path, **kwargs):
            sent_paths.append(path)

        def getresponse(self):
            return Redirect()

        def connect(self):
            pass

        def close(self):
            pass

        def interrupt(self):
            pass

    monkeypatch.setattr(transport_module, "PinnedHTTPS", Pinned)
    with pytest.raises(FeishuSendRejected):
        transport.send(CHAT, "fixture", "12345678-1234-1234-1234-123456789abc")
    assert sent_paths == ["/open-apis/im/v1/messages?receive_id_type=chat_id"]


def test_restart_can_continue_an_intent_interrupted_before_staging(indexed, monkeypatch):
    vault, asset = indexed

    def crash(*args):
        raise ProcessStopped

    with monkeypatch.context() as patch:
        patch.setattr(operations, "stage_file", crash)
        with pytest.raises(ProcessStopped):
            perform(vault, asset)
    assert rows(vault, asset_operations)[0]["status"] == "EXECUTING"
    assert not (vault.root / "Documents/report.txt").exists()
    state = vault.client.app.state
    operations.AssetOperations(state.db, state.guard).recover()
    assert rows(vault, asset_operations)[0]["status"] == "COMMITTED"
    assert (vault.root / "Documents/report.txt").read_bytes() == b"preserve original content"


def test_archive_stops_if_required_mount_marker_disappears_during_staging(indexed, monkeypatch):
    vault, asset = indexed
    state = vault.client.app.state
    marker = vault.root / ".lifevault-source"
    marker.write_text("trusted source", encoding="utf-8")
    with state.db.write() as conn:
        conn.execute(update(data_sources).values(require_sentinel=True))
    original_stage = operations.stage_file

    def change_mount(*args):
        original_stage(*args)
        marker.unlink()

    monkeypatch.setattr(operations, "stage_file", change_mount)
    with pytest.raises(ApiError) as failure:
        perform(vault, asset)
    assert failure.value.code == "STORAGE_UNAVAILABLE"
    assert (vault.root / asset["relative_path"]).exists()
    assert not (vault.root / "Documents/report.txt").exists()
