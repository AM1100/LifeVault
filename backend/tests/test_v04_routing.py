import json
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from subprocess import CompletedProcess
from threading import Thread
from time import monotonic, sleep

import httpx
import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text

from app.ai.agy_client import AgyClient
from app.ai.routing import qa_tier
from app.core.config import (
    BLOCKED_AGY_MODELS,
    DEFAULT_AGY_ALLOWED_MODELS,
    DEFAULT_AGY_L2_MODEL,
    DEFAULT_AGY_L3_MODEL,
    Config,
)
from app.core.errors import ApiError
from app.database.engine import Database
from app.feishu.worker import Worker
from app.main import create_app
from app.models.tables import agy_call_logs
from tests.conftest import API, PASSWORD, Vault
from tests.test_v03_feishu import FakeTransport, act, bridge_module, prepare, replies

L2 = DEFAULT_AGY_L2_MODEL
L3 = DEFAULT_AGY_L3_MODEL
METRICS = f"{API}/organize/metrics"
SETTINGS = f"{API}/settings"
USAGE = {"input_tokens": 100, "output_tokens": 20, "thinking_tokens": 4, "total_tokens": 124}
SUGGESTION = {
    "target_folder": "Notes",
    "is_new_folder": True,
    "tags": ["routing", "memo"],
    "summary": "Routing metrics example",
    "confidence": 0.55,
    "reason": "Requires human review",
}


def result(model, output, *, tokens=USAGE, duration_ms=17):
    return {
        "structured_output": output,
        "meta": {"model": model, "duration_ms": duration_ms, "usage": tokens},
    }


@pytest.fixture
def routing_vault(config, tmp_path, monkeypatch):
    config = prepare(config, tmp_path)

    def start_with_fake_transport(worker):
        assert worker.check_floor()
        worker.transport = worker.assistant.transport = FakeTransport()
        worker.connected()

    monkeypatch.setattr(Worker, "start", start_with_fake_transport)
    app = create_app(config)
    with TestClient(app) as client:
        response = client.post(
            f"{API}/auth/login", json={"username": "admin", "password": PASSWORD}
        )
        assert response.status_code == 200
        yield (
            Vault(
                client,
                config.allowed_roots[0],
                config,
                {"X-CSRF-Token": response.json()["csrf_token"]},
            ),
            app.state.feishu,
        )


@contextmanager
def local_bridge(module, **kwargs):
    with module.BridgeServer(
        "127.0.0.1", 0, "routing-fixture", module.DEFAULT_MODEL, 2, **kwargs
    ) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_0005_upgrade_adds_metrics_and_preserves_existing_data(tmp_path):
    db = Database(tmp_path / "routing-db.sqlite")
    config = AlembicConfig(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    try:
        with db.write() as conn:
            config.attributes["connection"] = conn
            command.upgrade(config, "0005")
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0005"
            conn.execute(
                text(
                    "INSERT INTO settings(key, value_json, updated_at) "
                    "VALUES ('theme', :value, CURRENT_TIMESTAMP)"
                ),
                {"value": '"light"'},
            )
            command.upgrade(config, "head")
            command.check(config)
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0007"
            assert (
                conn.scalar(text("SELECT value_json FROM settings WHERE key='theme'")) == '"light"'
            )
            assert {idx["name"] for idx in inspect(conn).get_indexes("agy_call_logs")} == {
                "idx_agy_call_logs_created_at"
            }
            assert set(conn.execute(select(agy_call_logs)).keys()) == {
                "id",
                "task_type",
                "tier",
                "model",
                "status",
                "duration_ms",
                "input_tokens",
                "output_tokens",
                "thinking_tokens",
                "total_tokens",
                "error_message",
                "created_at",
                "request_id",
                "trigger_source",
                "retry_count",
                "fallback_reason",
                "tokens_estimated",
            }
    finally:
        db.engine.dispose()


def test_config_env_and_settings_legacy_alias(vault, monkeypatch):
    monkeypatch.setenv("LIFEVAULT_AGY_L2_MODEL", "fixture-l2")
    monkeypatch.setenv("LIFEVAULT_AGY_L3_MODEL", "fixture-l3")
    monkeypatch.setenv("LIFEVAULT_AGY_ALLOWED_MODELS", " fixture-l2, fixture-l3 ")
    configured = Config.from_env()
    assert configured.agy_l2_model == "fixture-l2" and configured.agy_l3_model == "fixture-l3"
    assert configured.agy_allowed_models == {"fixture-l2", "fixture-l3"}

    settings = vault.client.get(SETTINGS).json()
    assert settings["version"] == "0.4.1-rc.1"
    assert settings["agy_model"] == settings["agy_l2_model"] == L2
    assert settings["agy_l3_model"] == L3
    patch = vault.client.patch(SETTINGS, headers=vault.csrf, json={"agy_model": L3})
    assert (
        patch.status_code == 200 and patch.json()["agy_model"] == patch.json()["agy_l2_model"] == L3
    )
    patch = vault.client.patch(
        SETTINGS, headers=vault.csrf, json={"agy_l2_model": L2, "agy_l3_model": L2}
    )
    assert (
        patch.status_code == 200 and patch.json()["agy_model"] == patch.json()["agy_l3_model"] == L2
    )
    patch = vault.client.patch(
        SETTINGS, headers=vault.csrf, json={"agy_model": L2, "agy_l2_model": L3}
    )
    assert patch.status_code == 422
    patch = vault.client.patch(SETTINGS, headers=vault.csrf, json={"agy_l3_model": None})
    assert patch.status_code == 422
    patch = vault.client.patch(SETTINGS, headers=vault.csrf, json={"agy_l3_model": L3})
    assert patch.status_code == 200 and patch.json()["agy_l3_model"] == L3


@pytest.mark.parametrize("model", sorted(BLOCKED_AGY_MODELS))
def test_blocked_model_rejected_by_settings_and_all_bridge_routes(vault, monkeypatch, model):
    for key in ("agy_model", "agy_l2_model", "agy_l3_model"):
        patch = vault.client.patch(SETTINGS, headers=vault.csrf, json={key: model})
        assert patch.status_code == 422 and patch.json()["error"]["code"] == "AGY_MODEL_NOT_ALLOWED"

    # An accidental allowlist change still cannot authorize the higher Hydrogen tiers.
    unsafe = replace(vault.config, agy_allowed_models=DEFAULT_AGY_ALLOWED_MODELS | {model})
    assert not unsafe.agy_model_allowed(model)
    bridge = bridge_module()
    monkeypatch.setattr(
        bridge, "analyze", lambda *args: pytest.fail("Disallowed model invoked AGY")
    )
    monkeypatch.setattr(
        bridge, "feishu_analyze", lambda *args: pytest.fail("Disallowed model invoked AGY")
    )
    with local_bridge(bridge, allowed_models=DEFAULT_AGY_ALLOWED_MODELS | {model}) as url:
        with httpx.Client(
            base_url=url, trust_env=False, headers={"X-Bridge-Token": "routing-fixture"}
        ) as client:
            for path, context in [
                ("/analyze", {"context": {"content_excerpt": "fixture"}}),
                (
                    "/feishu/intent",
                    {
                        "text": "test",
                        "candidate_count": 0,
                        "has_pending_action": False,
                        "recent_turns": [],
                    },
                ),
                (
                    "/feishu/qa",
                    {"question": "test", "snippets": [{"id": "S1", "text": "evidence"}]},
                ),
            ]:
                assert client.post(path, json={**context, "model": model}).status_code == 400


def test_bridge_reports_selected_or_default_model_and_cli_usage(monkeypatch):
    bridge = bridge_module()
    calls = []

    def cli(args, **kwargs):
        calls.append(args[args.index("--model") + 1])
        output = {"status": "SUCCESS", "structured_output": SUGGESTION, "usage": USAGE}
        return CompletedProcess(args, 0, stdout=json.dumps(output).encode())

    monkeypatch.setattr(bridge.subprocess, "run", cli)
    monkeypatch.setenv("LIFEVAULT_BRIDGE_ALLOWED_MODELS", f"{L2},{L3},fixture-model")
    with local_bridge(bridge) as url:
        with httpx.Client(
            base_url=url, trust_env=False, headers={"X-Bridge-Token": "routing-fixture"}
        ) as client:
            response = client.post("/analyze", json={"context": {"content_excerpt": "fixture"}})
            assert response.status_code == 200
            data = response.json()
            assert data["structured_output"] == SUGGESTION
            assert data["meta"]["model"] == L2 and data["meta"]["usage"] == USAGE
            assert isinstance(data["meta"]["duration_ms"], int) and data["meta"]["duration_ms"] >= 0
            chosen = client.post("/analyze", json={"model": "fixture-model", "context": {}}).json()
            assert chosen["meta"]["model"] == "fixture-model"
    assert calls == [L2, "fixture-model"]


def test_organize_and_feishu_intent_use_l2_with_no_failure_or_confidence_escalation(
    routing_vault, monkeypatch
):
    vault, worker = routing_vault
    calls = []
    failure = False

    def request(path, payload, **kwargs):
        calls.append((path, payload["model"]))
        if failure:
            raise ApiError(504, "AGY_TIMEOUT", "The AGY bridge timed out.")
        if path == "/analyze":
            return result(payload["model"], SUGGESTION)
        assert path == "/feishu/intent"
        return result(payload["model"], {"intent": "recent_files"}, duration_ms=23)

    monkeypatch.setattr(worker.runner.agy, "request", request)
    submitted = vault.client.post(
        f"{API}/assets/upload",
        headers=vault.csrf,
        files={"files": ("review.txt", b"routingfixture context")},
    ).json()
    vault.wait(submitted["job_id"])
    deadline = monotonic() + 12
    while monotonic() < deadline:
        indexed = vault.assets()
        if indexed and indexed[0]["organize_status"] == "pending_review":
            break
        sleep(0.04)
    [asset] = vault.assets()
    assert asset["organize_status"] == "pending_review" and asset["directory"] == "_inbox"
    assert calls == [("/analyze", L2)]

    act(worker, "状态", message="om_routing_status", event="event_routing_status")
    act(worker, "最近", message="om_routing_recent", event="event_routing_recent")
    act(worker, "1", message="om_routing_pick", event="event_routing_pick")
    act(worker, "刚才那个", message="om_routing_reference", event="event_routing_reference")
    assert calls == [("/analyze", L2)]

    act(worker, "List some files", message="om_routing_intent", event="event_routing_intent")
    failure = True
    act(worker, "routingfixture", message="om_routing_fallback", event="event_routing_fallback")
    assert "本地关键词结果" in replies(worker)[-1][2]["text"]

    # A real organizer retry also stays on L2, and keeps the managed original in the inbox.
    queued = vault.client.post(
        f"{API}/organize/assets/{asset['id']}/analyze", headers=vault.csrf
    ).json()
    vault.wait(queued["id"])
    assert (
        vault.assets()[0]["organize_status"] == "failed"
        and vault.assets()[0]["directory"] == "_inbox"
    )
    assert calls == [
        ("/analyze", L2),
        ("/feishu/intent", L2),
        ("/feishu/intent", L2),
        ("/analyze", L2),
    ]

    metrics = vault.client.get(METRICS).json()
    assert metrics["total_calls"] == 4
    assert metrics["by_tier"]["L2"]["failed"] == 2
    assert metrics["by_tier"]["L3"] == {
        "calls": 0,
        "failed": 0,
        "avg_duration_ms": 0.0,
        "total_tokens": 0,
    }
    assert metrics["by_model"][L2]["total_tokens"] == USAGE["total_tokens"] * 2
    successes = [row for row in metrics["recent"] if row["status"] == "success"]
    assert {row["duration_ms"] for row in successes} == {17, 23}
    assert {row["model"] for row in successes} == {L2}
    assert all({key: row[key] for key in USAGE} == USAGE for row in successes)
    failures = [row for row in metrics["recent"] if row["status"] == "failed"]
    assert all(row["error_message"] == "The AGY bridge timed out." for row in failures)
    assert all(row["total_tokens"] is None for row in failures)
    with worker.db.read() as conn:
        assert len(conn.execute(select(agy_call_logs)).all()) == 4


def test_qa_uses_l3_for_actual_cross_asset_evidence_or_complex_question(routing_vault, monkeypatch):
    vault, worker = routing_vault
    (vault.root / "one.txt").write_text("firstonly has one source. crosscase has evidence A.")
    (vault.root / "two.txt").write_text("crosscase has evidence B.")
    vault.scan(vault.register())
    calls = []

    def request(path, payload, **kwargs):
        calls.append((path, payload["model"]))
        if path == "/feishu/intent":
            query = "crosscase" if "crosscase" in payload["text"] else "firstonly"
            return result(payload["model"], {"intent": "qa_with_citations", "query": query})
        snippet = payload["snippets"][0]
        output = {
            "status": "answered",
            "claims": [
                {
                    "text": "The evidence is indexed.",
                    "citations": [{"snippet_id": snippet["id"], "quote": snippet["text"][:20]}],
                }
            ],
        }
        return result(payload["model"], output)

    monkeypatch.setattr(worker.runner.agy, "request", request)
    act(worker, "firstonly 是什么？", message="om_l2_qa", event="event_l2_qa")
    act(worker, "crosscase 是什么？", message="om_l3_dual", event="event_l3_dual")
    act(worker, "综合分析 firstonly", message="om_l3_complex", event="event_l3_complex")
    assert calls == [
        ("/feishu/intent", L2),
        ("/feishu/qa", L2),
        ("/feishu/intent", L2),
        ("/feishu/qa", L3),
        ("/feishu/intent", L2),
        ("/feishu/qa", L3),
    ]
    metrics = vault.client.get(METRICS).json()
    assert metrics["by_tier"]["L3"]["calls"] == 2
    assert metrics["by_model"][L3]["avg_duration_ms"] == 17.0
    assert {item["tier"] for item in metrics["recent"] if item["task_type"] == "feishu_qa"} == {
        "L2",
        "L3",
    }
    assert qa_tier("总结所有记录", {"one"}) == "L3"
    assert qa_tier("What's the answer?", {"one"}) == "L2"


def test_usage_validation_and_model_mismatch_are_recorded(routing_vault, monkeypatch):
    vault, worker = routing_vault
    client = AgyClient(vault.config, worker.db)
    monkeypatch.setattr(
        client,
        "request",
        lambda *args, **kwargs: result(
            L2,
            {"intent": "recent_files"},
            tokens={
                "input_tokens": 41,
                "output_tokens": 9,
                "thinking_tokens": True,
                "total_tokens": -1,
            },
        ),
    )
    client.feishu_intent(L2, {"text": "fixture"})
    monkeypatch.setattr(
        client, "request", lambda *args, **kwargs: result(L3, {"intent": "recent_files"})
    )
    with pytest.raises(ApiError, match="different model"):
        client.feishu_intent(L2, {"text": "fixture"})
    metrics = vault.client.get(METRICS).json()
    assert metrics["by_model"][L2]["calls"] == 2
    failure, success = metrics["recent"]
    assert success["total_tokens"] == 50 and success["thinking_tokens"] is None
    assert failure["status"] == "failed" and failure["total_tokens"] is None
    assert failure["error_message"] == "The AGY bridge reported a different model."
