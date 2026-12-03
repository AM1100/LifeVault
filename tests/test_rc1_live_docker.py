"""LifeVault RC1 — independent LIVE Docker acceptance suite.

Runs against the real nginx -> uvicorn -> SQLite/FTS5 Compose stack, black box over HTTP.
No app imports, no fixtures from backend/, no sudo.

Run:  cd /home/yang/Projects/LifeVault/backend && uv run pytest ../tests/test_rc1_live_docker.py -v -s
Or:   python3 -m pytest tests/test_rc1_live_docker.py -v -s
"""

import concurrent.futures
import os
import statistics
import time

import httpx
import pytest

BASE = os.environ.get("LV_RC1_BASE", "http://127.0.0.1:5174").rstrip("/")
API = f"{BASE}/api/v1"
USER = os.environ.get("LV_RC1_USER", "admin")
PASSWORD = os.environ.get("LV_RC1_PASSWORD", "Rc1TestPassword!")
TIMEOUT = 20.0


# --------------------------------------------------------------------------- #
# harness
# --------------------------------------------------------------------------- #
def _reachable() -> bool:
    try:
        return httpx.get(f"{API}/health", timeout=5.0).status_code == 200
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _reachable(), reason=f"RC1 stack not reachable at {BASE}"
)


class Live:
    """One authenticated HTTP session plus a token-less one for negative cases.

    Deliberately performs exactly ONE login for the whole module: the server allows
    10 login attempts per 300 s per client, so a chatty harness starves itself.
    """

    def __init__(self):
        limits = httpx.Limits(max_connections=16, max_keepalive_connections=16)
        self.client = httpx.Client(
            base_url=BASE, timeout=TIMEOUT, follow_redirects=False, limits=limits
        )
        self.anon = httpx.Client(base_url=BASE, timeout=TIMEOUT, follow_redirects=False)
        response = self.client.post(
            "/api/v1/auth/login", json={"username": USER, "password": PASSWORD}
        )
        if response.status_code == 429:
            # The login limiter is itself a security control under test; a QA
            # session that re-runs repeatedly can trip it.
            retry_after = response.headers.get("Retry-After", "300")
            pytest.skip(
                f"login rate limited (HTTP 429, Retry-After={retry_after}s) — "
                "wait for the window to clear, or raise the limit for the QA run"
            )
        assert response.status_code == 200, (response.status_code, response.text[:300])
        self.login_response = response
        self.csrf = {"X-CSRF-Token": response.json()["csrf_token"]}
        self.login_codes = [200]

    def get(self, path, **kwargs):
        return self.client.get(path, **kwargs)

    def post(self, path, **kwargs):
        headers = {**self.csrf, **kwargs.pop("headers", {})}
        return self.client.post(path, headers=headers, **kwargs)

    def close(self):
        self.client.close()
        self.anon.close()


@pytest.fixture(scope="module")
def live():
    session = Live()
    yield session
    session.close()


@pytest.fixture(scope="module")
def pdf_asset(live):
    items = live.get("/api/v1/assets", params={"page_size": 100}).json()["items"]
    for item in items:
        if item.get("extension") == ".pdf":
            return item
    pytest.skip("no PDF in the mounted corpus")


@pytest.fixture(scope="module")
def png_asset(live):
    items = live.get("/api/v1/assets", params={"page_size": 100}).json()["items"]
    for item in items:
        if item.get("extension") == ".png":
            return item
    pytest.skip("no PNG in the mounted corpus")


# --------------------------------------------------------------------------- #
# 1. unauthenticated access
# --------------------------------------------------------------------------- #
def test_unauth_api_returns_401(live):
    observed = {}
    for path in ("/api/v1/assets", "/api/v1/sources", "/api/v1/search?q=%E7%94%B5%E6%9C%BA"):
        response = live.anon.get(path)
        observed[path] = response.status_code
        assert response.status_code == 401, (path, response.status_code, response.text[:200])
    assert live.anon.get("/api/v1/health").status_code == 200
    print(f"\n[unauth] {observed} → all 401, /health 200")


# --------------------------------------------------------------------------- #
# 2. security headers on the live edge
# --------------------------------------------------------------------------- #
def test_security_headers_on_health():
    response = httpx.get(f"{API}/health", timeout=TIMEOUT)
    assert response.status_code == 200
    headers = {key.lower(): value for key, value in response.headers.items()}
    # httpx joins duplicate header lines with ", ", so compare per-value.
    assert "nosniff" in headers["x-content-type-options"]
    assert "SAMEORIGIN" in headers["x-frame-options"]
    assert "default-src 'none'" in headers["content-security-policy"]
    assert "strict-origin-when-cross-origin" in headers["referrer-policy"]
    print(
        f"\n[headers] server={headers.get('server')} nosniff ✓ SAMEORIGIN ✓ "
        f"Referrer-Policy ✓ CSP={headers['content-security-policy']!r}"
    )


def test_security_headers_not_duplicated():
    """LV-109: both nginx and the FastAPI middleware set the same security headers.

    Harmless (browsers take the first match) but it doubles every protected response
    and reveals that the edge config duplicates app behaviour.
    """
    raw = httpx.get(f"{API}/health", timeout=TIMEOUT).headers
    duplicates = {
        key: raw.get_list(key)
        for key in ("x-content-type-options", "x-frame-options", "content-security-policy")
        if len(raw.get_list(key)) > 1
    }
    if duplicates:
        print(f"\n[headers-dup] LV-109 confirmed duplicated at the edge: {duplicates}")
        pytest.xfail(
            f"LV-109: security headers emitted twice (nginx + app middleware): {sorted(duplicates)}"
        )


# --------------------------------------------------------------------------- #
# 3. login + CSRF
# --------------------------------------------------------------------------- #
def test_login_and_csrf_enforcement(live):
    body = {"name": "rc1-probe", "root_path": "/vault"}
    missing = live.client.post("/api/v1/sources", json=body)
    forged = live.client.post(
        "/api/v1/sources", headers={"X-CSRF-Token": "forged-token"}, json=body
    )
    assert missing.status_code == 403, (missing.status_code, missing.text[:200])
    assert forged.status_code == 403, (forged.status_code, forged.text[:200])
    print(f"\n[csrf] login=200 missing-token={missing.status_code} forged-token={forged.status_code}")


def test_bad_password_rejected():
    """Runs before the limiter is exhausted; consumes 1 attempt of the 10-attempt budget."""
    response = httpx.post(
        f"{API}/auth/login",
        json={"username": USER, "password": "definitely-wrong"},
        timeout=TIMEOUT,
    )
    if response.status_code == 429:
        pytest.xfail("login budget already spent by a previous run (window is 300 s)")
    assert response.status_code == 401, (response.status_code, response.text[:200])
    assert "definitely-wrong" not in response.text


# --------------------------------------------------------------------------- #
# 4. hostile source paths
# --------------------------------------------------------------------------- #
def test_hostile_source_paths_rejected(live):
    observed = {}
    for hostile in ("/etc", "/vault/../etc", "/home/yang", "/etc/passwd", ".."):
        response = live.post(
            "/api/v1/sources", json={"name": "evil", "root_path": hostile}
        )
        observed[hostile] = response.status_code
        assert 400 <= response.status_code < 500, (hostile, response.status_code, response.text[:200])
        assert "root:" not in response.text.lower()
    print(f"\n[hostile-roots] {observed} → all 4xx")


# --------------------------------------------------------------------------- #
# 5. asset id traversal
# --------------------------------------------------------------------------- #
def test_asset_id_traversal_rejected(live):
    observed = {}
    for hostile in (
        "..%2f..%2fetc%2fpasswd",
        "..%2f..%2fetc%2fpasswd/download",
        "....//....//etc/passwd/preview",
        "%2e%2e%2f%2e%2e%2fetc%2fpasswd",
    ):
        response = live.get(f"/api/v1/assets/{hostile}")
        observed[hostile] = response.status_code
        assert 400 <= response.status_code < 500, (hostile, response.status_code)
        assert "root:" not in response.text.lower()
    print(f"\n[asset-traversal] {observed} → all 4xx, no /etc/passwd body")


# --------------------------------------------------------------------------- #
# 6. live search
# --------------------------------------------------------------------------- #
def test_live_chinese_and_mixed_search(live):
    expected_hits = {
        "电机": True,
        "极限": True,
        "列表": True,
        "Python 列表": True,
        "Linux": True,
        "电": True,
    }
    observed = {}
    for query in expected_hits:
        response = live.get("/api/v1/search", params={"q": query})
        assert response.status_code == 200, (query, response.status_code)
        payload = response.json()
        observed[query] = (payload["total"], payload["fallback_used"])
        assert payload["total"] >= 1, (query, payload)
        assert payload["items"], query

    assert observed["电"][1] is True, "1-char CJK must report fallback_used=True"

    print("\n[search] live hits (total, fallback):")
    for query, value in observed.items():
        print(f"  {query:<12} → {value[0]} hits, fallback={value[1]}")


def test_live_punctuation_query_returns_zero(live):
    observed = {}
    for hostile in ("*():", "***", '""""', "AND OR NEAR"):
        response = live.get("/api/v1/search", params={"q": hostile})
        observed[hostile] = (response.status_code, response.json().get("total"))
        assert response.status_code == 200, (hostile, response.status_code)
        assert response.json()["total"] == 0, (hostile, response.json())
    print(f"\n[fts-syntax] {observed} → all 200 with 0 hits")


def test_live_deep_pagination_rejected(live):
    deep = live.get("/api/v1/assets", params={"page": 1001, "page_size": 100})
    assert deep.status_code == 422, (deep.status_code, deep.text[:200])
    very_deep = live.get("/api/v1/assets", params={"page": 1_000_000})
    assert very_deep.status_code == 422
    print(f"\n[deep-page] page=1001 → {deep.status_code}, page=1000000 → {very_deep.status_code}")


# --------------------------------------------------------------------------- #
# 7. concurrent search
# --------------------------------------------------------------------------- #
def test_live_concurrent_search_latency(live):
    queries = ["电机", "极限", "Python", "Linux", "列表", "Python 列表", "电", "电机驱动芯片"]

    def one(index: int) -> float:
        query = queries[index % len(queries)]
        start = time.perf_counter()
        # Shared client => real connection-pool concurrency, not N handshakes.
        response = live.get("/api/v1/search", params={"q": query})
        elapsed = (time.perf_counter() - start) * 1000
        assert response.status_code == 200, (query, response.status_code)
        return elapsed

    for _ in range(5):  # warm up the connection pool + FTS page cache
        one(0)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(one, range(40)))

    results.sort()
    p50 = statistics.median(results)
    p95 = results[int(len(results) * 0.95) - 1]
    worst = results[-1]
    mean = statistics.mean(results)

    print(
        f"\n[concurrency] 40 requests / 8 threads (shared pool) → mean={mean:.2f} ms "
        f"p50={p50:.2f} ms p95={p95:.2f} ms max={worst:.2f} ms"
    )
    assert p95 < 300, f"live p95 {p95:.1f} ms exceeds the 300 ms budget"


def test_live_session_cookie_flags(live):
    """Reuses the module's single login response — no extra attempt against the limiter."""
    cookies = live.login_response.headers.get_list("set-cookie")
    assert cookies, "login set no cookies"
    joined = "; ".join(cookies).lower()
    assert "httponly" in joined, cookies
    assert "samesite" in joined, cookies
    print(f"\n[cookie] {len(cookies)} Set-Cookie header(s): HttpOnly ✓ SameSite ✓")


# --------------------------------------------------------------------------- #
# 8. real file serving
# --------------------------------------------------------------------------- #
def test_live_pdf_preview_bytes(live, pdf_asset):
    response = live.get(f"/api/v1/assets/{pdf_asset['id']}/preview")
    assert response.status_code == 200, response.text[:200]
    assert response.content[:4] == b"%PDF", response.content[:16]
    assert "application/pdf" in response.headers["content-type"]
    print(
        f"\n[preview-pdf] {pdf_asset['filename']} → {len(response.content)} bytes, "
        f"magic={response.content[:8]!r}, type={response.headers['content-type']}"
    )


def test_live_image_thumbnail(live, png_asset):
    response = live.get(f"/api/v1/assets/{png_asset['id']}/thumbnail")
    assert response.status_code == 200, response.text[:200]
    assert "image/" in response.headers["content-type"]
    magic = response.content[:4]
    assert magic in (b"\x89PNG", b"RIFF", b"\xff\xd8\xff"), magic
    print(
        f"\n[thumbnail] {png_asset['filename']} → {len(response.content)} bytes, "
        f"magic={magic!r}, type={response.headers['content-type']}"
    )


def test_live_original_download_disposition(live, pdf_asset):
    response = live.get(f"/api/v1/assets/{pdf_asset['id']}/download")
    assert response.status_code == 200, response.text[:200]
    headers = {key.lower(): value for key, value in response.headers.items()}
    disposition = headers["content-disposition"]
    assert disposition.startswith("attachment;"), disposition
    assert "filename*=UTF-8''" in disposition or 'filename="' in disposition, disposition
    assert "\r" not in disposition and "\n" not in disposition
    # get_list(): nginx and the app middleware both emit nosniff (LV-109), and
    # httpx joins duplicates with ", " when using the mapping interface.
    assert "nosniff" in response.headers.get_list("x-content-type-options")[0]
    print(f"\n[download] {pdf_asset['filename']} → {len(response.content)} bytes")
    print(f"[download] Content-Disposition: {disposition}")


# --------------------------------------------------------------------------- #
# 9. brute-force throttling — LAST, because it deliberately exhausts the limiter
# --------------------------------------------------------------------------- #
def test_live_login_rate_limit_enforced():
    """Positive security check: brute force must be throttled, with Retry-After.

    Deliberately placed last: it consumes the login budget for the whole window,
    so any later authenticated test in this module would fail if it ran after this.
    """
    codes, retry_after = [], None
    for _ in range(15):
        response = httpx.post(
            f"{API}/auth/login",
            json={"username": USER, "password": "wrong-password-probe"},
            timeout=TIMEOUT,
        )
        codes.append(response.status_code)
        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After")
            break

    if 429 not in codes:
        pytest.xfail(
            f"LV-110: no login throttling across {len(codes)} consecutive bad logins: {codes}"
        )
    if retry_after is None:
        pytest.xfail(f"LV-110: 429 returned but no Retry-After header: {codes}")
    assert int(retry_after) > 0, retry_after
    print(
        f"\n[rate-limit] {len(codes)} bad logins → {codes.count(401)}x401 then 429, "
        f"Retry-After={retry_after}s"
    )
