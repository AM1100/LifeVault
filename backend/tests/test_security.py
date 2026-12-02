import hashlib
from dataclasses import replace

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import create_app
from app.models.tables import sessions, users
from tests.conftest import API, PASSWORD


def test_health_and_authentication(config):
    with TestClient(
        create_app(replace(config, cookie_secure=True)), base_url="https://testserver"
    ) as client:
        health = client.get(f"{API}/health")
        assert health.json() == {"status": "ok", "version": "0.1.0", "db": "ok", "fts5": True}
        assert health.headers["x-content-type-options"] == "nosniff"
        assert health.headers["x-frame-options"] == "SAMEORIGIN"
        assert health.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        for path in (
            "/stats",
            "/sources",
            "/assets",
            "/search?q=x",
            "/tags",
            "/jobs",
            "/settings",
            "/auth/me",
            "/openapi.json",
        ):
            assert client.get(f"{API}{path}").status_code == 401
        assert client.post(f"{API}/sources", json={}).status_code == 401
        response = client.post(
            f"{API}/auth/login", json={"username": "admin", "password": PASSWORD}
        )
        assert response.status_code == 200
        session_cookie, csrf_cookie = response.headers.get_list("set-cookie")
        assert all(value in session_cookie for value in ("HttpOnly", "Secure", "SameSite=lax"))
        assert "HttpOnly" not in csrf_cookie and "Secure" in csrf_cookie
        assert response.headers["cache-control"] == "no-store"
        assert client.get(f"{API}/auth/me").json() == response.json()
        assert "/api/v1/search" in client.get(f"{API}/openapi.json").json()["paths"]
        with client.app.state.db.read() as conn:
            digest = conn.scalar(select(sessions.c.id))
            assert digest == hashlib.sha256(client.cookies["lv_session"].encode()).hexdigest()
            encoded = conn.scalar(select(users.c.password_hash))
            algorithm, rounds, salt, _ = encoded.split("$")
            assert (
                algorithm == "pbkdf2_sha256"
                and int(rounds) >= 390_000
                and len(bytes.fromhex(salt)) == 16
            )


def test_csrf_logout_and_password_rotation(vault):
    client = vault.client
    for path, method, body in (
        ("/auth/logout", "post", None),
        ("/sources", "post", {}),
        ("/assets/asset/tags", "put", {}),
        ("/settings", "patch", {}),
        ("/sources/source", "delete", None),
    ):
        assert client.request(method, f"{API}{path}", json=body).status_code == 403
    assert (
        client.patch(f"{API}/settings", headers={"X-CSRF-Token": "wrong"}, json={}).json()["error"][
            "code"
        ]
        == "CSRF_INVALID"
    )
    token = client.cookies["lv_session"]
    changed = client.post(
        f"{API}/auth/password",
        headers=vault.csrf,
        json={
            "current_password": PASSWORD,
            "new_password": "test-replacement-pass",
        },
    )
    assert changed.status_code == 204
    assert (
        client.get(f"{API}/auth/me", headers={"Cookie": f"lv_session={token}"}).status_code == 401
    )
    assert (
        client.post(
            f"{API}/auth/login", json={"username": "admin", "password": PASSWORD}
        ).status_code
        == 401
    )
    login = client.post(
        f"{API}/auth/login", json={"username": "admin", "password": "test-replacement-pass"}
    )
    assert login.status_code == 200
    assert (
        client.post(
            f"{API}/auth/logout", headers={"X-CSRF-Token": login.json()["csrf_token"]}
        ).status_code
        == 204
    )
    assert client.get(f"{API}/auth/me").status_code == 401


def test_login_rate_limiting_and_redaction(config):
    with TestClient(create_app(config)) as client:
        credentials = {"username": "admin", "password": "discard-this-value"}
        malformed = client.post(f"{API}/auth/login", json={**credentials, "extra": "private-body"})
        assert malformed.status_code == 422 and "private-body" not in malformed.text
        for _ in range(10):
            failure = client.post(f"{API}/auth/login", json=credentials)
            assert failure.status_code == 401 and credentials["password"] not in failure.text
        limited = client.post(f"{API}/auth/login", json=credentials)
        assert limited.status_code == 429 and int(limited.headers["retry-after"]) > 0


def test_registration_rejects_outside_paths(vault, tmp_path):
    outside = tmp_path / "private"
    outside.mkdir()
    alias = vault.root / "remote"
    alias.symlink_to(outside, target_is_directory=True)
    similar_prefix = tmp_path / "vault-sibling"
    similar_prefix.mkdir()
    for raw, code in (
        (str(outside), 403),
        (str(alias), 403),
        (str(similar_prefix), 403),
        (f"{vault.root}/../private", 400),
        ("vault", 400),
        (f"{vault.root}/no\0", 400),
    ):
        response = vault.client.post(
            f"{API}/sources",
            headers=vault.csrf,
            json={"root_path": raw, "name": "Bad source"},
        )
        assert response.status_code == code, response.text
        assert "error" in response.json()


def test_sensitive_exclusions_and_live_symlink_revalidation(vault, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    personal = outside / "outside.pdf"
    personal.write_bytes(b"private outsider")
    paths = (
        ".env",
        ".env.production",
        ".ssh/work.txt",
        "id_ed25519",
        ".git/config.txt",
        "credentials.txt",
        "db.kdbx",
        ".config/chromium/data.txt",
        "some/token.json",
        "secrets.txt",
        "node_modules/code.js",
        "cache/story.txt",
        "private.pem",
    )
    for name in paths:
        path = vault.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("secret material")
    (vault.root / "alias.txt").symlink_to(vault.root / ".env")
    (vault.root / "escape.txt").symlink_to(personal)
    (vault.root / "external").symlink_to(outside, target_is_directory=True)
    (vault.root / "included.txt").write_text("public material")
    safe_pdf = vault.root / "visible.pdf"
    safe_pdf.write_bytes(b"malformed but indexed as failed")
    source_id = vault.register()
    vault.scan(source_id)
    visible = {asset["filename"]: asset["id"] for asset in vault.assets()}
    assert set(visible) == {"visible.pdf", "included.txt"}
    assert vault.search("secret")["total"] == 0
    asset_id = visible["visible.pdf"]
    assert vault.client.get(f"{API}/assets/{asset_id}/download").content == safe_pdf.read_bytes()
    safe_pdf.unlink()
    safe_pdf.symlink_to(personal)
    for route in ("preview", "download", "content"):
        response = vault.client.get(f"{API}/assets/{asset_id}/{route}")
        assert response.status_code == 403 and b"private outsider" not in response.content
    assert personal.read_bytes() == b"private outsider"


def test_registry_root_replacement_is_refused(vault, tmp_path):
    original = vault.root / "item.txt"
    original.write_text("original bytes")
    source = vault.register()
    vault.scan(source)
    asset = vault.assets()[0]["id"]
    vault.root.rename(tmp_path / "old-vault")
    vault.root.symlink_to(tmp_path / "old-vault", target_is_directory=True)
    assert vault.client.get(f"{API}/assets/{asset}/download").status_code == 403
