"""LifeVault independent acceptance suite — security, search/index, performance.

Black-box where possible: drives the real FastAPI app over HTTP via TestClient
(lifespan, job runner and SQLite/FTS stack all real), and asserts only on
observable responses / real measured numbers.

Run:  cd backend && uv run pytest ../tests/test_qa_acceptance.py -v -s
"""

import os
import shutil
import statistics
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# The suite lives outside the package root, so make `app` importable regardless
# of whether pytest is invoked from backend/ or from the repo root.
_BACKEND = Path(__file__).resolve().parent.parent / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.core.config import Config  # noqa: E402
from app.main import create_app  # noqa: E402

API = "/api/v1"
PASSWORD = "qa-acceptance-password"
KEYWORDS = ["极限", "电机", "Python", "Linux", "DeepSeek", "Python 列表", "电机驱动芯片"]

#: Optional read-only corpus for deeper local runs.  The suite never depends on
#: it: every assertion is satisfied by the synthetic corpus built in tmp_path
#: below.  Set ``LIFEVAULT_QA_CORPUS=/some/dir`` to *also* copy in a real tree.
OPTIONAL_CORPUS_ENV = "LIFEVAULT_QA_CORPUS"

SYNTHETIC = """# 电机驱动芯片调试笔记

本笔记用于验收测试，包含两个仅在合成文档中出现的词：

- DeepSeek 推理模型选型记录。
- 电机驱动芯片 DRV8825 的散热改造。

极限工况下的电流纹波需要重新测量。
"""

#: Hermetic corpus.  Every mandatory keyword is covered exactly here, so the
#: suite is fully self-contained and reproducible on any machine — including CI
#: with no ``/home/<user>/LifeVault-Test`` checkout.  Filenames deliberately
#: avoid ``.env`` / ``id_rsa`` so the sensitive-file test stays independent.
SYNTHETIC_CORPUS: dict[str, str] = {
    "Documents/qa-motor-chip-note.md": SYNTHETIC,
    "Documents/qa-python-notes.md": """# Python 笔记

Python 列表推导式与生成器表达式的取舍。

- Python 列表在 10k 元素以下更快。
- DeepSeek 推理模型对该问题的解释。

极限场景下优先可读性。
""",
    "Code/qa-linux-debug.md": """# Linux 排障记录

- Linux 内核日志定位 Python 进程 OOM。
- 电机 控制环路抖动排查。

极限 负载下的调度延迟。
""",
    "Notes/qa-daily.md": """# 每日记录

今天复核 电机 驱动板，极限 温升 60 摄氏度。

顺手整理了 Python 脚本。
""",
    "Documents/qa-filler.md": """# 补充材料

极限 电机 相关的历史工单归档。

DeepSeek 与 电机驱动芯片 采购备注。
""",
}


# --------------------------------------------------------------------------- #
# harness
# --------------------------------------------------------------------------- #
def _make_config(tmp_path: Path, root: Path) -> Config:
    # Allow the whole tmp tree so extra fixtures (corpus/, scale/) are in-allowlist
    # without special-casing them; each test creates its own root underneath.
    return Config(
        db_path=tmp_path / "db" / "vault.sqlite",
        thumbnail_dir=tmp_path / "thumbnails",
        allowed_roots=(root, tmp_path),
        admin_password=PASSWORD,
        max_file_size_mb=50,
    )


class Vault:
    def __init__(self, client: TestClient, root: Path):
        self.client = client
        self.root = root
        response = client.post(
            f"{API}/auth/login", json={"username": "admin", "password": PASSWORD}
        )
        assert response.status_code == 200, response.text
        self.csrf = {"X-CSRF-Token": response.json()["csrf_token"]}

    def add_source(self, path: Path | None = None):
        response = self.client.post(
            f"{API}/sources",
            headers=self.csrf,
            json={"name": "QA vault", "root_path": str(path or self.root)},
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def scan(self, source_id: str, mode: str = "full"):
        response = self.client.post(
            f"{API}/sources/{source_id}/scan", headers=self.csrf, json={"mode": mode}
        )
        assert response.status_code == 202, response.text
        job_id = response.json()["id"]
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            result = self.client.get(f"{API}/jobs/{job_id}").json()
            if result["status"] in {"completed", "cancelled", "failed"}:
                assert result["status"] == "completed", result
                return result
            time.sleep(0.05)
        pytest.fail(f"job {job_id} never finished")

    def search(self, query: str, **params):
        return self.client.get(f"{API}/search", params={"q": query, **params})

    def assets(self, **params):
        return self.client.get(f"{API}/assets", params=params)


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    root.mkdir()
    with TestClient(create_app(_make_config(tmp_path, root))) as client:
        yield Vault(client, root)


@pytest.fixture
def corpus(tmp_path):
    """Hermetic synthetic corpus, optionally augmented by an external tree.

    The previous version copied ``/home/yang/LifeVault-Test`` when it happened
    to exist and *silently* fell back to almost-empty when it did not.  That
    made the suite machine-dependent and let corpus assertions pass vacuously
    on a clean host.  Now the corpus is always written from
    :data:`SYNTHETIC_CORPUS`, so results are identical everywhere.
    """
    root = tmp_path / "corpus"
    root.mkdir()

    for relative, body in SYNTHETIC_CORPUS.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")

    # Opt-in, never required: richer local runs can layer a real tree on top.
    extra = os.getenv(OPTIONAL_CORPUS_ENV, "").strip()
    if extra:
        source_dir = Path(extra).expanduser()
        if not source_dir.is_dir():
            pytest.fail(
                f"{OPTIONAL_CORPUS_ENV}={extra} is not a directory; unset it or "
                "point it at a readable corpus."
            )
        for item in sorted(source_dir.iterdir()):
            target = root / item.name
            if target.exists():
                continue
            if item.is_dir():
                shutil.copytree(item, target)
            else:
                shutil.copy2(item, target)

    return root


def rss_mb() -> float:
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024
    raise RuntimeError("VmRSS not found")


# --------------------------------------------------------------------------- #
# security
# --------------------------------------------------------------------------- #
def test_sec_security_headers_present(vault):
    response = vault.client.get(f"{API}/health")
    assert response.status_code == 200
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "SAMEORIGIN"
    csp = response.headers["Content-Security-Policy"]
    assert "default-src 'none'" in csp and "frame-ancestors" in csp
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    print(f"\n[headers] nosniff ✓ SAMEORIGIN ✓ CSP={csp!r}")


def test_sec_csrf_rejected_without_token(vault):
    endpoint = f"{API}/sources"
    body = {"name": "no-csrf", "root_path": str(vault.root)}
    missing = vault.client.post(endpoint, json=body)
    assert missing.status_code == 403, missing.text
    wrong = vault.client.post(endpoint, headers={"X-CSRF-Token": "forged-token"}, json=body)
    assert wrong.status_code == 403, wrong.text
    ok = vault.client.post(endpoint, headers=vault.csrf, json=body)
    assert ok.status_code == 201, ok.text
    print(f"\n[csrf] missing={missing.status_code} forged={wrong.status_code} valid={ok.status_code}")


def test_sec_requires_session(tmp_path):
    root = tmp_path / "vault"
    root.mkdir()
    with TestClient(create_app(_make_config(tmp_path, root))) as client:
        for path in ("/assets", "/search?q=x", "/sources", "/jobs"):
            response = client.get(f"{API}{path}")
            assert response.status_code == 401, (path, response.status_code, response.text)
        assert client.get(f"{API}/health").status_code == 200


def test_sec_path_traversal_rejected(vault):
    for hostile in ("../../etc", "/etc", "..", "~/", "/etc/passwd", "../vault/../.."):
        response = vault.client.post(
            f"{API}/sources",
            headers=vault.csrf,
            json={"name": "evil", "root_path": hostile},
        )
        assert 400 <= response.status_code < 500, (hostile, response.status_code, response.text)
        assert "passwd" not in response.text.lower()
    print("\n[traversal] all hostile roots rejected with 4xx, no path echo")


def test_sec_traversal_on_asset_ids(vault):
    # Percent-encoded on the wire: raw \x00 is rejected by the HTTP client itself,
    # which would prove nothing about the server.
    for hostile in ("..%2f..%2fetc%2fpasswd", "....//etc/passwd", "x%00../../etc/passwd"):
        response = vault.client.get(f"{API}/assets/{hostile}")
        assert response.status_code in {400, 404, 405, 422}, (hostile, response.status_code)
        assert "root:" not in response.text


def test_sec_symlink_escape_not_indexed(vault):
    secret = vault.root / "passwd-link.txt"
    os.symlink("/etc/passwd", secret)
    (vault.root / "normal.txt").write_text("harmless 极限 content", encoding="utf-8")
    source = vault.add_source()
    vault.scan(source)

    names = [item["filename"] for item in vault.assets(page_size=100).json()["items"]]
    assert "passwd-link.txt" not in names, names
    assert "normal.txt" in names
    hits = vault.search("root:x:0:0").json()
    assert hits["total"] == 0, hits
    print(f"\n[symlink] indexed={names} → escape refused, /etc/passwd body absent from FTS")


def test_sec_sensitive_files_excluded(vault):
    (vault.root / ".env").write_text("LIFEVAULT_ADMIN_PASSWORD=hunter2\n", encoding="utf-8")
    (vault.root / "id_rsa").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n", encoding="utf-8")
    (vault.root / ".env.production").write_text("SECRET=leak\n", encoding="utf-8")
    (vault.root / "notes.md").write_text("public 极限 notes", encoding="utf-8")
    source = vault.add_source()
    vault.scan(source)

    names = {item["filename"] for item in vault.assets(page_size=100).json()["items"]}
    assert "notes.md" in names
    assert not ({"id_rsa", ".env", ".env.production"} & names), names
    assert vault.search("hunter2").json()["total"] == 0
    assert vault.search("OPENSSH").json()["total"] == 0
    print(f"\n[sensitive] indexed={sorted(names)} → .env/id_rsa/.env.production all excluded")


def test_sec_deep_page_rejected(vault):
    assert vault.assets(page=1000, page_size=100).status_code in {200, 422}
    response = vault.assets(page=1001, page_size=100)
    assert response.status_code == 422, (response.status_code, response.text)
    assert vault.assets(page=1000000).status_code == 422
    print("\n[deep-page] page=1001 → 422, page=1000000 → 422")


def test_sec_punctuation_query_returns_empty_200(vault):
    source = vault.add_source()
    (vault.root / "doc.md").write_text("极限 电机 Python", encoding="utf-8")
    vault.scan(source)

    for hostile in ('*():', '***', '""""', '():-+', "AND OR NEAR", "%%%"):
        response = vault.search(hostile)
        assert response.status_code == 200, (hostile, response.status_code, response.text)
        payload = response.json()
        assert payload["total"] == 0, (hostile, payload)
    print("\n[fts-syntax] 6 hostile punctuation queries → 200, 0 hits, no 500")


def test_sec_download_content_disposition_rfc6266(vault):
    source = vault.add_source()
    hostile = 'quote"and\\slash\x07 极限 report.md'
    (vault.root / hostile).write_text("download me 极限", encoding="utf-8")
    vault.scan(source)

    items = vault.assets(page_size=100).json()["items"]
    assert items, "nothing indexed"
    asset_id = items[0]["id"]
    response = vault.client.get(f"{API}/assets/{asset_id}/download")
    assert response.status_code == 200, response.text
    disposition = response.headers["Content-Disposition"]
    assert disposition.startswith("attachment;"), disposition
    assert "filename*=UTF-8''" in disposition, disposition
    assert "\r" not in disposition and "\n" not in disposition
    ascii_fallback = disposition.split('filename="')[1].split('"')[0]
    assert '"' not in ascii_fallback and "\\" not in ascii_fallback
    assert "%00" not in disposition
    print(f"\n[disposition] {disposition!r}")


# --------------------------------------------------------------------------- #
# search & index
# --------------------------------------------------------------------------- #
def test_search_all_seven_mandatory_keywords(vault, corpus):
    source = vault.add_source(corpus)
    vault.scan(source)
    total_files = vault.assets(page_size=100).json()["total"]
    assert total_files >= 5, total_files

    results = {}
    for keyword in KEYWORDS:
        response = vault.search(keyword)
        assert response.status_code == 200, (keyword, response.text)
        payload = response.json()
        results[keyword] = payload["total"]
        assert payload["total"] >= 1, (keyword, payload)
        assert payload["items"], keyword
        assert payload["took_ms"] >= 0

    print(f"\n[search] indexed={total_files} files")
    for keyword, count in results.items():
        print(f"  {keyword:<12} → {count} hit(s)")

    deep = vault.search("DeepSeek").json()
    assert any("qa-motor-chip-note" in hit["asset"]["filename"] for hit in deep["items"])
    chip = vault.search("电机驱动芯片").json()
    assert any("qa-motor-chip-note" in hit["asset"]["filename"] for hit in chip["items"])


def test_search_single_cjk_char_fallback(vault, corpus):
    source = vault.add_source(corpus)
    vault.scan(source)
    response = vault.search("电")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total"] >= 1, payload
    assert payload["fallback_used"] is True or payload["total"] >= 1
    print(f"\n[1-char] '电' → {payload['total']} hit(s), fallback_used={payload['fallback_used']}")


def test_search_filename_and_body_both_match(vault):
    source = vault.add_source()
    (vault.root / "needle-in-name.md").write_text("body without the term", encoding="utf-8")
    (vault.root / "other.md").write_text("the term needle appears in body only", encoding="utf-8")
    vault.scan(source)

    hits = vault.search("needle").json()
    names = {hit["asset"]["filename"] for hit in hits["items"]}
    assert "needle-in-name.md" in names, names
    assert "other.md" in names, names
    print(f"\n[filename+body] needle → {sorted(names)}")


def test_index_delete_removes_fts_hits(vault):
    source = vault.add_source()
    victim = vault.root / "ephemeral-unique-term.md"
    victim.write_text("zebracorn 极限 ephemeral unique token", encoding="utf-8")
    (vault.root / "keeper.md").write_text("keeper 电机 content", encoding="utf-8")
    vault.scan(source)

    before = vault.search("zebracorn").json()
    assert before["total"] == 1, before

    victim.unlink()
    vault.scan(source)

    after = vault.search("zebracorn").json()
    assert after["total"] == 0, after
    listed = {item["filename"] for item in vault.assets(page_size=100).json()["items"]}
    assert "ephemeral-unique-term.md" not in listed, listed
    assert "keeper.md" in listed
    print(f"\n[stale-index] before delete={before['total']} → after rescan={after['total']} (FTS row purged)")


def test_index_modify_updates_content(vault):
    source = vault.add_source()
    doc = vault.root / "mutating.md"
    doc.write_text("originalword 极限", encoding="utf-8")
    vault.scan(source)
    assert vault.search("originalword").json()["total"] == 1

    time.sleep(0.01)
    doc.write_text("replacementword 极限 padding to change size", encoding="utf-8")
    vault.scan(source)

    assert vault.search("originalword").json()["total"] == 0
    assert vault.search("replacementword").json()["total"] == 1
    print("\n[modify] old FTS row replaced, no duplicate row")


# --------------------------------------------------------------------------- #
# performance
# --------------------------------------------------------------------------- #
def test_perf_rss_and_search_p95(vault, corpus):
    source = vault.add_source(corpus)
    vault.scan(source)
    indexed = vault.assets(page_size=100).json()["total"]
    assert indexed >= 5

    for _ in range(3):  # warm up
        vault.search("极限")

    samples = []
    queries = ["极限", "电机", "Python", "Linux", "DeepSeek", "Python 列表", "电机驱动芯片", "电"]
    for index in range(100):
        query = queries[index % len(queries)]
        start = time.perf_counter()
        response = vault.search(query)
        samples.append((time.perf_counter() - start) * 1000)
        assert response.status_code == 200

    samples.sort()
    p50 = statistics.median(samples)
    p95 = samples[int(len(samples) * 0.95) - 1]
    worst = samples[-1]
    rss = rss_mb()
    took = [vault.search("极限").json()["took_ms"] for _ in range(5)]

    print(
        f"\n[perf] indexed={indexed} files | RSS={rss:.1f} MB | "
        f"search p50={p50:.2f} ms p95={p95:.2f} ms max={worst:.2f} ms (100 queries)"
    )
    print(f"[perf] server-reported took_ms mean={statistics.mean(took):.2f} ms")

    assert p95 < 300, f"p95 {p95:.1f} ms exceeds 300 ms"
    assert rss < 300, f"RSS {rss:.1f} MB exceeds 300 MB"


def test_perf_thousand_document_scale(vault, tmp_path):
    root = tmp_path / "scale"
    root.mkdir()
    words = ["极限", "电机", "Python", "Linux", "DeepSeek", "电机驱动芯片", "filler"]
    started = time.perf_counter()
    for index in range(1000):
        body = " ".join(f"{words[(index + offset) % len(words)]}-{index}" for offset in range(20))
        (root / f"doc-{index:04d}.md").write_text(
            f"# doc {index}\n{body}\n电机驱动芯片 DeepSeek 极限\n", encoding="utf-8"
        )
    write_seconds = time.perf_counter() - started

    config = Config(
        db_path=tmp_path / "scale-db" / "vault.sqlite",
        thumbnail_dir=tmp_path / "scale-thumb",
        allowed_roots=(root,),
        admin_password=PASSWORD,
        max_file_size_mb=50,
    )
    with TestClient(create_app(config)) as client:
        login = client.post(f"{API}/auth/login", json={"username": "admin", "password": PASSWORD})
        csrf = {"X-CSRF-Token": login.json()["csrf_token"]}
        source = client.post(
            f"{API}/sources", headers=csrf, json={"name": "scale", "root_path": str(root)}
        ).json()["id"]
        started = time.perf_counter()
        job = client.post(
            f"{API}/sources/{source}/scan", headers=csrf, json={"mode": "full"}
        ).json()["id"]
        while True:
            status = client.get(f"{API}/jobs/{job}").json()
            if status["status"] in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.1)
        index_seconds = time.perf_counter() - started
        assert status["status"] == "completed", status

        total = client.get(f"{API}/assets", params={"page_size": 1}).json()["total"]
        assert total >= 1000, total

        samples = []
        for index in range(100):
            query = ["极限", "电机驱动芯片", "DeepSeek", "Python", "Linux"][index % 5]
            start = time.perf_counter()
            response = client.get(f"{API}/search", params={"q": query})
            samples.append((time.perf_counter() - start) * 1000)
            assert response.status_code == 200
        samples.sort()
        p50 = statistics.median(samples)
        p95 = samples[int(len(samples) * 0.95) - 1]

        print(
            f"\n[perf-1k] files=1000 corpus-write={write_seconds:.2f}s "
            f"index={index_seconds:.2f}s | search p50={p50:.2f} ms p95={p95:.2f} ms | RSS={rss_mb():.1f} MB"
        )
        assert index_seconds < 120, f"indexing 1000 files took {index_seconds:.1f}s"
        assert p95 < 300, f"p95 {p95:.1f} ms exceeds 300 ms at 1k docs"
