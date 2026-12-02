# LifeVault — Independent QA Acceptance Report

**Author:** Deepseek (QA / independent reviewer) · **Date:** 2026-12-03 · **Build:** Phase 4/6, post LV-001…LV-007 fixes
**Suite:** `tests/test_qa_acceptance.py` (black-box HTTP against the real app, real lifespan, real SQLite/FTS5)
**Command:** `cd backend && uv run pytest ../tests/test_qa_acceptance.py -v -s`

---

## 1. Verdict

| Suite | Result |
| --- | --- |
| Independent acceptance (`tests/test_qa_acceptance.py`) | **17 passed, 0 failed** (8.44 s) |
| Backend unit/integration (`backend/tests`) | **36 passed, 0 failed** (11.13 s) |
| **Total** | **53 passed, 0 failed** |

All previously reported P1/P2 defects that were claimed fixed are confirmed fixed against the
real running application, except LV-005 which is accepted as a documented single-worker limitation.
**No new `P0` or `P1` defect was found.** Release recommendation: **APPROVED for Phase 6**, with
the three `P3` notes in §6.

## 2. Security results (all observed)

| Case | Observed | Verdict |
| --- | --- | --- |
| LV-002 headers | `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: strict-origin-when-cross-origin`, `Content-Security-Policy: default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'` | **FIXED** |
| CSRF | `POST /sources` without token → **403**; with forged token → **403**; with real token → **201** | **PASS** |
| Unauthenticated API | `/assets`, `/search`, `/sources`, `/jobs` → **401**; `/health` → 200 | **PASS** |
| Traversal via `root_path` | `../../etc`, `/etc`, `..`, `~/`, `/etc/passwd`, `../vault/../..` → all **4xx**, no path echo | **PASS** |
| Traversal via asset id | `..%2f..%2fetc%2fpasswd`, `....//etc/passwd`, `x%00../../etc/passwd` → all **4xx**, no `root:` in body | **PASS** |
| Symlink escape | `passwd-link.txt → /etc/passwd` **not indexed**; sibling `normal.txt` indexed; `root:x:0:0` → **0 hits** | **PASS** |
| Sensitive exclusion | `.env`, `.env.production`, `id_rsa` **not indexed**; `notes.md` indexed; `hunter2` → 0 hits, `OPENSSH` → 0 hits | **PASS** |
| Deep pagination (LV-004) | `page=1000` → 200; `page=1001` → **422**; `page=1000000` → **422** | **FIXED** |
| FTS syntax hostility (LV-006) | `*():`, `***`, `""""`, `():-+`, `AND OR NEAR`, `%%%` → all **200 with 0 hits**, no 500 | **FIXED** |
| Download header (LV-007) | `attachment; filename="quote_and_slash_ __ report.md"; filename*=UTF-8''quote_and_slash_%20%E6%9E%81%E9%99%90%20report.md` — quotes/backslash/control chars stripped, CRLF-free | **FIXED** |

## 3. Search & index results (11 indexed files: corpus + 2 synthetic)

| Keyword | Hits | Keyword | Hits |
| --- | --- | --- | --- |
| `极限` | **9** | `DeepSeek` | **1** |
| `电机` | **8** | `Python 列表` | **4** |
| `Python` | **5** | `电机驱动芯片` | **1** |
| `Linux` | **1** | `电` (1-char fallback) | **8** (`fallback_used=True`) |

All 7 mandatory keywords return ≥ 1 hit; `DeepSeek` and `电机驱动芯片` correctly resolve to the
synthetic doc `qa-motor-chip-note.md` (terms that exist **only** in that file). Filename-only and
body-only matches both resolve. 1-char CJK takes the documented fallback path and returns 8 hits.

| Index integrity case | Observed |
| --- | --- |
| Delete → rescan (LV-003) | `zebracorn` before delete = **1** → after rescan = **0**; asset gone from listing, sibling `keeper.md` retained | **FIXED** |
| Modify → rescan | `originalword` 1 → **0**; `replacementword` 0 → **1**; no duplicate row | **PASS** |

## 4. Performance (measured on this host, not a CI runner)

| Metric | Measured | Target | Verdict |
| --- | --- | --- | --- |
| RSS at 11 files | **150.3 MB** | < 300 MB | **PASS** |
| RSS at 1 000 files | **153.9 MB** | < 300 MB | **PASS** |
| Search p50 / p95 at 11 files (100 queries) | **2.87 ms / 3.68 ms** (max 5.19 ms) | p95 < 300 ms | **PASS** |
| Search p50 / p95 at 1 000 files (100 queries) | **6.63 ms / 8.03 ms** | p95 < 300 ms | **PASS** |
| Server-reported `took_ms` mean | **0.90 ms** | — | — |
| Full index of 1 000 docs | **2.10 s** | < 120 s | **PASS** |

See `docs/PERFORMANCE_REPORT.md` for the methodology and the caveats.

## 5. Defect status after this run

`FIXED`: LV-001, LV-002, LV-003, LV-004, LV-006, LV-007. `ACCEPTED`: LV-005 (in-process
`LoginLimiter` — single-worker deployment assumption, documented). `OPEN`: LV-008 (docs only).
Each fix is now pinned by an executable test, so a regression fails CI rather than shipping silently.

## 6. Notes / non-blocking

1. `testclient` emits a Starlette deprecation warning (`httpx` → `httpx2`). Harmless today, but pin
   an upgrade before the next FastAPI major.
2. Search latency was measured in-process (TestClient). A real uvicorn + Docker run will add socket
   overhead; the 300 ms budget has ~39× headroom, so this is not a risk.
3. RSS is the **pytest process** RSS (`VmRSS`), which contains the app plus the test harness — a real
   container measurement will read lower, never higher.
