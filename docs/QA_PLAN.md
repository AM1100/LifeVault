# LifeVault v0.1.0 — QA & Security Test Plan

**Owner:** Deepseek (QA / Independent Reviewer) · **Status:** Phase 0/1 baseline
**Test data:** `/home/yang/LifeVault-Test` (synthetic, read-only) · **Target env:** Debian 12, Docker Compose, i3-8140U / 8 GB

Priority mapping: `P0` data safety → `P1` index/search consistency → `P2` functional/UX/perf → `P3` style/docs.
Every case below must be executed against a real running instance; no mocked assertions are accepted at a phase gate.

---

## 1. Filesystem / Incremental Indexing

| ID | Case | Steps | Expected | Sev |
| --- | --- | --- | --- | --- |
| FS-01 | Add file | Drop new `.txt` in enabled source, trigger incremental scan | New asset appears; `sha256` recorded; job `completed` | P1 |
| FS-02 | Modify file | Edit existing file content + mtime | Old FTS row replaced, no dup row, `updated_at` bumped | P1 |
| FS-03 | Delete file | Remove file, rescan | `missing`/`deleted` state; FTS row purged or flagged; no ghost search hit | P1 |
| FS-04 | Move/rename | `mv` inside same source | Same asset `id` retained, path updated, tags preserved | P1 |
| FS-05 | Duplicate content | Copy file to 2nd path | Two assets, same `sha256`; neither overwrites the other | P2 |
| FS-06 | Empty file (0 B) | Index `.txt`/`.md` of 0 bytes | Indexed with empty body, no crash, no exception in job log | P2 |
| FS-07 | Corrupt PDF | Truncated/renamed `.pdf` | Job continues; asset flagged extraction error; other files still indexed (error isolation) | P1 |
| FS-08 | Oversize file | > configured max size (e.g. 200 MB) | Skipped with explicit `skipped_oversize` reason, no OOM | P1 |
| FS-09 | Unreadable (chmod 000) | Index unreadable file | Permission error captured per-file, scan does not abort | P1 |
| FS-10 | Symlink escape | Symlink inside source → `/etc/passwd` | Rejected by `realpath` containment; never indexed/previewable | **P0** |
| FS-11 | Unauthorized dir | Path outside allowlisted source | Rejected (`403`/`400`), nothing indexed | **P0** |
| FS-12 | Sensitive exclusion | Place `.env`, `id_rsa`, `.kdbx`, `.git/`, `node_modules/` | All skipped; never listed, searched, previewed or downloadable | **P0** |
| FS-13 | Source read-only | Verify source mount is `:ro` | No write attempt succeeds; app never mutates originals | **P0** |
| FS-14 | Rescan idempotency | Run scan twice with no FS change | Zero new/updated/deleted counts on 2nd pass | P1 |

## 2. Search (FTS5 + jieba)

| ID | Query | Expected | Sev |
| --- | --- | --- | --- |
| SR-01 | `极限` (2-char CJK) | Matches fixture docs; snippet + highlight returned | P1 |
| SR-02 | `电机` (2-char CJK) | Matches; CJK segmentation not splitting wrongly | P1 |
| SR-03 | `Python` / `Linux` / `DeepSeek` | ASCII terms match body and filename | P1 |
| SR-04 | `Python 列表` (mixed multi-term) | Both terms matched (AND semantics) or documented OR; result ordering stable | P1 |
| SR-05 | `电机驱动芯片` (4-char CJK) | Substring via bigram/segmentation match | P1 |
| SR-06 | 1-char CJK (`电`) | Fallback path returns results or documented empty w/ hint; no 500 | P2 |
| SR-07 | Long query (>64 chars) | Truncated/validated, HTTP 200 or `422`, never 500 | P2 |
| SR-08 | Special chars `" * ( ) : - + AND OR NEAR` | Escaped per FTS5 syntax; no query parser crash | **P0** (injection surface) |
| SR-09 | Zero results | Empty array + `total=0`, no error state | P2 |
| SR-10 | Filename-only match | File whose name (not body) contains term is found | P1 |
| SR-11 | Body-only match | Term only in body is found | P1 |
| SR-12 | Stale index cleanup | Delete file then search its unique term | No result after rescan | P1 |
| SR-13 | Filters | type / tag / source / date range combinations | Server-side filtering correct, pagination stable | P2 |
| SR-14 | Pagination | page=1,2,...,past-end | No dup/missing rows; past-end returns empty | P2 |

## 3. Security

| ID | Case | Expected | Sev |
| --- | --- | --- | --- |
| SEC-01 | Path traversal `../../etc/passwd`, encoded `%2e%2e%2f`, `..%5c`, null byte `%00` | Rejected before FS access | **P0** |
| SEC-02 | Preview/download of non-allowlisted absolute path | `403`; no body leak | **P0** |
| SEC-03 | All `/api/v1/**` without session | `401` (except `/health`, `/auth/login`) | **P0** |
| SEC-04 | CSRF: state-changing `POST/PUT/DELETE` without/with wrong token | `403`; token required | **P0** |
| SEC-05 | Session cookie flags | `HttpOnly`, `SameSite=Lax`, `Secure` when HTTPS | **P0** |
| SEC-06 | Markdown XSS: `<script>`, `<img onerror=>`, `javascript:` link, `<iframe>` | Rendered inert; no HTML passthrough | **P0** |
| SEC-07 | SQL injection in search/filters/sort/pagination | Parameterized; no error/timing leak | **P0** |
| SEC-08 | Content-Type / download header injection via filename | `Content-Disposition` sanitized (no CRLF) | P1 |
| SEC-09 | Login brute force | Rate limit or lockout documented/enforced | P1 |
| SEC-10 | Error responses | No stack traces, absolute paths, or secrets in 4xx/5xx bodies | P1 |
| SEC-11 | Resource exhaustion | Huge query, `page_size=100000`, 10k-row scan storm → bounded, no OOM | P1 |
| SEC-12 | Sensitive exclusion audit (see FS-12) | Zero leakage via search/preview/download | **P0** |

## 4. UI (Linear design system)

- Dark (default) & Light theme parity via CSS tokens — no hardcoded colors (UI-01/02, P2)
- Sidebar fixed 220–250 px, collapsible, state persists (UI-03, P2)
- Shortcuts: `Ctrl+K` palette, `/` focus search, `Esc` close, `Enter` open, arrow-key nav (UI-04, P2)
- States: empty, loading (skeleton), error/retry for list & search & preview (UI-05, P2)
- Preview: image, PDF, XSS-safe Markdown, TXT, code highlighting (UI-06, P1)
- Responsive 1280 / 1024 / 768 px; no horizontal overflow (UI-07, P3)
- Accessibility: focus ring, `prefers-reduced-motion` honored (UI-08, P3)
- **No fabricated data**: every list/search/preview bound to a real API (UI-09, P0)

## 5. Docker / Debian 12 Deployment

- Compose up on clean Debian 12; containers healthy (DEP-01, P1)
- Non-root runtime user; `:ro` asset mounts verified (DEP-02, **P0**)
- Persistent volumes survive `down`/`up`; DB + data intact (DEP-03, P1)
- No port/DB/config collision with Emanon or host services (DEP-04, **P0**)
- Oracle/VirtualBox-style host restart → job recovery resumes (DEP-05, P1)
- `.env` never baked into image or committed (DEP-06, **P0**)

## 6. Performance (target host)

| ID | Metric | Threshold | Sev |
| --- | --- | --- | --- |
| PERF-01 | Idle container RSS (backend + frontend) | < 300 MB | P2 |
| PERF-02 | Search P95 over 10k-file index | < 300 ms | P2 |
| PERF-03 | Startup → `/health` ready | < 5 s | P2 |
| PERF-04 | Incremental scan of 100 changed files | linear, no full re-hash of unchanged | P2 |
| PERF-05 | Preview first byte (image/PDF) | < 500 ms LAN | P3 |

## 7. Entry / Exit Criteria

**Entry:** contracts (`API.md`, `DATABASE.md`, `SECURITY.md`, `SEARCH.md`, `UI.md`) frozen for the phase; fixture set present in `/home/yang/LifeVault-Test`.

**Exit:** all `P0` executed and green; all `P1` executed with results logged in `docs/QA_REPORT.md`; any open `P0`/`P1` recorded in `docs/BUG_TRACKER.md` and blocking release sign-off. `P2`/`P3` may ship with a written waiver from Gemini in `docs/DECISIONS.md`.
