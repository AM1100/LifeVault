from dataclasses import replace
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from subprocess import DEVNULL, CompletedProcess
from time import monotonic, sleep

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, text, update

from app.ai.agy_client import AgyClient, Suggestion
from app.core.errors import ApiError
from app.database.engine import Database, utcnow
from app.main import create_app
from app.models.tables import access_history, asset_chunks, asset_contents, asset_embeddings
from app.services import organize
from tests.conftest import API, PASSWORD, Vault


@pytest.fixture
def managed(config, tmp_path):
    config = replace(config, upload_dir=tmp_path / "uploads")
    with TestClient(create_app(config)) as client:
        auth = client.post(f"{API}/auth/login", json={"username": "admin", "password": PASSWORD})
        yield Vault(client, config.upload_dir, config, {"X-CSRF-Token": auth.json()["csrf_token"]})


def upload(vault, name="guide.txt", body=b"uniquepreservationword", folder=None):
    response = vault.client.post(
        f"{API}/assets/upload",
        headers=vault.csrf,
        files={"files": (name, body)},
        data={} if folder is None else {"subdir": folder},
    )
    assert response.status_code == 201, response.text
    result = response.json()
    assert vault.wait(result["job_id"])["status"] == "completed"
    return result


def route(asset, action):
    return f"{API}/organize/assets/{asset['id']}/{action}"


def suggest(monkeypatch, vault, **overrides):
    seen = []
    change = {
        "target_folder": "Notes/Python",
        "is_new_folder": True,
        "tags": ["Python", "notes"],
        "summary": "架构教程与详细分析",
        "confidence": 0.96,
        "reason": "这是一份技术笔记。",
        **overrides,
    }

    def mock(model, context):
        seen.append((model, context))
        return Suggestion.model_validate(change)

    monkeypatch.setattr(vault.client.app.state.runner.agy, "analyze", mock)
    return seen


def analyze(vault, asset):
    response = vault.client.post(route(asset, "analyze"), headers=vault.csrf)
    assert response.status_code == 202, response.text
    job = vault.wait(response.json()["id"])
    assert job["job_type"] == "ai_organize" and job["priority"] == 4
    return job


def test_0004_upgrade_keeps_existing_sqlite_content(tmp_path):
    db = Database(tmp_path / "v03.sqlite")
    cfg = AlembicConfig(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    with db.write() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0003")
        conn.exec_driver_sql(
            "INSERT INTO data_sources(id,name,root_path,created_at,updated_at) "
            "VALUES ('s','old','/old','2026-01-01','2026-01-01')"
        )
        conn.exec_driver_sql(
            "INSERT INTO assets(id,source_id,relative_path,directory,filename,extension,mime_type,category,"
            "size_bytes,mtime_ns,modified_at,sha256,index_status,extraction_status,created_at,updated_at) "
            "VALUES ('a','s','old.txt','','old.txt','.txt','text/plain','notes',5,0,'2026-01-01',"
            "'digest','indexed','ok','2026-01-01','2026-01-01')"
        )
        conn.exec_driver_sql(
            "INSERT INTO tags(id,name,created_at) VALUES ('t','Old tag','2026-01-01')"
        )
        conn.exec_driver_sql("INSERT INTO asset_tags(asset_id,tag_id) VALUES ('a','t')")
    db.migrate()
    with db.read() as conn:
        cfg.attributes["connection"] = conn
        command.check(cfg)
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0007"
        assert conn.exec_driver_sql(
            "SELECT relative_path,summary_source,organize_status FROM assets"
        ).one() == ("old.txt", "none", "unorganized")
        assert conn.exec_driver_sql("SELECT asset_id,tag_id,source FROM asset_tags").one() == (
            "a",
            "t",
            "manual",
        )
    db.engine.dispose()


def test_default_upload_destination_and_settings(managed):
    receipt = upload(managed)
    assert receipt["uploaded"][0]["relative_path"] == "_inbox/guide.txt"
    assert (managed.root / "_inbox/guide.txt").is_file()
    chosen = upload(managed, "alternate.txt", folder="Explicit")
    assert chosen["uploaded"][0]["relative_path"] == "Explicit/alternate.txt"
    settings = managed.client.get(f"{API}/settings").json()
    assert settings["ai_confidence_threshold"] == 0.8 and settings["ai_max_folder_depth"] == 2
    assert settings["ai_organize_enabled"] and settings["ai_auto_archive_enabled"]
    assert settings["managed_top_folders"] == [
        "Documents",
        "Study",
        "Code",
        "Notes",
        "Photos",
        "Archive",
    ]
    assert settings["agy_model"] == settings["agy_l2_model"] == "gemini-4-hydrogen-low"
    assert (
        managed.client.patch(
            f"{API}/settings", headers=managed.csrf, json={"managed_top_folders": ["../bad"]}
        ).status_code
        == 422
    )


def test_all_organize_actions_deny_read_only_assets(managed):
    origin = managed.config.allowed_roots[0]
    attachment = origin / "readonly.txt"
    attachment.write_bytes(b"immutable")
    reader = Vault(managed.client, origin, managed.config, managed.csrf)
    source_id = reader.register()
    reader.scan(source_id)
    asset = managed.assets(source_id=source_id)[0]
    for action in ("analyze", "accept", "ignore", "undo"):
        result = managed.client.post(route(asset, action), headers=managed.csrf)
        assert result.status_code == 403 and result.json()["error"]["code"] == "READ_ONLY_SOURCE"
    mixed = managed.client.post(
        f"{API}/organize/batch/analyze",
        headers=managed.csrf,
        json={"asset_ids": [asset["id"]]},
    )
    generic = managed.client.post(
        f"{API}/sources/{source_id}/scan",
        headers=managed.csrf,
        json={"job_type": "ai_organize"},
    )
    assert generic.status_code == 403 and generic.json()["error"]["code"] == "READ_ONLY_SOURCE"
    assert mixed.status_code == 403 and attachment.read_bytes() == b"immutable"


@pytest.mark.parametrize(
    "folder", ["../bad", "/absolute", ".private", "Notes/a/b", "Notes//x", "Notes\\other"]
)
def test_manual_target_rejects_traversal_and_depth(managed, folder):
    upload(managed)
    asset = managed.assets()[0]
    response = managed.client.post(
        route(asset, "accept"), headers=managed.csrf, json={"target_folder": folder}
    )
    assert response.status_code == 400 and (managed.root / "_inbox/guide.txt").is_file()


def test_linked_directories_and_files_do_not_escape(managed, tmp_path):
    upload(managed)
    asset = managed.assets()[0]
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    (managed.root / "Notes").symlink_to(outside, target_is_directory=True)
    denied = managed.client.post(
        route(asset, "accept"), headers=managed.csrf, json={"target_folder": "Notes"}
    )
    assert denied.status_code == 403
    origin = managed.root / asset["relative_path"]
    origin.unlink()
    origin.symlink_to(outside / "keep.txt")
    denied = managed.client.post(
        route(asset, "accept"), headers=managed.csrf, json={"target_folder": "Study"}
    )
    assert denied.status_code == 403
    assert (outside / "keep.txt").read_text() == "keep" and not (outside / "guide.txt").exists()


def test_auto_archive_preserves_content_vectors_history_and_manual_tags(managed, monkeypatch):
    receipt = upload(managed)
    asset = managed.assets()[0]
    asset_id = asset["id"]
    embed = managed.client.post(f"{API}/sources/{receipt['source_id']}/embed", headers=managed.csrf)
    assert managed.wait(embed.json()["id"])["status"] == "completed"
    tag = managed.client.post(f"{API}/tags", headers=managed.csrf, json={"name": "Python"}).json()
    assert (
        managed.client.put(
            f"{API}/assets/{asset_id}/tags",
            headers=managed.csrf,
            json={"tag_ids": [tag["id"]]},
        ).status_code
        == 200
    )
    database = managed.client.app.state.db
    with database.write() as conn:
        conn.execute(
            update(asset_contents)
            .where(asset_contents.c.asset_id == asset_id)
            .values(
                ocr_status="completed",
                text_source="mixed",
                ocr_updated_at=utcnow(),
            )
        )
        conn.execute(
            insert(access_history).values(id="visit", asset_id=asset_id, accessed_at=utcnow())
        )

    def derived_rows():
        with database.read() as conn:
            return [
                conn.execute(select(table).where(table.c.asset_id == asset_id)).all()
                for table in (asset_contents, asset_chunks, asset_embeddings, access_history)
            ]

    before = derived_rows()
    assert all(before)
    received = suggest(monkeypatch, managed)
    assert analyze(managed, asset)["status"] == "completed"
    updated = managed.assets()[0]
    assert (updated["id"], updated["sha256"]) == (asset_id, asset["sha256"])
    assert updated["relative_path"] == "Notes/Python/guide.txt"
    assert updated["organize_status"] == "auto_organized" and updated["summary_source"] == "ai"
    assert {tag["name"]: tag["source"] for tag in updated["tags"]} == {
        "Python": "manual",
        "notes": "ai",
    }
    assert received[0][0] == "gemini-4-hydrogen-low" and not received[0][1]["content_empty"]
    assert derived_rows() == before
    assert not (managed.root / asset["relative_path"]).exists()
    assert (managed.root / updated["relative_path"]).read_bytes() == b"uniquepreservationword"
    assert managed.search("uniquepreservationword")["items"][0]["asset"]["id"] == asset_id
    assert managed.search("教程")["items"][0]["asset"]["id"] == asset_id
    logs = managed.client.get(route(asset, "logs")).json()["items"]
    assert logs[0]["action"] == "auto_move" and logs[0]["operator"] == "agy"
    managed.scan(receipt["source_id"])
    assert derived_rows() == before


@pytest.mark.parametrize(
    "body,overrides",
    [
        (b"content", {"confidence": 0.4}),
        (b"", {}),
        (b"content", {"target_folder": "Other"}),
    ],
)
def test_uncertain_or_unauthorized_top_suggestions_need_review(
    managed, monkeypatch, body, overrides
):
    upload(managed, body=body)
    asset = managed.assets()[0]
    suggest(monkeypatch, managed, **overrides)
    assert analyze(managed, asset)["status"] == "completed"
    item = managed.client.get(f"{API}/organize/inbox").json()["items"][0]
    assert (
        item["organize_status"] == "pending_review" and item["relative_path"] == "_inbox/guide.txt"
    )
    assert item["suggested_folder"] and item["suggested_tags"]
    assert not (managed.root / item["suggested_folder"]).exists()
    ignored = managed.client.post(route(asset, "ignore"), headers=managed.csrf)
    assert ignored.json()["organize_status"] == "ignored"
    assert managed.client.get(f"{API}/organize/inbox").json()["total"] == 0
    assert (managed.root / asset["relative_path"]).is_file()


def test_manual_accept_collision_undo_logs_and_filter_tree(managed):
    receipt = upload(managed)
    asset = managed.assets()[0]
    (managed.root / "Documents").mkdir()
    occupied = managed.root / "Documents/guide.txt"
    occupied.write_text("existing")
    response = managed.client.post(
        route(asset, "accept"),
        headers=managed.csrf,
        json={
            "target_folder": "Documents",
            "tags": ["manual choice"],
            "summary": "Manual description word",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["relative_path"] == "Documents/guide (2).txt"
    assert response.json()["summary_source"] == "manual"
    assert occupied.read_text() == "existing"
    assert [
        row["id"]
        for row in managed.assets(directory_prefix="Documents", organize_status="manual_organized")
    ] == [asset["id"]]
    assert not managed.assets(directory="Doc")
    trees = managed.client.get(f"{API}/folders/tree").json()["items"]
    tree = next(item for item in trees if item["source_id"] == receipt["source_id"])
    assert tree["managed"] and tree["children"][0]["path"] == "Documents" and tree["count"] == 1

    (managed.root / "_inbox/guide.txt").write_text("new inbox occupant")
    undone = managed.client.post(route(asset, "undo"), headers=managed.csrf)
    assert undone.status_code == 200, undone.text
    assert undone.json()["relative_path"] == "_inbox/guide (2).txt"
    assert undone.json()["organize_status"] == "pending_review"
    assert (managed.root / "_inbox/guide.txt").read_text() == "new inbox occupant"
    logs = managed.client.get(route(asset, "logs")).json()["items"]
    assert [log["action"] for log in logs] == ["undo", "accept_review"]
    assert managed.client.post(route(asset, "undo"), headers=managed.csrf).status_code == 409


def test_move_rollback_on_database_failure(managed, monkeypatch):
    upload(managed)
    asset = managed.assets()[0]

    def fail(*args, **kwargs):
        raise RuntimeError("Injected index write failure")

    monkeypatch.setattr(organize, "sync_fts", fail)
    rejected = managed.client.post(
        route(asset, "accept"), headers=managed.csrf, json={"target_folder": "Notes"}
    )
    assert rejected.status_code == 500
    assert (managed.root / "_inbox/guide.txt").is_file()
    assert not (managed.root / "Notes/guide.txt").exists()
    assert managed.assets()[0]["relative_path"] == "_inbox/guide.txt"


@pytest.mark.parametrize("code", ["AGY_TIMEOUT", "AGY_INVALID_RESPONSE"])
def test_bridge_failure_keeps_inbox_and_keyword_search(managed, monkeypatch, code):
    upload(managed)
    asset = managed.assets()[0]

    def fail(*args, **kwargs):
        raise ApiError(502, code, "Synthetic bridge failure.")

    monkeypatch.setattr(managed.client.app.state.runner.agy, "analyze", fail)
    job = analyze(managed, asset)
    assert job["status"] == "failed" and job["error_message"]
    result = managed.search("uniquepreservationword")["items"][0]["asset"]
    assert (
        result["organize_status"] == "failed"
        and result["organize_error"] == "Synthetic bridge failure."
    )
    assert result["relative_path"] == "_inbox/guide.txt"
    assert (
        managed.client.get(f"{API}/assets/{asset['id']}/download").content
        == b"uniquepreservationword"
    )


def test_configured_bridge_automatically_analyzes_new_inbox(config, tmp_path, monkeypatch):
    seen = []

    def decide(self, model, context):
        seen.append(context)
        return Suggestion(
            target_folder="Archive",
            is_new_folder=False,
            tags=["first", "second"],
            summary="Auto",
            confidence=0.99,
            reason="Fixture",
        )

    monkeypatch.setattr(AgyClient, "analyze", decide)
    settings = replace(
        config,
        upload_dir=tmp_path / "uploads",
        agy_bridge_url="http://127.0.0.1:8765",
        agy_bridge_token="synthetic-test-token",
    )
    with TestClient(create_app(settings)) as client:
        login = client.post(f"{API}/auth/login", json={"username": "admin", "password": PASSWORD})
        inbox = Vault(
            client, settings.upload_dir, settings, {"X-CSRF-Token": login.json()["csrf_token"]}
        )
        upload(inbox, body=b"x" * 5500)
        deadline = monotonic() + 10
        while inbox.assets()[0]["organize_status"] != "auto_organized" and monotonic() < deadline:
            sleep(0.05)
        assert inbox.assets()[0]["relative_path"] == "Archive/guide.txt"
        assert len(seen) == 1 and len(seen[0]["content_excerpt"]) == 4000


def test_host_bridge_uses_isolated_strict_cli_arguments(monkeypatch, tmp_path):
    file = Path(__file__).resolve().parents[2] / "bridge/lifevault_agy_bridge.py"
    spec = spec_from_file_location("bridge_smoke", file)
    bridge = module_from_spec(spec)
    spec.loader.exec_module(bridge)
    monkeypatch.setenv("LIFEVAULT_AGY_BRIDGE_TOKEN", "must-not-reach-cli")
    decision = {
        "target_folder": "Notes",
        "is_new_folder": False,
        "summary": "Fixture",
        "tags": ["one", "two"],
        "confidence": 0.92,
        "reason": "Fixture",
    }
    captured = {}

    def run(args, **kwargs):
        import json

        captured["cwd"] = kwargs["cwd"]
        assert Path(kwargs["cwd"]).is_dir() and not list(Path(kwargs["cwd"]).iterdir())
        assert kwargs["stdin"] == DEVNULL and "LIFEVAULT_AGY_BRIDGE_TOKEN" not in kwargs["env"]
        assert args[0] == "/usr/local/bin/agy" and "--effort" not in args
        assert args[-2] == "--print" and "LIFEVAULT_UNTRUSTED_" in args[-1]
        assert json.loads(args[args.index("--settings") + 1]) == {
            "toolPermission": "strict",
            "allowNonWorkspaceAccess": False,
            "enableTerminalSandbox": True,
        }
        return CompletedProcess(args, 0, json.dumps({"structured_output": decision}).encode())

    monkeypatch.setattr(bridge.subprocess, "run", run)
    assert bridge.analyze("gemini-4-hydrogen-medium", {"content_excerpt": "fixture"}, 3) == (
        decision,
        None,
    )
    assert not Path(captured["cwd"]).exists()


def test_bridge_http_rejects_wrong_token_and_returns_validated_result(config, monkeypatch):
    from threading import Thread
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    file = Path(__file__).resolve().parents[2] / "bridge/lifevault_agy_bridge.py"
    spec = spec_from_file_location("bridge_http_fixture", file)
    bridge = module_from_spec(spec)
    spec.loader.exec_module(bridge)
    decision = {
        "target_folder": "Notes",
        "is_new_folder": False,
        "summary": "Fixture",
        "tags": ["one", "two"],
        "confidence": 0.92,
        "reason": "Fixture",
    }
    monkeypatch.setattr(bridge, "agy_version", lambda: "agy fixture")
    monkeypatch.setattr(bridge, "analyze", lambda *_: (decision, None))
    with bridge.BridgeServer(
        "127.0.0.1", 0, "synthetic-valid", "gemini-4-hydrogen-medium", 1
    ) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            with pytest.raises(HTTPError) as raised:
                urlopen(
                    Request(url + "/analyze", data=b"{}", headers={"X-Bridge-Token": "wrong"}),
                    timeout=3,
                )
            assert raised.value.code == 401
            client = AgyClient(
                replace(config, agy_bridge_url=url, agy_bridge_token="synthetic-valid")
            )
            assert client.health()["agy_version"] == "agy fixture"
            assert (
                client.analyze(
                    "gemini-4-hydrogen-medium", {"content_excerpt": "fixture"}
                ).model_dump()
                == decision
            )
        finally:
            server.shutdown()
            worker.join(timeout=3)
