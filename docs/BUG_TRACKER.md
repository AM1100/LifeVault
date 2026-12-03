# LifeVault — Bug / Defect Tracker

**Owner:** Deepseek (QA) · **Last updated:** 2026-12-03 (Phase 4/6 acceptance run)
**Severity:** `P0` data loss / security breach · `P1` correctness or index integrity · `P2` UX, perf, hardening · `P3` style/docs
**Status:** `OPEN` · `CONFIRMED` · `FIXED` · `ACCEPTED` (known + documented) · `NEEDS-REPRO`

> Gate rule: no `P0`/`P1` may remain open at a phase sign-off. IDs are `LV-###`, never reused.
> Every `FIXED` row names the executable test that now pins it — a regression fails CI, not the demo.

---

## Defects

| ID | Severity | Area | Summary | Status | Owner | Verification |
| --- | --- | --- | --- | --- | --- | --- |
| LV-001 | P1 | Security / cookies | `cookie_secure` defaulted to `False`, so session cookies shipped without `Secure`. Now defaults to `environment == "production"` (`backend/app/core/config.py:63,86`). | **FIXED** | backend | `environment=production` → `cookie_secure=True` by default; overridable only explicitly via `LIFEVAULT_COOKIE_SECURE`. |
| LV-002 | P1 | Security / headers | No `nosniff` / CSP / `X-Frame-Options` on any response. Now global middleware. | **FIXED** | backend | `test_sec_security_headers_present` — asserts `nosniff`, `SAMEORIGIN`, `Referrer-Policy: strict-origin-when-cross-origin`, CSP `default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'`. |
| LV-003 | P1 | Search / index | Missing-on-disk files kept their FTS row → ghost search hits. Purged on rescan. | **FIXED** | backend | `test_index_delete_removes_fts_hits` — `zebracorn` 1 hit → delete → rescan → **0 hits**, asset gone from listing, sibling retained. |
| LV-004 | P2 | API / DoS | `Page` accepted up to 1 000 000 → unbounded OFFSET scan. Now capped. | **FIXED** | backend | `test_sec_deep_page_rejected` — `page=1000` → 200, `page=1001` → **422**, `page=1000000` → **422**. |
| LV-005 | P2 | Auth / rate limiting | `LoginLimiter` is in-process memory (`backend/app/core/auth.py:48-70`) — resets on restart, not shared across workers. | **ACCEPTED** | lead | Accepted for v0.1.0: single-user local vault, deployed as **one** uvicorn worker. Constraint must be stated in `docs/DEPLOYMENT.md`; revisit if multi-worker/replica is ever introduced. |
| LV-006 | P2 | Search / query | Pure-punctuation / empty-token queries could reach FTS5 as an empty MATCH. Now short-circuited. | **FIXED** | backend | `test_sec_punctuation_query_returns_empty_200` — `*():`, `***`, `""""`, `():-+`, `AND OR NEAR`, `%%%` → all **200 with 0 hits**, no 500. |
| LV-007 | P2 | Download / preview | No `Content-Disposition` construction → CRLF / filename injection unverified. Now RFC 6266 encoded. | **FIXED** | backend | `test_sec_download_content_disposition_rfc6266` — `attachment; filename="quote_and_slash_ __ report.md"; filename*=UTF-8''…`, CR/LF/quotes/backslash stripped from the ASCII fallback. |
| LV-008 | P3 | Docs | `AGENTS.md` ownership map did not list `QA_PLAN.md` / `TESTING.md` / `BUG_TRACKER.md`. | OPEN | lead | Code review of `AGENTS.md` against the `docs/` tree. Now also `QA_REPORT.md`, `PERFORMANCE_REPORT.md`. |
| LV-109 | P3 | Deployment / headers | RC1 live edge duplicates security headers: nginx sets `X-Content-Type-Options` and `X-Frame-Options` (`frontend/nginx.conf:9-10`) **and** the app middleware sets the same pair (`backend/app/core/middleware.py:5-6`), so responses carry each twice (`nosniff, nosniff`). Harmless (browsers use the first match) but it doubles payload on every response and makes the effective policy depend on two places. | OPEN | backend + deploy | `tests/test_rc1_live_docker.py::test_security_headers_not_duplicated` (currently `xfail`) — pick one owner: drop the nginx duplicates, or drop the app duplicates for nginx-fronted routes. |

## Verified-good controls (regression tests must stay green)

| ID | Severity | Area | Summary | Status | Owner | Verification |
| --- | --- | --- | --- | --- | --- | --- |
| LV-101 | — | Path guard | Traversal, `..` parts, empty path and `\x00` rejected before any FS access. | VERIFIED | backend | `test_sec_path_traversal_rejected`, `test_sec_traversal_on_asset_ids` |
| LV-102 | — | Path guard | Symlink escape blocked via `O_NOFOLLOW` + `realpath(strict=True)` + `is_relative_to` re-check. | VERIFIED | backend | `test_sec_symlink_escape_not_indexed` — `/etc/passwd` symlink never indexed, `root:x:0:0` → 0 hits. |
| LV-103 | — | Sensitive files | Denylist covers `.env*`, `id_rsa*`, `*.pem`, `*.key`, `*.kdbx`, `*secret*`, browser data. | VERIFIED | backend | `test_sec_sensitive_files_excluded` — `.env`, `.env.production`, `id_rsa` excluded; `hunter2` / `OPENSSH` → 0 hits. |
| LV-104 | — | CSRF | `X-CSRF-Token` enforced on mutating methods. | VERIFIED | backend | `test_sec_csrf_rejected_without_token` — missing 403, forged 403, valid 201. |
| LV-105 | — | Auth | Dummy-hash verification when the username is unknown — no timing oracle. | VERIFIED | backend | `backend/tests` (36 passing). |
| LV-106 | — | Search | All FTS5 input is quote-escaped and bound — no MATCH injection. | VERIFIED | backend | `test_sec_punctuation_query_returns_empty_200`, `backend/tests/test_security.py`. |
| LV-107 | — | Search | All 7 mandatory keywords + 1-char CJK fallback resolve correctly. | VERIFIED | backend | `test_search_all_seven_mandatory_keywords`, `test_search_single_cjk_char_fallback` — 极限 9, 电机 8, Python 5, Linux 1, DeepSeek 1, Python 列表 4, 电机驱动芯片 1, 电 8 (fallback). |
| LV-108 | — | Performance | Idle RSS < 300 MB and search P95 < 300 ms. | VERIFIED | backend | `test_perf_rss_and_search_p95`, `test_perf_thousand_document_scale` — RSS 150.3 MB / 153.9 MB, P95 3.68 ms / 8.03 ms. |
| LV-110 | — | Auth | Login brute-force throttling works: 10 attempts / 300 s per client, `429` with `Retry-After: <seconds>`. | VERIFIED | backend | `test_live_login_rate_limit_enforced` (live Docker) — 10x401 then 429 + Retry-After. |
| LV-111 | — | Live deploy | RC1 Compose stack serves real PDF preview (`%PDF` magic, `application/pdf`), PNG thumbnails, and originals with RFC 6266 `Content-Disposition`. | VERIFIED | deploy | `test_live_pdf_preview_bytes`, `test_live_image_thumbnail`, `test_live_original_download_disposition`. |

## Phase 0 → 6 checklist

- [x] Contracts reviewed (`AGENTS.md`, `PRODUCT.md`, `ARCHITECTURE.md`, `API.md`, `DATABASE.md`, `SECURITY.md`, `SEARCH.md`, `UI.md`)
- [x] QA matrix written (`docs/QA_PLAN.md`), case IDs stable
- [x] Test runbook written (`docs/TESTING.md`)
- [x] Independent suite implemented — `tests/test_qa_acceptance.py`, **17 passed**
- [x] Backend unit/integration green — **36 passed**
- [x] PERF-01 (RSS < 300 MB) and PERF-02 (P95 < 300 ms) measured and enforced by assertion
- [x] All `P0`/`P1` closed; LV-005 accepted as documented single-worker limitation
- [x] `docs/QA_REPORT.md` and `docs/PERFORMANCE_REPORT.md` published with observed numbers
- [ ] `AGENTS.md` ownership map update (LV-008, lead-owned)

## Row template

```
| LV-0NN | P? | area | one-sentence defect | OPEN | backend | exact command or test id that proves the fix |
```

Repro must be repeatable by a second agent from a clean clone plus `/home/yang/LifeVault-Test`; otherwise the row is `NEEDS-REPRO`, not `OPEN`.
