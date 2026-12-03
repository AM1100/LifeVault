from dataclasses import replace
from io import BytesIO
from threading import Event

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select, text

from app.main import create_app
from app.models.tables import assets
from app.services import deletions
from tests.conftest import API, PASSWORD, Vault

ASSETS = f"{API}/assets"
BATCH = f"{ASSETS}/batch/delete"


@pytest.fixture
def inbox(config, tmp_path):
    config = replace(config, upload_dir=tmp_path / "uploads")
    with TestClient(create_app(config)) as client:
        login = client.post(f"{API}/auth/login", json={"username": "admin", "password": PASSWORD})
        assert login.status_code == 200
        yield Vault(
            client,
            config.upload_dir,
            config,
            {"X-CSRF-Token": login.json()["csrf_token"]},
        )


def uploaded(vault, *items):
    response = vault.client.post(
        f"{ASSETS}/upload",
        headers=vault.csrf,
        data={"subdir": "inbox"},
        files=[("files", pair) for pair in items],
    )
    assert response.status_code == 201, response.text
    receipt = response.json()
    assert vault.wait(receipt["job_id"])["status"] == "completed"
    return {asset["filename"]: asset for asset in vault.assets(source_id=receipt["source_id"])}


def read_only_asset(inbox):
    originals = inbox.config.allowed_roots[0]
    document = originals / "static.txt"
    document.write_bytes(b"immutable original")
    readonly = Vault(inbox.client, originals, inbox.config, inbox.csrf)
    source_id = readonly.register(name="Originals")
    readonly.scan(source_id)
    return document, readonly.assets(source_id=source_id)[0]


def image_bytes():
    output = BytesIO()
    Image.new("RGB", (32, 20), "blue").save(output, format="PNG")
    return output.getvalue()


def fts_count(vault, asset_id):
    with vault.client.app.state.db.read() as conn:
        return conn.scalar(
            text("SELECT count(*) FROM assets_fts WHERE asset_id = :id"),
            {"id": asset_id},
        )


def test_deletable_in_asset_detail_list_search_and_stats(inbox):
    editable = uploaded(inbox, ("editable.txt", b"editablekeyword"))["editable.txt"]
    _, readonly = read_only_asset(inbox)
    assert {item["id"]: item["deletable"] for item in inbox.assets()} == {
        editable["id"]: True,
        readonly["id"]: False,
    }
    for item, expected in ((editable, True), (readonly, False)):
        response = inbox.client.get(f"{ASSETS}/{item['id']}")
        assert response.status_code == 200 and response.json()["deletable"] is expected
    result = inbox.search("editablekeyword")["items"][0]["asset"]
    assert result["id"] == editable["id"] and result["deletable"] is True
    stats = inbox.client.get(f"{API}/stats").json()
    for field in ("recent_added", "recent_accessed"):
        assert {item["id"]: item["deletable"] for item in stats[field]} == {
            editable["id"]: True,
            readonly["id"]: False,
        }
    tagged = inbox.client.put(
        f"{ASSETS}/{editable['id']}/tags", headers=inbox.csrf, json={"tag_ids": []}
    )
    assert tagged.status_code == 200 and tagged.json()["deletable"] is True


def test_delete_routes_require_session_and_csrf(inbox):
    asset = uploaded(inbox, ("editable.txt", b"private sample"))["editable.txt"]
    path = f"{ASSETS}/{asset['id']}"
    payload = {"asset_ids": [asset["id"]]}
    assert inbox.client.delete(path).status_code == 403
    assert inbox.client.post(BATCH, json=payload).status_code == 403
    inbox.client.cookies.clear()
    assert inbox.client.delete(path, headers=inbox.csrf).status_code == 401
    assert inbox.client.post(BATCH, headers=inbox.csrf, json=payload).status_code == 401
    assert (inbox.root / asset["relative_path"]).read_bytes() == b"private sample"


def test_read_only_asset_is_rejected_when_uploads_are_enabled(inbox):
    original, asset = read_only_asset(inbox)
    response = inbox.client.delete(f"{ASSETS}/{asset['id']}", headers=inbox.csrf)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "READ_ONLY_SOURCE"
    assert original.read_bytes() == b"immutable original"


def test_read_only_asset_is_rejected_with_uploads_disabled(vault):
    original, asset = read_only_asset(vault)
    assert asset["deletable"] is False
    rejected = vault.client.delete(f"{ASSETS}/{asset['id']}", headers=vault.csrf)
    assert rejected.status_code == 403
    assert rejected.json()["error"]["code"] == "READ_ONLY_SOURCE"
    assert original.read_bytes() == b"immutable original"
    assert vault.client.delete(f"{ASSETS}/missing", headers=vault.csrf).status_code == 404


def test_delete_one_removes_file_thumbnail_row_and_fts(inbox):
    asset = uploaded(inbox, ("onlyphoto.png", image_bytes()))["onlyphoto.png"]
    asset_id = asset["id"]
    assert asset["has_thumbnail"]
    assert inbox.search("onlyphoto")["total"] == 1
    assert fts_count(inbox, asset_id) == 1
    with inbox.client.app.state.db.read() as conn:
        name = conn.scalar(select(assets.c.thumbnail_path).where(assets.c.id == asset_id))
    thumbnail = inbox.config.thumbnail_dir / name
    assert thumbnail.is_file()

    response = inbox.client.delete(f"{ASSETS}/{asset_id}", headers=inbox.csrf)
    assert response.status_code == 204 and response.content == b""
    assert not (inbox.root / asset["relative_path"]).exists()
    assert not thumbnail.exists()
    assert not list(inbox.root.rglob("*.part"))
    assert inbox.client.get(f"{ASSETS}/{asset_id}").status_code == 404
    assert inbox.client.delete(f"{ASSETS}/{asset_id}", headers=inbox.csrf).status_code == 404
    assert inbox.search("onlyphoto")["total"] == 0
    assert fts_count(inbox, asset_id) == 0


def test_batch_rejects_read_only_or_missing_assets_before_mutating(inbox):
    editable = uploaded(inbox, ("keep.txt", b"must remain"))["keep.txt"]
    original, readonly = read_only_asset(inbox)
    for other, expected, code in (
        (readonly["id"], 403, "READ_ONLY_SOURCE"),
        ("missing", 404, "ASSET_NOT_FOUND"),
    ):
        rejected = inbox.client.post(
            BATCH,
            headers=inbox.csrf,
            json={"asset_ids": [editable["id"], other]},
        )
        assert rejected.status_code == expected
        assert rejected.json()["error"]["code"] == code
        assert (inbox.root / editable["relative_path"]).read_bytes() == b"must remain"
        assert original.read_bytes() == b"immutable original"
        assert fts_count(inbox, editable["id"]) == fts_count(inbox, readonly["id"]) == 1


def test_batch_deduplicates_ids_and_removes_every_asset(inbox):
    records = uploaded(
        inbox,
        ("first.txt", b"firstbatchkeyword"),
        ("second.txt", b"secondbatchkeyword"),
    )
    ids = [record["id"] for record in records.values()]
    response = inbox.client.post(BATCH, headers=inbox.csrf, json={"asset_ids": [*ids, ids[0]]})
    assert response.status_code == 200 and response.json() == {"deleted": 2}
    assert not inbox.assets() and not list((inbox.root / "inbox").iterdir())
    for asset_id, term in zip(ids, ("firstbatchkeyword", "secondbatchkeyword"), strict=True):
        assert fts_count(inbox, asset_id) == 0 and inbox.search(term)["total"] == 0
    assert inbox.client.post(BATCH, headers=inbox.csrf, json={"asset_ids": []}).status_code == 422


def test_missing_disk_file_still_clears_index(inbox):
    item = uploaded(inbox, ("missing.txt", b"staleonlykeyword"))["missing.txt"]
    path = inbox.root / item["relative_path"]
    path.unlink()
    response = inbox.client.delete(f"{ASSETS}/{item['id']}", headers=inbox.csrf)
    assert response.status_code == 204 and fts_count(inbox, item["id"]) == 0
    assert inbox.search("staleonlykeyword")["total"] == 0


@pytest.mark.parametrize("symlink_kind", ["leaf", "parent"])
def test_symlink_escape_is_rejected_before_batch_deletion(inbox, tmp_path, symlink_kind):
    outside = tmp_path / "external"
    outside.mkdir()
    original = outside / "link.txt"
    original.write_bytes(b"outside")
    items = uploaded(inbox, ("link.txt", b"replace"), ("keeper.txt", b"keep"))
    link = inbox.root / items["link.txt"]["relative_path"]
    if symlink_kind == "leaf":
        link.unlink()
        link.symlink_to(original)
    else:
        link.parent.rename(inbox.root / "moved")
        link.parent.symlink_to(outside, target_is_directory=True)
    response = inbox.client.post(
        BATCH,
        headers=inbox.csrf,
        json={"asset_ids": [items["keeper.txt"]["id"], items["link.txt"]["id"]]},
    )
    assert response.status_code == 403 and response.json()["error"]["code"] == "DELETE_UNSAFE_PATH"
    assert original.read_bytes() == b"outside"
    keeper = inbox.root / ("moved" if symlink_kind == "parent" else "inbox") / "keeper.txt"
    assert keeper.read_bytes() == b"keep"
    assert all(fts_count(inbox, item["id"]) == 1 for item in items.values())


def test_batch_restores_staged_files_when_db_deletion_fails(inbox, monkeypatch):
    items = uploaded(inbox, ("first.txt", b"first"), ("second.txt", b"second"))

    def fail_to_delete(_conn, _ids):
        raise RuntimeError("Injected test failure")

    monkeypatch.setattr(deletions, "remove_assets", fail_to_delete)
    rejected = inbox.client.post(
        BATCH,
        headers=inbox.csrf,
        json={"asset_ids": [item["id"] for item in items.values()]},
    )
    assert rejected.status_code == 500
    for file, body in (("first.txt", b"first"), ("second.txt", b"second")):
        assert (inbox.root / items[file]["relative_path"]).read_bytes() == body
        assert fts_count(inbox, items[file]["id"]) == 1
    assert not list(inbox.root.rglob("*.part"))


def test_delete_restarts_an_inflight_scan_without_resurrecting_asset(inbox, monkeypatch):
    item = uploaded(inbox, ("raced.txt", b"racedeletionkeyword"))["raced.txt"]
    runner = inbox.client.app.state.runner
    original_read = runner.scanner.read_file
    paused = Event()
    resume = Event()

    def pause_after_read(*args, **kwargs):
        result = original_read(*args, **kwargs)
        paused.set()
        resume.wait(timeout=5)
        return result

    monkeypatch.setattr(runner.scanner, "read_file", pause_after_read)
    response = inbox.client.post(
        f"{API}/sources/{item['source_id']}/scan",
        json={"mode": "full"},
        headers=inbox.csrf,
    )
    assert response.status_code == 202
    job_id = response.json()["id"]
    try:
        assert paused.wait(timeout=5)
        removed = inbox.client.delete(f"{ASSETS}/{item['id']}", headers=inbox.csrf)
        assert removed.status_code == 204
        assert inbox.client.get(f"{API}/jobs/{job_id}").json()["status"] == "pending"
    finally:
        resume.set()
    assert inbox.wait(job_id)["status"] == "completed"
    assert inbox.search("racedeletionkeyword")["total"] == 0
    assert not (inbox.root / item["relative_path"]).exists()
