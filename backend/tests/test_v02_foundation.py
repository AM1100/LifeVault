import csv
from io import StringIO
from pathlib import Path
from threading import Event

from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import func, select, text

from app.core.source_mount import EMPTY_ROOT_ERROR
from app.database.engine import Database
from app.models.tables import assets
from tests.conftest import API, PASSWORD


def test_real_v01_to_v02_upgrade_preserves_fts_and_matches_models(tmp_path):
    db = Database(tmp_path / "before.sqlite")
    cfg = AlembicConfig(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    with db.write() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0001")
        conn.exec_driver_sql(
            "INSERT INTO data_sources(id,name,root_path,created_at,updated_at) "
            "VALUES ('origin','Original','/origin','2026-12-04','2026-12-04')"
        )
        conn.exec_driver_sql(
            "INSERT INTO assets(id,source_id,relative_path,directory,filename,extension,mime_type,category,"
            "size_bytes,mtime_ns,modified_at,sha256,index_status,extraction_status,created_at,updated_at) "
            "VALUES ('a','origin','note.txt','','note.txt','.txt','text/plain','notes',5,0,'2026-12-04',"
            "'digest','indexed','ok','2026-12-04','2026-12-04')"
        )
        conn.exec_driver_sql(
            "INSERT INTO asset_contents(asset_id,raw_text,updated_at) VALUES ('a','preserved','2026-12-04')"
        )
        conn.exec_driver_sql("INSERT INTO assets_fts VALUES ('a','note','note','preserved')")
        conn.exec_driver_sql(
            "INSERT INTO index_jobs(id,source_id,mode,status,created_at) VALUES ('j','origin','full','completed','2026-12-04')"
        )
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0001"

    db.migrate()
    with db.read() as conn:
        cfg.attributes["connection"] = conn
        command.check(cfg)
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0004"
        assert conn.exec_driver_sql(
            "SELECT status,require_sentinel,last_error FROM data_sources"
        ).one() == ("healthy", 0, None)
        assert conn.exec_driver_sql(
            "SELECT raw_text,text_source,ocr_status FROM asset_contents"
        ).one() == ("preserved", "native", "none")
        assert conn.exec_driver_sql("SELECT job_type,priority,paused_at FROM index_jobs").one() == (
            "scan",
            0,
            None,
        )
        assert (
            conn.scalar(text("SELECT asset_id FROM assets_fts WHERE assets_fts MATCH 'preserved'"))
            == "a"
        )
        assert not conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    db.engine.dispose()


def queue(vault, source_id, **body):
    response = vault.client.post(
        f"{API}/sources/{source_id}/scan",
        json={"mode": "incremental", **body},
        headers=vault.csrf,
    )
    assert response.status_code == 202, response.text
    return response.json()


def test_empty_root_circuit_preserves_all_assets_and_fts(vault):
    first = vault.root / "one.txt"
    second = vault.root / "two.txt"
    first.write_text("retainedkeyword")
    second.write_text("retainedkeyword")
    source = vault.register()
    vault.scan(source)
    ids = {item["id"] for item in vault.assets()}
    first.unlink()
    second.unlink()
    failed = vault.wait(queue(vault, source)["id"])
    assert failed["status"] == "failed" and failed["error_message"] == EMPTY_ROOT_ERROR
    assert {item["id"] for item in vault.assets()} == ids
    assert vault.search("retainedkeyword")["total"] == 2
    with vault.client.app.state.db.read() as conn:
        assert conn.scalar(text("SELECT count(*) FROM assets_fts")) == 2
        assert conn.scalar(select(func.count()).select_from(assets)) == 2
    storage = vault.client.get(f"{API}/storage/status").json()["items"][0]
    assert storage["status"] == "unmounted" and storage["asset_count"] == 2
    assert storage["last_error"] == EMPTY_ROOT_ERROR
    assert storage["last_scanned_at"] is not None

    first.write_text("retainedkeyword")
    second.write_text("retainedkeyword")
    vault.scan(source)
    restored = vault.client.get(f"{API}/storage/status").json()["items"][0]
    assert restored["status"] == "healthy" and restored["last_error"] is None


def test_required_sentinel_and_storage_capacity(vault, tmp_path):
    item = vault.root / "document.txt"
    item.write_text("indexednote")
    source = vault.register(require_sentinel=True)
    failed = vault.wait(queue(vault, source)["id"])
    assert failed["status"] == "failed" and ".lifevault-source" in failed["error_message"]
    missing = vault.client.get(f"{API}/storage/status").json()["items"][0]
    assert missing["status"] == "unmounted" and missing["total_bytes"] is None
    marker = vault.root / ".lifevault-source"
    external = tmp_path / "marker"
    external.touch()
    marker.symlink_to(external)
    assert vault.wait(queue(vault, source)["id"])["status"] == "failed"
    marker.unlink()
    marker.touch()
    vault.scan(source)
    active = vault.client.get(f"{API}/storage/status").json()["items"][0]
    assert active["require_sentinel"] and active["status"] == "healthy"
    assert active["asset_count"] == 1 and active["total_bytes"] >= active["free_bytes"] > 0
    assert active["used_bytes"] >= 0
    assert {asset["filename"] for asset in vault.assets()} == {"document.txt"}
    marker.unlink()
    assert vault.wait(queue(vault, source)["id"])["status"] == "failed"
    assert vault.search("indexednote")["total"] == 1


def test_removed_root_marks_unmounted_and_preserves_index(vault, tmp_path):
    (vault.root / "document.txt").write_text("mountkeyword")
    source = vault.register()
    vault.scan(source)
    vault.root.rename(tmp_path / "temporarily-unmounted")
    assert vault.wait(queue(vault, source)["id"])["status"] == "failed"
    checked = vault.client.get(f"{API}/sources/{source}").json()
    assert checked["status"] == "unmounted" and checked["asset_count"] == 1


def test_job_priority_dedup_and_pause_resume(vault):
    source = vault.register()
    runner = vault.client.app.state.runner
    runner.stop()
    image = queue(vault, source, job_type="embed_image")
    embed = queue(vault, source, job_type="embed_text")
    ocr = queue(vault, source, job_type="ocr")
    duplicate = queue(vault, source, job_type="dedup")
    normal = queue(vault, source)
    reindex = queue(vault, source, job_type="reindex")
    same = queue(vault, source, mode="full")
    assert same["id"] == normal["id"] and same["mode"] == "full"
    assert [job["priority"] for job in (normal, reindex, duplicate, ocr, embed, image)] == [
        0,
        0,
        1,
        2,
        3,
        4,
    ]
    assert len(vault.client.get(f"{API}/jobs").json()["items"]) == 6
    pause = vault.client.post(f"{API}/jobs/{normal['id']}/pause", headers=vault.csrf)
    assert pause.json()["status"] == "paused" and pause.json()["paused_at"]
    paused = vault.client.get(
        f"{API}/jobs", params={"status": "paused", "job_type": "scan"}
    ).json()["items"]
    assert [job["id"] for job in paused] == [normal["id"]]
    assert runner.claim()["id"] == reindex["id"]
    resume = vault.client.post(f"{API}/jobs/{normal['id']}/resume", headers=vault.csrf)
    assert resume.json()["status"] == "pending" and resume.json()["paused_at"] is None
    assert [runner.claim()["id"] for _ in range(5)] == [
        job["id"] for job in (normal, duplicate, ocr, embed, image)
    ]


def test_running_job_pauses_and_resumes(vault, monkeypatch):
    (vault.root / "entry.txt").write_text("pauseable")
    source = vault.register()
    scanner = vault.client.app.state.runner.scanner
    original = scanner.snapshot
    started, release = Event(), Event()

    def delayed(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(scanner, "snapshot", delayed)
    job_id = queue(vault, source)["id"]
    try:
        assert started.wait(5)
        result = vault.client.post(f"{API}/jobs/{job_id}/pause", headers=vault.csrf)
        assert result.json()["status"] == "paused"
        assert (
            vault.client.post(f"{API}/jobs/{job_id}/resume", headers=vault.csrf).json()["status"]
            == "pending"
        )
    finally:
        release.set()
    assert vault.wait(job_id)["status"] == "completed"


def test_duplicate_list_export_and_originals_unchanged(vault):
    for name in ("short.txt", "longername.txt", "other.txt"):
        (vault.root / name).write_text("same" if name != "other.txt" else "different")
    import os

    os.utime(vault.root / "short.txt", (1_700_000_000, 1_700_000_000))
    source = vault.register()
    vault.scan(source)
    job = vault.wait(queue(vault, source, job_type="dedup")["id"])
    assert job["status"] == "completed" and job["processed_files"] == 2
    route = f"{API}/duplicates"
    report = vault.client.get(route).json()
    assert (
        report["total_groups"],
        report["total_duplicate_files"],
        report["reclaimable_bytes"],
    ) == (1, 2, 4)
    group = report["groups"][0]
    assert group["count"] == 2 and group["assets"][0]["filename"] == "short.txt"
    assert group["recommended_keep_id"] == group["assets"][0]["id"]
    exported = vault.client.get(route + "/export", params={"format": "json"})
    assert exported.json() == report and exported.headers["content-disposition"].endswith('.json"')
    exported = vault.client.get(route + "/export", params={"format": "csv"})
    assert len(list(csv.DictReader(StringIO(exported.text)))) == 2
    assert all(
        (vault.root / name).exists() for name in ("short.txt", "longername.txt", "other.txt")
    )


def make_backup(vault, **options):
    response = vault.client.post(f"{API}/backups", json=options or None, headers=vault.csrf)
    assert response.status_code == 201, response.text
    return response.json()


def test_wal_backup_verify_restore_and_safety_snapshot(vault):
    (vault.root / "previous.txt").write_text("previouskeyword")
    source = vault.register()
    vault.scan(source)
    saved = make_backup(vault)
    path = vault.config.backup_dir / saved["filename"]
    assert path.is_file() and saved["size_bytes"] == path.stat().st_size
    base = f"{API}/backups/{saved['id']}"
    assert (
        vault.client.post(base + "/verify", headers=vault.csrf).json()["integrity_status"] == "ok"
    )
    (vault.root / "later.txt").write_text("laterkeyword")
    vault.scan(source)
    for body in (None, {"confirm": False}, {"confirm": "true"}):
        assert (
            vault.client.post(base + "/restore", headers=vault.csrf, json=body).status_code == 400
        )
    assert vault.search("laterkeyword")["total"] == 1

    response = vault.client.post(base + "/restore", headers=vault.csrf, json={"confirm": True})
    assert response.status_code == 200, response.text
    result = response.json()
    assert (
        result["restored"]
        and result["safety_backup_id"] == result["pre_restore_backup"]["id"] != saved["id"]
    )
    assert vault.client.get(f"{API}/auth/me").status_code == 200
    assert vault.search("previouskeyword")["total"] == 1
    assert vault.search("laterkeyword")["total"] == 0
    assert (vault.root / "later.txt").exists()
    safety = result["pre_restore_backup"]
    restored = vault.client.post(
        f"{API}/backups/{safety['id']}/restore", headers=vault.csrf, json={"confirm": True}
    )
    assert restored.status_code == 200, restored.text
    assert vault.search("laterkeyword")["total"] == 1


def test_backup_retention_and_failed_verification(vault):
    first = make_backup(vault)
    newest = make_backup(vault, keep_last_n=1)
    assert not (vault.config.backup_dir / first["filename"]).exists()
    assert vault.client.get(f"{API}/backups").json()["items"] == [newest]
    (vault.config.backup_dir / newest["filename"]).write_bytes(b"not SQLite")
    base = f"{API}/backups/{newest['id']}"
    assert (
        vault.client.post(base + "/verify", headers=vault.csrf).json()["integrity_status"]
        == "failed"
    )
    assert (
        vault.client.post(base + "/restore", headers=vault.csrf, json={"confirm": True}).status_code
        == 409
    )
    assert len(vault.client.get(f"{API}/backups").json()["items"]) == 1


def test_model_registry_preferences_without_download(vault):
    route = f"{API}/models"
    entries = vault.client.get(route).json()["items"]
    catalog = {entry["id"]: entry for entry in entries}
    assert set(catalog) == {
        "bge-small-zh-v1.5",
        "rapidocr-ppocrv4",
        "mobileclip-s0",
        "local-zh-en-ngram-384",
    }
    for name in ("bge-small-zh-v1.5", "mobileclip-s0"):
        assert catalog[name]["status"] == "not_downloaded" and not catalog[name]["enabled"]
    for name in ("rapidocr-ppocrv4", "local-zh-en-ngram-384"):
        assert catalog[name]["status"] == "ready" and catalog[name]["enabled"]
    assert all(not entry["loaded"] for entry in entries)
    model = route + "/bge-small-zh-v1.5"
    enabled = vault.client.post(model + "/enable", headers=vault.csrf).json()
    assert enabled["enabled"] and not enabled["loaded"] and enabled["local_path"] is None
    unloaded = vault.client.post(model + "/unload", headers=vault.csrf).json()
    assert unloaded["enabled"] and not unloaded["loaded"]
    assert not vault.client.post(model + "/disable", headers=vault.csrf).json()["enabled"]
    assert vault.client.post(route + "/missing/enable", headers=vault.csrf).status_code == 404


def test_unavailable_ai_job_fails_explicitly(vault):
    source = vault.register()
    result = vault.wait(queue(vault, source, job_type="embed_image")["id"])
    assert result["status"] == "failed"
    assert "AI engine" in result["error_message"]


def test_restore_does_not_resurrect_previous_credentials(vault):
    original = make_backup(vault)
    updated_password = "replacement-auth-password"
    response = vault.client.post(
        f"{API}/auth/password",
        headers=vault.csrf,
        json={"current_password": PASSWORD, "new_password": updated_password},
    )
    assert response.status_code == 204
    login = vault.client.post(
        f"{API}/auth/login", json={"username": "admin", "password": updated_password}
    )
    assert login.status_code == 200
    csrf = {"X-CSRF-Token": login.json()["csrf_token"]}
    restored = vault.client.post(
        f"{API}/backups/{original['id']}/restore",
        headers=csrf,
        json={"confirm": True},
    )
    assert restored.status_code == 200, restored.text
    assert vault.client.get(f"{API}/auth/me").status_code == 200
    old = vault.client.post(f"{API}/auth/login", json={"username": "admin", "password": PASSWORD})
    assert old.status_code == 401
