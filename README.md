# LifeVault v0.1.0

> **Your digital life, in your hands.**

LifeVault is a **Local-first, Privacy-first, Lightweight** personal digital asset management system designed for Debian 12 low-power hardware (Intel Core i3-8140U / 8GB RAM / 128GB SSD) and Linux desktop development.

## Core Capabilities (v0.1.0)

- **Authorized Local Data Sources**: Whitelist-only local directories with custom exclusion rules and read-only protection of original files.
- **Incremental Indexing Engine**: Detects created, modified, deleted, and moved files with SHA-256 checksums, single-worker non-blocking jobs, restart recovery, and error isolation.
- **Multi-Format Extraction**: PDF (`pypdf`, page-aware text + scanned PDF detection), Markdown, TXT, Images (`Pillow` + EXIF + thumbnail cache), and Code (`.py`, `.c`, `.cpp`, `.js`, `.ts`, `.json`).
- **Chinese + English Full-Text Search**: SQLite WAL + FTS5 combined with `jieba` segmentation (supporting 2-char Chinese terms such as `电机`, `极限`, `列表`, plus 1-char fallback), HTML-escaped `<mark>` snippets, and PDF page hints.
- **Virtual Categories & Tags**: Organize assets without modifying original files.
- **Linear-Inspired Web UI**: Compact, keyboard-first (`Ctrl+K`, `/`, `Esc`) React + TypeScript interface with Dark and Light themes.
- **Docker Compose Deployment**: Multi-stage non-root builds (`python:3.12-slim-bookworm` + `nginx-unprivileged`), persistent SQLite/thumbnail volumes, and `:ro` asset mounts.

## Project Layout

```text
LifeVault/
├── backend/       # FastAPI + SQLAlchemy + Alembic + SQLite WAL/FTS5 (10 core tables + assets_fts)
├── frontend/      # React + TypeScript strict + Vite + Tailwind + Linear Design System
├── docs/          # Architecture, API, DB, Security, Search, UI, QA & RC1 Acceptance docs
├── tests/         # Independent QA, security, live-Docker & performance acceptance tests
├── compose.yaml   # Production Docker Compose configuration (isolated from host services)
├── AGENTS.md      # Multi-agent engineering constitution
└── .env.example   # Environment configuration template
```

## Quick Start 1 — Docker Compose (Recommended for Deployment)

```bash
cd ~/Projects/LifeVault
cp .env.example .env
# Edit .env:
#   1. Set a strong LIFEVAULT_ADMIN_PASSWORD
#   2. Set LIFEVAULT_HOST_ASSETS_DIR to your read-only host asset directory
#   3. Set LIFEVAULT_COOKIE_SECURE=true behind HTTPS (keep false only for plain-HTTP LAN)
docker compose up -d --build
```

Open `http://127.0.0.1:5173` (or your configured `LIFEVAULT_WEB_PORT`), sign in with `LIFEVAULT_ADMIN_USERNAME` / `LIFEVAULT_ADMIN_PASSWORD`, add `/vault` in **Settings → Data Sources**, and trigger an incremental scan.

## Quick Start 2 — Local Development (Without Docker)

> Note: The backend reads environment variables directly (`os.getenv`), so pass them via `env` (works in both `bash` and `fish`).

**Terminal 1 — Backend (`:8000`):**
```bash
cd ~/Projects/LifeVault/backend
uv sync
env LIFEVAULT_DATA_DIR=./data LIFEVAULT_DB_PATH=./data/lifevault.db uv run alembic upgrade head
env LIFEVAULT_ENV=development \
    LIFEVAULT_COOKIE_SECURE=false \
    LIFEVAULT_DATA_DIR=./data \
    LIFEVAULT_DB_PATH=./data/lifevault.db \
    LIFEVAULT_THUMBNAIL_DIR=./data/thumbnails \
    LIFEVAULT_ALLOWED_ROOTS=/home/yang/LifeVault-Test \
    LIFEVAULT_ADMIN_USERNAME=admin \
    LIFEVAULT_ADMIN_PASSWORD=change-me-dev-pass \
    uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

**Terminal 2 — Frontend (`:5173`):**
```bash
cd ~/Projects/LifeVault/frontend
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```

Open `http://127.0.0.1:5173` in your browser.

## Verification & Documentation

- Run all tests: see [docs/TESTING.md](docs/TESTING.md)
- Deployment & Debian 12 tuning: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)
- RC1 Final Acceptance Report: [docs/RC1_ACCEPTANCE_REPORT.md](docs/RC1_ACCEPTANCE_REPORT.md)
