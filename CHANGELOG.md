# Changelog

All notable changes to LifeVault are documented in this file.

## [0.1.0] - 2026-12-03

### Added
- **Phase 0**: Multi-agent governance (`AGENTS.md`), Python `3.12` pin via `uv`, `.gitignore`, `.env.example`, and full architecture/API/DB/security/search/UI contracts (`docs/`).
- **Phase 1 (Backend)**: Modular FastAPI backend (`backend/`) with SQLite WAL + FTS5 + Alembic migrations, admin auth (PBKDF2-SHA256 + `HttpOnly` cookie + `X-CSRF-Token` + login rate limiter), unified `path_guard` (allowlist, symlink escape defense, mandatory sensitive exclusions), pluggable `BaseExtractor` (PDF with page metadata & scanned-PDF detection, Markdown, TXT, Code, Images with EXIF & thumbnail cache), single-worker incremental indexer & job runner (add/modify/move/delete + cancel/retry/restart recovery + optional Watchdog), and `jieba` singleton Chinese/English FTS5 search with 1-char fallback and safe HTML-escaped `<mark>` snippets.
- **Phase 2 (Frontend)**: Linear-inspired React + TypeScript strict + Vite + Tailwind SPA (`frontend/`) with Dark/Light CSS Design Tokens, collapsible sidebar, `Ctrl+K` global command/search palette, `/` search focus, and 8 real-API pages (`Login`, `Home`, `Search`, `Assets`, `AssetDetail`, `Tags`, `Jobs`, `Settings`).
- **Phase 4 (Security Hardening)**: Added security response headers middleware (`X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy`, `/api/v1/*` CSP), production `Secure` cookie defaults & non-loopback warning, pagination cap (`page <= 1000`), RFC 6266 sanitized `Content-Disposition`, and verified immediate FTS5 row deletion on removed files.
- **Phase 5 (Deployment)**: Multi-stage non-root `backend/Dockerfile`, `frontend/Dockerfile` (`nginx-unprivileged`), `frontend/nginx.conf`, and Debian 12 resource-capped `compose.yaml` (`:ro` asset mount, persistent SQLite volume, isolated from Emanon).
- **Phase 6 (QA & Acceptance)**: Independent QA/security/performance suite (`tests/test_qa_acceptance.py`, 17 tests), `docs/QA_PLAN.md`, `docs/QA_REPORT.md`, `docs/PERFORMANCE_REPORT.md`, `docs/TESTING.md`, and `docs/BUG_TRACKER.md`.
- **RC1 Release Acceptance**:
  - Verified exact DB reflection match (10 core tables + `assets_fts` + `alembic_version`) and fixed Alembic `include_object` filtering (`alembic check` clean).
  - Hardened startup/registration guard to prevent writable thumbnail cache from overlapping any allowlisted source root (P0 safety fix) and added unbootstrapped fresh-DB startup warning.
  - Executed real Docker Compose deployment on non-root containers (`uid=1000` / `uid=101`), `:ro` mount enforcement, live concurrent search, SQLite online backup integrity check, and container restart persistence.
  - Eliminated duplicate edge security headers on `/api/*` in `frontend/nginx.conf` (`LV-109`), added `frontend/.dockerignore`, updated `README.md` / `.env.example`, and published `docs/RC1_ACCEPTANCE_REPORT.md` (76 automated tests, 0 failures).
