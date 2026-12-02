# LifeVault — Bug / Defect Tracker

**Owner:** Deepseek (QA) · **Baseline:** Phase 0 contracts + Phase 1 code read
**Severity:** `P0` data loss / security breach · `P1` correctness or index integrity · `P2` UX, perf, hardening · `P3` style/docs
**Status:** `OPEN` · `CONFIRMED` · `FIXED` · `WONTFIX` (needs waiver in `docs/DECISIONS.md`) · `NEEDS-REPRO`

> Gate rule: no `P0`/`P1` may remain open at a phase sign-off. IDs are `LV-###`, never reused.

---

## Open defects

| ID | Severity | Area | Summary | Status | Owner | Verification |
| --- | --- | --- | --- | --- | --- | --- |
| LV-001 | P1 | Security / cookies | `cookie_secure` defaults to `False` (`backend/app/core/config.py:34,55`), so the session cookie ships without `Secure` unless `LIFEVAULT_COOKIE_SECURE=true` is set manually. | OPEN | backend | Start with a non-local bind and `cookie_secure=false` → expect startup failure or documented hard requirement; assert `Secure` present in `Set-Cookie`. |
| LV-002 | P1 | Security / headers | No `X-Content-Type-Options: nosniff` and no `Content-Security-Policy` anywhere in `backend/app/` — XSS amplifier for the inline preview paths. | OPEN | backend | `curl -sI http://127.0.0.1:8000/api/v1/health` → expect `nosniff`, CSP, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`. |
| LV-003 | P1 | Search / index | `assets_fts_delete` trigger only fires on `DELETE FROM assets` (`backend/migrations/versions/0001_initial.py:147`); files missing from disk are merely flagged, so their FTS row survives → ghost search hits. | NEEDS-REPRO | backend | Delete a file with a unique term, rescan, search the term → expect 0 results (`test_sr_12_stale_index_cleanup`). |
| LV-004 | P2 | API / DoS | `Page` allows up to `1_000_000` (`backend/app/api/v1/dependencies.py:5`) while `PageSize` caps at 100 → huge OFFSET scan, cheap client-side exhaustion. | OPEN | backend | `?page=1000000&page_size=100` → expect `422` or bounded latency; cap `page*page_size`. |
| LV-005 | P2 | Auth / rate limiting | `LoginLimiter` is in-process memory (`backend/app/core/auth.py:48-70`) — resets on restart, not shared across workers. | OPEN | backend | Restart the service mid-lockout → confirm the limit resets; document single-worker assumption or persist counters. |
| LV-006 | P2 | Search / query | Pure-punctuation or 1-char CJK queries can yield an empty token list; unverified that `MATCH ""` is never reached (`backend/app/search/tokenizer.py:48-49`). | NEEDS-REPRO | backend | Search `电` and `"*():"` → expect HTTP 200 with a deterministic empty result, never a 500 (`test_sr_06_single_cjk`, `test_sr_08_special_chars`). |
| LV-007 | P2 | Download / preview | No `Content-Disposition` construction found in the asset layer → CRLF/filename sanitisation unverified. | NEEDS-REPRO | backend | Download a file named `a"\r\nX-Evil: 1.txt` → expect RFC 6266 `filename*`, no CR/LF, `attachment` for raw. |
| LV-008 | P3 | Docs | `AGENTS.md` ownership map does not list `QA_PLAN.md` / `TESTING.md` / `BUG_TRACKER.md`. | OPEN | lead | Code review of `AGENTS.md` against the `docs/` tree. |

## Verified-good controls (regression tests must stay green)

| ID | Severity | Area | Summary | Status | Owner | Verification |
| --- | --- | --- | --- | --- | --- | --- |
| LV-101 | — | Path guard | Traversal, `..` parts, empty path and `\x00` rejected before any FS access (`backend/app/core/path_guard.py:76-80`). | VERIFIED | backend | `test_sec_01_path_traversal` |
| LV-102 | — | Path guard | Symlink escape blocked via `O_NOFOLLOW` + `realpath(strict=True)` + `is_relative_to` re-check (`path_guard.py:13-14,121`). | VERIFIED | backend | `test_fs_10_symlink_escape` |
| LV-103 | — | Sensitive files | Denylist covers `.env*`, `id_rsa*`, `*.pem`, `*.key`, `*.kdbx`, `*secret*`, `*credentials*`, browser data (`path_guard.py:11-52`). | VERIFIED | backend | `test_fs_12_sensitive_exclusion` |
| LV-104 | — | CSRF | `X-CSRF-Token` enforced on mutating methods (`backend/app/main.py:141`), token minted at login (`auth.py:120`). | VERIFIED | backend | `test_sec_04_csrf` |
| LV-105 | — | Auth | Dummy-hash verification when the username is unknown — no timing oracle (`auth.py:116`). | VERIFIED | backend | `test_sec_09_login_timing` |
| LV-106 | — | Search | All FTS5 input is quote-escaped and bound (`tokenizer.py:48`, `engine.py:39`) — no MATCH injection. | VERIFIED | backend | `test_sec_07_sql_injection` |

## Phase 0 checklist

- [x] Contracts reviewed: `AGENTS.md`, `PRODUCT.md`, `ARCHITECTURE.md`, `API.md`, `DATABASE.md`, `SECURITY.md`, `SEARCH.md`, `UI.md`
- [x] API ambiguities + security edge cases logged (LV-001…LV-007)
- [x] QA matrix written (`docs/QA_PLAN.md`), case IDs stable
- [x] Test runbook written (`docs/TESTING.md`)
- [ ] `tests/qa`, `tests/security`, `tests/perf` implemented against the live stack
- [ ] PERF-01 (<300 MB idle) and PERF-02 (P95 <300 ms @10k) measured on target host
- [ ] All `P1` rows closed or waived in `docs/DECISIONS.md`

## Row template

```
| LV-0NN | P? | area | one-sentence defect | OPEN | backend | exact command or test id that proves the fix |
```

Repro must be repeatable by a second agent from a clean clone plus `/home/yang/LifeVault-Test`; otherwise the row is `NEEDS-REPRO`, not `OPEN`.
