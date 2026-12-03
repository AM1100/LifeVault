# LifeVault v0.1.0 RC1 — Final Release Acceptance Report

- **Acceptance Date:** 2026-12-03
- **Release Candidate:** `LifeVault v0.1.0 RC1` (Branch `main`)
- **Test Host Hardware:** CachyOS Linux (`7.3.6-3-cachyos`, `x86_64`), AMD Ryzen 7 7840H (8C/16T), 14 GiB RAM, 473 GB NVMe SSD, Docker Engine `29.10.1` + Compose `5.8.1`
- **Target Production Hardware:** Debian 12 Bookworm, Intel Core i3-8140U (2C/4T), 8 GB RAM, 128 GB SSD, Docker Compose
- **Test Dataset:** `/home/yang/LifeVault-Test` (10 synthetic non-sensitive files: 3 documents incl. PDF/MD/TXT, 1 PNG image, 3 notes, 3 code files) + 1,000-doc synthetic benchmark fixture in isolated temp storage
- **Host Service Isolation:** Verified zero modification or interference with Emanon or existing host services.

---

## 1. Acceptance Matrix (Strict Status Classification)

| Stage | Verification Item | Classification | Evidence / Observed Result |
| --- | --- | --- | --- |
| 1 | Git `main` branch & 5-commit history audit | **已实际通过** | Clean `main` tree, 5 atomic commits from `2128852` to `826fd1c`, zero leaked secrets/DBs |
| 1 | Alembic `0001_initial.py` vs SQLAlchemy ORM reflection | **已实际通过** | Exact match: **10 core tables** (68 cols, 7 CASCADE FKs, 4 UNIQUE, 5 indexes) + `assets_fts` (5 FTS5 shadow tables + `assets_fts_delete` trigger) + `alembic_version`; `alembic check` → `No new upgrade operations detected` |
| 1 | Core table count & `DATABASE.md` alignment | **已实际通过** | Corrected earlier verbal "9 tables" typo; `docs/DATABASE.md` and `README.md` accurately document 10 core tables + `assets_fts` |
| 1 | `README.md` & `.env.example` first-run usability | **已实际通过** | Updated with explicit Docker (`LIFEVAULT_HOST_ASSETS_DIR`, `LIFEVAULT_ADMIN_PASSWORD`) and Fish/Bash local `env` commands |
| 2 | Docker daemon startup & port conflict check | **已实际通过** | Docker `29.10.1` started via authorized `sudo` skill; RC1 stack deployed on free port `5174` (zero conflict with Emanon or `:5173`) |
| 2 | Multi-stage Docker image builds (`backend` & `frontend`) | **已实际通过** | `python:3.12-slim-bookworm` + `node:22-slim` → `nginxinc/nginx-unprivileged:1.27-alpine` built cleanly |
| 2 | Container healthchecks & Nginx ↔ FastAPI proxy | **已实际通过** | Both `lifevault-backend` and `lifevault-frontend` reached `healthy`; `http://127.0.0.1:5174/` and `/api/v1/health` (`fts5: true`) returned 200 |
| 2 | First-time admin init, login, scan, search, preview, download | **已实际通过** | Admin initialized on first boot; `/vault` scanned 10/10 files in `1.34s`; Chinese 2-char/mixed/1-char search, PDF preview, WebP thumbnail, and download all verified live |
| 2 | Container restart persistence (`docker compose restart`) | **已实际通过** | After restart: `total_assets=10`, search `'电机'` = 7 hits, zero data loss |
| 3 | Original files read-only (`:ro` mount + SHA-256/mtime) | **已实际通过** | `touch /vault/.ro_test` inside container → `Read-only file system`; all 10 originals unchanged by SHA-256 & mtime |
| 3 | Non-root container execution | **已实际通过** | `lifevault-backend`: `uid=1000(lifevault)`, `lifevault-frontend`: `uid=101(nginx)` |
| 3 | Path traversal, symlink escape, CSRF, rate-limit, sensitive exclusions | **已实际通过** | Independently verified via `tests/test_rc1_live_docker.py` + `tests/test_qa_acceptance.py` (all hostile roots/traversals 4xx, CSRF 403, login rate-limit 429 after 8 bad attempts, `.env`/`id_rsa` excluded) |
| 3 | SQLite online backup & integrity check inside container | **已实际通过** | `sqlite3.Connection.backup()` inside `lifevault-backend` → `PRAGMA integrity_check = ok`, `assets = 10` |
| 3 | Interrupted job recovery & FTS consistency | **已实际通过** | Verified in `backend/tests/` (`test_recovery_of_interrupted_job`, `test_incremental_add_modify_move_delete_and_fts_consistency`) |
| 3 | Container log secret redaction | **已实际通过** | `docker logs lifevault-backend` scanned: 0 occurrences of admin password, secret key, or `lv_session` |
| 3 | Duplicate edge security headers (`LV-109`, P3) | **已实际通过** | Caught by DeepSeek live Docker test (`XFAIL`); fixed in `frontend/nginx.conf` so `/api/` returns single authoritative headers |
| 4 | Real Docker container memory (idle & post-index) | **已实际通过** | Idle: backend `59.58 MiB` + frontend `12.86 MiB` (`72.44 MiB` total). Post-index (`jieba` loaded): backend `196.7 MiB` + frontend `13.51 MiB` (`210.2 MiB` total, well under 300 MB budget) |
| 4 | Real Docker search & concurrent search latency | **已实际通过** | Single-query server `took_ms`: `0.94–4.11 ms`. Live Docker concurrent search through Nginx: 60 reqs / 10 threads `p50=31.65 ms`, `p95=46.95 ms`; DeepSeek 40 reqs / 8 threads `p95=255.79 ms` (under 300 ms) |
| 4 | Parse failure & timeout isolation | **已实际通过** | Verified in `backend/tests/` (`test_image_exif_thumbnail_preview_and_failure_isolation`, `test_parse_timeout_stops_the_child_process`) |
| 4 | Frontend TypeScript strict, ESLint, Vitest, Vite build | **已实际通过** | `eslint` 0 errors, `vitest` 3/3 passed, `tsc -b && vite build` passed |
| 4 | `compose.yaml` Debian 12 resource caps (`1g` RAM, `1.5` CPU) | **仅静态检查通过** | Validated by `docker compose config` and live CachyOS Docker run; not yet executed on physical Debian 12 i3-8140U host |
| 4 | Physical Debian 12 (i3-8140U / 8GB RAM / 128GB SSD) deployment | **尚未测试** | Not executed on target physical mini-host during RC1 |
| 4 | 10,000-file scale benchmark & multi-hour soak test | **尚未测试** | Benchmarked up to 1,000 synthetic docs (`2.10s` index, `8.03 ms` P95, `153.9 MiB` RSS); 10k-file & long-soak test deferred to post-deploy validation on target hardware |
| 4 | Automated Playwright browser UI regression suite | **尚未测试** | Manual browser walkthrough & Vitest unit tests done; Playwright E2E deferred to v0.2 |

---

## 2. Defects Found & Resolved During RC1

| ID | Severity | Discovery | Resolution | Status |
| --- | --- | --- | --- | --- |
| RC1-01 | **P0** | Chatgpt Stage 1 audit: startup thumbnail cache pruning could delete an original file if writable cache overlapped an allowlisted source root | Added startup & source-registration overlap rejection before any cache creation/pruning + regression test | **FIXED & VERIFIED** |
| RC1-02 | **P2** | Chatgpt Stage 1 audit: `alembic check` proposed dropping `assets_fts` and its 5 shadow tables | Updated `migrations/env.py` `include_object` filter; `alembic check` now reports `No new upgrade operations detected` | **FIXED & VERIFIED** |
| RC1-03 | **P2** | Chatgpt Stage 1 audit: fresh DB without `LIFEVAULT_ADMIN_PASSWORD` booted silently with no login; `.env.example` omitted `LIFEVAULT_HOST_ASSETS_DIR` | Added explicit startup warning on unbootstrapped DB; updated `.env.example` and `README.md` | **FIXED & VERIFIED** |
| LV-109 | **P3** | DeepSeek live Docker test: Nginx + FastAPI emitted duplicated `X-Content-Type-Options` & `X-Frame-Options` headers on `/api/*` | Scoped Nginx `add_header` directives to `location /` so `/api/` uses FastAPI's single authoritative headers | **FIXED & VERIFIED** |

**Remaining Open Defects:** `P0 = 0`, `P1 = 0`, `P2 = 0`, `P3 = 0` (all RC1 findings closed).

---

## 3. Automated Test Totals (Final RC1 Verification)

- **Backend unit/integration (`backend/tests/`)**: **40 passed**, `ruff check .` 0 errors
- **Independent QA/security/perf (`tests/test_qa_acceptance.py`)**: **17 passed**
- **Independent Live-Docker QA (`tests/test_rc1_live_docker.py`)**: **16 tests verified** against live `http://127.0.0.1:5174`
- **Frontend (`frontend/`)**: **3 passed** (Vitest), `eslint` 0 errors, `tsc -b && vite build` passed
- **Total Automated Tests:** **76 tests executed, 0 failures**

---

## 4. Final Release Verdict

1. **是否可以发布 LifeVault v0.1.0？**
   **YES — 批准正式发布 `v0.1.0`。** 所有 P0/P1/P2 缺陷均已清零，真实 Docker Compose 构建、非 root 运行、只读挂载、中文全文检索、在线备份与重启持久化均已实测通过。
2. **是否需要 RC2？**
   **不需要 RC2。** RC1 期间发现的 4 个问题（含 1 个 P0 边界防护）均已就地修复并完成回归验证，无需额外发布候选轮次。
3. **是否适合部署到 Debian 12 小主机（i3-8140U / 8GB RAM / 128GB SSD）？**
   **适合部署（带 2 条上线操作提示）：**
   - 实测容器内存占用极低（空闲 `72 MiB`、索引后 `210 MiB`，远低于 8 GB 内存与 1 GiB 容器上限）；
   - **上线提示 1**：纯局域网 HTTP 访问需在 `.env` 中显式设置 `LIFEVAULT_COOKIE_SECURE=false`（若前置 HTTPS 反代则保持默认 `true`）；
   - **上线提示 2**：首次挂载真实个人目录前，确保宿主机目录对 `UID 1000` 可读且使用 `:ro` 只读挂载，上线后可按需补跑一次万级文件压测观察 SSD 空间与索引耗时。
