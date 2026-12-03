from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Config
from app.main import create_app
from tests.conftest import API, PASSWORD, Vault

UPLOAD = f"{API}/assets/upload"


@pytest.fixture
def upload_vault(config, tmp_path):
    # Match a Docker setup that dedicates a subdirectory of the persistent state volume.
    state = tmp_path / "state"
    config = replace(
        config,
        db_path=state / "database.sqlite",
        thumbnail_dir=state / "thumbs",
        data_dir=state,
        upload_dir=state / "uploads",
    )
    with TestClient(create_app(config)) as client:
        login = client.post(f"{API}/auth/login", json={"username": "admin", "password": PASSWORD})
        assert login.status_code == 200, login.text
        headers = {"X-CSRF-Token": login.json()["csrf_token"]}
        yield Vault(client, config.upload_dir, config, headers)


def upload(vault, *items, subdir=None):
    return vault.client.post(
        UPLOAD,
        headers=vault.csrf,
        data={} if subdir is None else {"subdir": subdir},
        files=[("files", (name, contents)) for name, contents in items],
    )


def test_upload_disabled(vault):
    response = upload(vault, ("note.txt", b"data"))
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "UPLOAD_DISABLED"
    assert vault.client.get(f"{API}/settings").json()["upload_enabled"] is False


def test_upload_requires_session_and_csrf(config, upload_vault):
    with TestClient(create_app(config)) as client:
        response = client.post(UPLOAD, files={"files": ("note.txt", b"data")})
        assert response.status_code == 401
    response = upload_vault.client.post(UPLOAD, files={"files": ("note.txt", b"data")})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CSRF_INVALID"
    assert list(upload_vault.root.iterdir()) == []


@pytest.mark.parametrize(
    "filename",
    [".envrc", "id_rsa.pub", "key.pem", "a-secret.md", "line\x7fbreak.txt", ".", "..", ""],
)
def test_upload_rejects_sensitive_or_invalid_filenames(upload_vault, filename):
    response = upload(upload_vault, (filename, b"example"))
    assert response.status_code == 400, response.text
    assert not list(upload_vault.root.iterdir())


@pytest.mark.parametrize(
    "subdir", ["../outside", "..", "two/levels", r"two\levels", "", "a" * 41, "cache"]
)
def test_upload_rejects_invalid_subdirectory(upload_vault, subdir):
    response = upload(upload_vault, ("note.txt", b"example"), subdir=subdir)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "UPLOAD_INVALID_SUBDIR"
    assert not list(upload_vault.root.iterdir())


def test_oversize_upload_leaves_no_partial_files_sources_or_jobs(upload_vault):
    response = upload(
        upload_vault,
        ("small.txt", b"valid but not yet published"),
        ("oversized.txt", b"x" * (upload_vault.config.max_bytes + 1)),
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "UPLOAD_TOO_LARGE"
    assert list(upload_vault.root.rglob("*")) == []
    assert upload_vault.client.get(f"{API}/sources").json()["items"] == []
    assert upload_vault.client.get(f"{API}/jobs").json()["items"] == []


def test_duplicate_uploads_use_exclusive_names_without_overwriting(upload_vault):
    folder = upload_vault.root / "incoming"
    folder.mkdir()
    (folder / "note.txt").write_bytes(b"existing")

    with ThreadPoolExecutor(max_workers=2) as executor:
        requests = [
            executor.submit(upload, upload_vault, ("note.txt", content), subdir="incoming")
            for content in (b"first upload", b"second upload")
        ]
        responses = [request.result() for request in requests]

    assert [response.status_code for response in responses] == [201, 201]
    assert len({response.json()["source_id"] for response in responses}) == 1
    assert {response.json()["uploaded"][0]["filename"] for response in responses} == {
        "note-1.txt",
        "note-2.txt",
    }
    assert (folder / "note.txt").read_bytes() == b"existing"
    for response, original in zip(responses, (b"first upload", b"second upload"), strict=True):
        stored = folder / response.json()["uploaded"][0]["filename"]
        assert stored.read_bytes() == original


def test_multiple_uploads_are_auto_registered_indexed_and_searchable(upload_vault):
    content = "步进电机驱动芯片的温度与功率极限。".encode()
    other = "Python 列表可以保存步骤。".encode()
    response = upload(upload_vault, ("笔记.md", content), ("other.txt", other))
    assert response.status_code == 201, response.text
    receipt = response.json()
    month = datetime.now(UTC).strftime("%Y-%m")
    assert receipt["uploaded"] == [
        {"filename": "笔记.md", "relative_path": f"{month}/笔记.md", "size_bytes": len(content)},
        {"filename": "other.txt", "relative_path": f"{month}/other.txt", "size_bytes": len(other)},
    ]
    job = upload_vault.wait(receipt["job_id"])
    assert (job["status"], job["mode"], job["source_id"]) == (
        "completed",
        "incremental",
        receipt["source_id"],
    )
    source = upload_vault.client.get(f"{API}/sources/{receipt['source_id']}").json()
    assert source["name"] == "Uploads" and source["root_path"] == str(upload_vault.root)
    for keyword, expected in (
        ("电机", "笔记.md"),
        ("极限", "笔记.md"),
        ("Python 列表", "other.txt"),
    ):
        result = upload_vault.search(keyword, source_id=receipt["source_id"])
        assert result["total"] == 1
        assert result["items"][0]["asset"]["filename"] == expected
    settings = upload_vault.client.get(f"{API}/settings").json()
    assert (
        settings["upload_enabled"] is True and str(upload_vault.root) in settings["allowed_roots"]
    )
    state = upload_vault.config.data_dir
    rejected = upload_vault.client.post(
        f"{API}/sources",
        headers=upload_vault.csrf,
        json={"name": "state", "root_path": str(state)},
    )
    assert rejected.status_code == 403


def test_upload_rejects_symlink_output_directory(upload_vault, tmp_path):
    original_dir = tmp_path / "read-only-source"
    original_dir.mkdir()
    original = original_dir / "note.txt"
    original.write_bytes(b"original")
    (upload_vault.root / "linked").symlink_to(original_dir, target_is_directory=True)
    response = upload(upload_vault, ("note.txt", b"example"), subdir="linked")
    assert response.status_code == 400
    assert original.read_bytes() == b"original"
    assert list(original_dir.iterdir()) == [original]


def test_upload_basename_and_symlink_collision_cannot_write_outside(upload_vault, tmp_path):
    original = tmp_path / "original.txt"
    original.write_bytes(b"original")
    target = upload_vault.root / "incoming"
    target.mkdir()
    (target / "note.txt").symlink_to(original)
    response = upload(upload_vault, ("../../../note.txt", b"data"), subdir="incoming")
    assert response.status_code == 201
    assert response.json()["uploaded"][0]["relative_path"] == "incoming/note-1.txt"
    assert (target / "note-1.txt").read_bytes() == b"data" and original.read_bytes() == b"original"


def test_unfinished_multipart_does_not_create_files(upload_vault):
    body = (
        b"--some-boundary\r\n"
        b'Content-Disposition: form-data; name="files"; filename="note.txt"\r\n\r\n'
        b"unfinished"
    )
    response = upload_vault.client.post(
        UPLOAD,
        headers={
            **upload_vault.csrf,
            "Content-Type": "multipart/form-data; boundary=some-boundary",
        },
        content=body,
    )
    assert response.status_code == 400
    assert not list(upload_vault.root.rglob("*"))


def test_upload_batch_rolls_back_publication_if_an_exclusion_rejects_one_file(upload_vault):
    updated = upload_vault.client.patch(
        f"{API}/settings",
        json={"exclude_patterns_global": ["blocked.txt"]},
        headers=upload_vault.csrf,
    )
    assert updated.status_code == 200
    response = upload(
        upload_vault, ("first.txt", b"ok"), ("blocked.txt", b"excluded"), subdir="batch"
    )
    assert response.status_code == 400
    assert not list((upload_vault.root / "batch").iterdir())
    assert upload_vault.client.get(f"{API}/sources").json()["items"] == []


def test_upload_dir_from_environment_resolves_symlinks(monkeypatch, tmp_path):
    upload_root = tmp_path / "uploads"
    upload_root.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(upload_root, target_is_directory=True)
    monkeypatch.setenv("LIFEVAULT_UPLOAD_DIR", str(alias))
    assert Config.from_env().upload_dir == upload_root.resolve()


@pytest.mark.parametrize(
    "relative", ["db", "db/vault.sqlite", "db/vault.sqlite-wal", "thumbnails", "thumbnails/inner"]
)
def test_upload_root_cannot_overlap_sqlite_or_thumbnails(config, tmp_path, relative: str):
    with pytest.raises(ValueError, match="separate from SQLite and thumbnails"):
        replace(config, upload_dir=Path(tmp_path, relative))


def test_upload_at_size_limit_succeeds(upload_vault):
    size = upload_vault.config.max_bytes
    response = upload(upload_vault, ("exact.bin", b"x" * size), subdir="incoming")
    assert response.status_code == 201, response.text
    assert response.json()["uploaded"][0]["size_bytes"] == size


def test_upload_reuses_existing_source_and_respects_disabled_state(upload_vault):
    source = upload_vault.register(name="Personal uploads")
    first = upload(upload_vault, ("existing.txt", b"first"), subdir="inbox")
    assert first.status_code == 201
    assert first.json()["source_id"] == source
    assert upload_vault.client.get(f"{API}/sources/{source}").json()["name"] == "Personal uploads"

    disabled = upload_vault.client.patch(
        f"{API}/sources/{source}",
        headers=upload_vault.csrf,
        json={"enabled": False},
    )
    assert disabled.status_code == 200
    rejected = upload(upload_vault, ("new.txt", b"second"), subdir="inbox")
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "UPLOAD_SOURCE_DISABLED"
    assert sorted(path.name for path in (upload_vault.root / "inbox").iterdir()) == ["existing.txt"]
