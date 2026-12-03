from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update

from app.database.engine import Database
from app.main import create_app
from app.models.tables import index_jobs
from app.repositories import jobs
from tests.conftest import API, PASSWORD, Vault


def test_incremental_add_modify_move_delete_and_fts_consistency(vault):
    target = vault.root / "initial.md"
    target.write_text("motor 首次索引 电机驱动芯片")
    source_id = vault.register()
    result = vault.scan(source_id)
    assert result["processed_files"] == 1
    original = vault.assets()[0]
    original_id = original["id"]
    tag = vault.client.post(f"{API}/tags", headers=vault.csrf, json={"name": "Project"}).json()[
        "id"
    ]
    assert (
        vault.client.put(
            f"{API}/assets/{original_id}/tags", headers=vault.csrf, json={"tag_ids": [tag]}
        ).status_code
        == 200
    )
    assert vault.scan(source_id)["processed_files"] == 0
    assert vault.search("motor")["total"] == 1
    target.write_text("updated 文字更新 极限 列表")
    new = vault.root / "new.txt"
    new.write_text("another keyword")
    check = vault.client.post(f"{API}/sources/{source_id}/check", headers=vault.csrf).json()
    assert check["modified"] == ["initial.md"] and check["added"] == ["new.txt"]
    assert vault.scan(source_id)["processed_files"] == 2
    assert vault.search("motor")["total"] == 0
    assert vault.search("updated")["items"][0]["asset"]["id"] == original_id
    moved = vault.root / "renamed.md"
    target.rename(moved)
    vault.scan(source_id)
    result = vault.search("updated")["items"][0]["asset"]
    assert result["id"] == original_id and result["filename"] == "renamed.md"
    assert result["tags"][0]["id"] == tag and result["sha256"] != original["sha256"]
    assert vault.search("initial")["total"] == 0
    assert vault.search("renamed")["total"] == 1
    moved.unlink()
    vault.scan(source_id)
    assert vault.search("updated")["total"] == 0
    with vault.client.app.state.db.read() as conn:
        assert (
            conn.scalar(
                text("SELECT count(*) FROM assets_fts WHERE asset_id = :id"), {"id": original_id}
            )
            == 0
        )
    deletion = vault.client.delete(f"{API}/sources/{source_id}", headers=vault.csrf)
    assert deletion.status_code == 204 and new.exists()
    with vault.client.app.state.db.read() as conn:
        assert conn.scalar(text("SELECT count(*) FROM assets_fts")) == 0


def test_duplicates_and_unsupported_files(vault):
    (vault.root / "a.txt").write_text("duplicate")
    (vault.root / "b.txt").write_text("duplicate")
    (vault.root / "opaque.bin").write_bytes(b"\x00\xff")
    source = vault.register()
    vault.scan(source)
    duplicate = vault.search("duplicate")["items"]
    assert len(duplicate) == 2 and len({item["asset"]["sha256"] for item in duplicate}) == 1
    assert len({item["asset"]["id"] for item in duplicate}) == 2
    unsupported = vault.search("opaque")["items"][0]["asset"]
    assert unsupported["category"] == "other" and unsupported["extraction_status"] == "unsupported"
    assert (
        vault.client.get(f"{API}/assets/{unsupported['id']}/content").json()["extraction_status"]
        == "no_text_extracted"
    )


@pytest.fixture
def indexed_search(vault):
    (vault.root / "automation.py").write_text(
        "电机驱动芯片测试；系统极限与Python 列表。Linux DeepSeek <script>alert(1)</script> C++ a+b"
    )
    (vault.root / "different.txt").write_text("Python without the other term")
    vault.scan(vault.register())
    return vault


@pytest.mark.parametrize(
    "keyword", ["电机", "极限", "列表", "Python 列表", "电机驱动芯片", "Linux", "DeepSeek"]
)
def test_chinese_and_mixed_search(indexed_search, keyword):
    found = indexed_search.search(keyword)
    assert found["total"] == 1, found
    assert found["fallback_used"] is False and "<mark>" in found["items"][0]["snippet"]


def test_short_query_and_safe_snippets(indexed_search):
    result = indexed_search.search("电")
    assert result["fallback_used"] is True and result["total"] == 1
    snippet = result["items"][0]["snippet"]
    assert (
        "<mark>电</mark>" in snippet and "<script>" not in snippet and "&lt;script&gt;" in snippet
    )
    for query in ("C++", "a+b", '"Python" OR (something*)', "notfoundterm", '"'):
        assert indexed_search.search(query)["query"] == query
    assert indexed_search.search("notfoundterm")["total"] == 0
    punctuation = indexed_search.search("*():")
    assert punctuation["total"] == 0 and punctuation["items"] == punctuation["tokens"] == []
    assert punctuation["fallback_used"] is False
    assert indexed_search.search("Python", page=99)["fallback_used"] is False
    assert indexed_search.client.get(f"{API}/search", params={"q": " "}).status_code == 422


def test_jobs_cancel_retry_and_restart(vault, monkeypatch):
    import threading

    runner = vault.client.app.state.runner
    source = vault.register()
    release = threading.Event()
    entered = threading.Event()
    original = runner.scanner.run

    def delayed(job, check):
        entered.set()
        release.wait(5)
        return original(job, check)

    monkeypatch.setattr(runner.scanner, "run", delayed)
    try:
        first = vault.client.post(
            f"{API}/sources/{source}/scan", headers=vault.csrf, json={"mode": "full"}
        ).json()["id"]
        assert entered.wait(3)
        cancelled = vault.client.post(f"{API}/jobs/{first}/cancel", headers=vault.csrf)
        assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
        retried = vault.client.post(f"{API}/jobs/{first}/retry", headers=vault.csrf)
        assert retried.status_code == 202
        assert retried.json()["id"] != first and retried.json()["mode"] == "full"
    finally:
        release.set()
    assert vault.wait(retried.json()["id"])["status"] == "completed"
    assert (
        vault.client.post(
            f"{API}/jobs/{retried.json()['id']}/retry", headers=vault.csrf
        ).status_code
        == 409
    )


def test_recovery_of_interrupted_job(config):
    with TestClient(create_app(config)) as client:
        login = client.post(f"{API}/auth/login", json={"username": "admin", "password": PASSWORD})
        csrf = {"X-CSRF-Token": login.json()["csrf_token"]}
        source = Vault(client, config.allowed_roots[0], config, csrf).register()
    db = Database(config.db_path)
    with db.write() as conn:
        queued = jobs.queue(conn, source, "full")
        conn.execute(
            update(index_jobs)
            .where(index_jobs.c.id == queued["id"])
            .values(
                status="parsing",
                processed_files=123,
            )
        )
    db.engine.dispose()
    (config.allowed_roots[0] / "new.txt").write_text("new document")
    with TestClient(create_app(config)) as client:
        login = client.post(f"{API}/auth/login", json={"username": "admin", "password": PASSWORD})
        assert login.status_code == 200
        result = Vault(client, config.allowed_roots[0], config, {}).wait(queued["id"])
        assert result["status"] == "completed" and result["processed_files"] == 1
        with client.app.state.db.read() as conn:
            assert conn.scalar(select(index_jobs.c.status)) == "completed"


def test_watchdog_queues_incremental_scan(vault):
    source = vault.register(watch_enabled=True)
    manager = vault.client.app.state.watch
    deadline = monotonic() + 8
    while vault.root not in manager.watches and monotonic() < deadline:
        sleep(0.04)
    assert vault.root in manager.watches
    (vault.root / "new.md").write_text("watched document")
    while monotonic() < deadline:
        jobs = vault.client.get(f"{API}/jobs", params={"source_id": source}).json()["items"]
        if jobs:
            assert vault.wait(jobs[0]["id"])["status"] == "completed"
            assert vault.search("watched")["total"] == 1
            return
        sleep(0.04)
    pytest.fail("File monitoring did not queue a scan.")


def test_synthetic_read_only_fixture(vault):
    documents = {
        "motor.txt": "步进电机驱动芯片",
        "limits.txt": "函数的极限",
        "lists.md": "Python 列表的排序与遍历",
        "linux.md": "Linux 文件权限",
        "network.txt": "本地网络配置",
        "storage.md": "磁盘容量与备份",
        "notes.txt": "项目会议纪要",
        "calendar.txt": "每周复习计划",
        "reference.md": "资料目录",
        "experiment.txt": "实验记录",
    }
    before = {}
    for name, content in documents.items():
        path = vault.root / name
        payload = content.encode("utf-8")
        path.write_bytes(payload)
        before[path] = (path.stat().st_mtime_ns, payload)

    result = vault.scan(vault.register())
    assert result["total_files"] == len(documents)
    for term in ("电机", "极限", "列表", "Python", "Python 列表", "Linux", "电"):
        assert vault.search(term)["total"] > 0, term
    assert vault.search("电")["fallback_used"] is True
    assert before == {
        path: (path.stat().st_mtime_ns, path.read_bytes()) for path in vault.root.iterdir()
    }


def test_incremental_same_size_and_restored_mtime(vault):
    import os

    target = vault.root / "file.txt"
    target.write_text("twoalpha")
    source = vault.register()
    vault.scan(source)
    original = target.stat()
    target.write_text("newwords")
    os.utime(target, ns=(original.st_atime_ns, original.st_mtime_ns))
    assert vault.scan(source)["processed_files"] == 1
    assert vault.search("twoalpha")["total"] == 0
    assert vault.search("newwords")["total"] == 1


def test_short_substring_falls_back_after_no_fts_hit(indexed_search):
    hit = indexed_search.search("机驱")
    assert hit["total"] == 1
    assert hit["fallback_used"] is True
    assert "<mark>机驱</mark>" in hit["items"][0]["snippet"]
