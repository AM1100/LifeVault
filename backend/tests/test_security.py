import hashlib
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Config
from app.main import create_app
from app.models.tables import sessions, users
from tests.conftest import API, PASSWORD


def test_health_and_authentication(config):
    with TestClient(
        create_app(replace(config, cookie_secure=True)), base_url="https://testserver"
    ) as client:
        health = client.get(f"{API}/health")
        assert health.json() == {"status": "ok", "version": "0.4.1-rc.1", "db": "ok", "fts5": True}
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


@pytest.mark.parametrize(
    ("environment", "override", "host", "secure", "warns"),
    [
        ("production", None, "0.0.0.0", True, False),
        ("production", "false", "0.0.0.0", False, True),
        ("development", "true", "0.0.0.0", True, False),
        ("development", None, "::1", False, False),
    ],
)
def test_secure_cookie_defaults_and_bind_warning(
    config, monkeypatch, caplog, environment, override, host, secure, warns
):
    monkeypatch.setenv("LIFEVAULT_ENV", environment)
    monkeypatch.setenv("LIFEVAULT_HOST", host)
    monkeypatch.delenv("UVICORN_HOST", raising=False)
    monkeypatch.delenv("LIFEVAULT_COOKIE_SECURE", raising=False)
    if override is not None:
        monkeypatch.setenv("LIFEVAULT_COOKIE_SECURE", override)
    settings = Config.from_env()
    assert settings.cookie_secure is secure
    assert settings.bind_host == host
    settings = replace(
        config,
        cookie_secure=settings.cookie_secure,
        bind_host=settings.bind_host,
    )
    with TestClient(create_app(settings), base_url="https://testserver") as client:
        response = client.post(
            f"{API}/auth/login", json={"username": "admin", "password": PASSWORD}
        )
        assert response.status_code == 200
        assert all(
            ("; Secure" in cookie) is secure for cookie in response.headers.get_list("set-cookie")
        )
    assert ("Secure cookies are disabled for a non-loopback bind." in caplog.text) is warns


@pytest.mark.parametrize("args", [("--host", "0.0.0.0"), ("--host=0.0.0.0",)])
def test_uvicorn_cli_host_overrides_configuration(monkeypatch, args):
    import sys

    monkeypatch.setenv("LIFEVAULT_HOST", "127.0.0.1")
    monkeypatch.setattr(sys, "argv", ["/app/.venv/bin/uvicorn", "app.main:app", *args])
    assert Config.from_env().bind_host == "0.0.0.0"


def test_headers_on_cors_errors_and_documentation(config):
    with TestClient(create_app(replace(config, cors_origins=("http://localhost:5173",)))) as client:
        origin = "http://localhost:5173"
        preflight = client.options(
            f"{API}/search",
            headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
        )
        rejected_preflight = client.options(
            f"{API}/search",
            headers={"Origin": "http://example.invalid", "Access-Control-Request-Method": "GET"},
        )
        unauthorized = client.get(f"{API}/search", headers={"Origin": origin})
        assert unauthorized.headers["access-control-allow-origin"] == origin
        for response, expected in (
            (preflight, 200),
            (rejected_preflight, 400),
            (unauthorized, 401),
        ):
            assert response.status_code == expected
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.headers["x-frame-options"] == "SAMEORIGIN"
            assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
            csp = response.headers["content-security-policy"]
            assert "default-src 'none'" in csp and "frame-ancestors 'self'" in csp
        docs = client.get("/docs")
        assert docs.status_code == 200 and docs.headers["x-content-type-options"] == "nosniff"
        assert "content-security-policy" not in docs.headers


def test_startup_rejects_thumbnail_cache_over_an_allowed_root(config):
    root = config.allowed_roots[0]
    source_file = root / ("00000000-0000-0000-0000-000000000001-" + "a" * 64 + ".png")
    source_file.write_bytes(b"original photo")

    with pytest.raises(ValueError, match="thumbnail directory cannot contain"):
        with TestClient(create_app(replace(config, thumbnail_dir=root))):
            pytest.fail("Startup accepted an overlapping thumbnail directory.")

    assert source_file.read_bytes() == b"original photo"
    assert not config.db_path.exists()


def test_sources_must_be_disjoint_from_writable_storage(config, tmp_path):
    from tests.conftest import Vault

    original = config.allowed_roots[0]
    config = replace(config, allowed_roots=(tmp_path,))
    with TestClient(create_app(config)) as client:
        login = client.post(f"{API}/auth/login", json={"username": "admin", "password": PASSWORD})
        csrf = {"X-CSRF-Token": login.json()["csrf_token"]}
        rejected = client.post(
            f"{API}/sources",
            headers=csrf,
            json={"name": "overlaps app", "root_path": str(tmp_path)},
        )
        assert rejected.status_code == 403
        assert rejected.json()["error"]["code"] == "PATH_EXCLUDED"
        Vault(client, original, config, csrf).register()

    original_cache = original / "children"
    original_cache.mkdir()
    source_file = original_cache / ("00000000-0000-0000-0000-000000000001-" + "b" * 64 + ".webp")
    source_file.write_bytes(b"original image")
    with pytest.raises(ValueError, match="writable storage overlaps a registered source"):
        with TestClient(create_app(replace(config, thumbnail_dir=original_cache))):
            pytest.fail("Startup accepted a cache inside an existing source.")
    assert source_file.read_bytes() == b"original image"


def test_fresh_boot_without_admin_password_warns_and_allows_later_bootstrap(config, caplog):
    with TestClient(create_app(replace(config, admin_password=None))) as client:
        assert client.get(f"{API}/health").status_code == 200
        bad = client.post(f"{API}/auth/login", json={"username": "admin", "password": PASSWORD})
        assert bad.status_code == 401
        assert "No admin account exists. Set LIFEVAULT_ADMIN_PASSWORD and restart." in caplog.text
        assert PASSWORD not in caplog.text

    caplog.clear()
    with TestClient(create_app(config)) as client:
        login = client.post(f"{API}/auth/login", json={"username": "admin", "password": PASSWORD})
        assert login.status_code == 200
    with TestClient(create_app(replace(config, admin_password=None))) as client:
        login = client.post(f"{API}/auth/login", json={"username": "admin", "password": PASSWORD})
        assert login.status_code == 200
        assert "No admin account exists." not in caplog.text
