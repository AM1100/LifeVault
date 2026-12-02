# LifeVault v0.1.0

> **Your digital life, in your hands.**

LifeVault is a **Local-first, Privacy-first, Lightweight** personal digital asset management system designed to run comfortably on low-power Linux hardware (e.g. Debian 12 / Intel Core i3-8140U / 8GB RAM / 128GB SSD).

## Core Capabilities (v0.1.0)

- **Authorized Local Data Sources**: Whitelist-only local directories with custom exclusion rules and read-only protection of original files.
- **Incremental Indexing Engine**: Detects created, modified, deleted, and moved files with SHA-256 checksums, non-blocking background jobs, and error isolation.
- **Multi-Format Extraction**: PDF (`pypdf`), Markdown, TXT, Images (`Pillow` + EXIF + thumbnails), and Source Code (`py`, `c`, `cpp`, `js`, `ts`, `json`).
- **Chinese + English Full-Text Search**: SQLite WAL + FTS5 combined with `jieba` segmentation (supporting 2-char Chinese terms such as `电机`, `极限`, `列表`, plus 1-char fallback), snippets, and highlights.
- **Virtual Categories & Tags**: Organize assets without touching original files.
- **Linear-Inspired Web UI**: Compact, keyboard-first (`Ctrl+K`, `/`, `Esc`) React + TypeScript interface with Dark and Light themes.
- **Docker Compose Deployment**: Multi-stage builds, non-root runtime, persistent SQLite/thumbnail volumes, and `:ro` asset mounts.

## Project Layout

```text
LifeVault/
├── backend/       # FastAPI + SQLAlchemy + Alembic + SQLite FTS5 + jieba
├── frontend/      # React + TypeScript + Vite + Tailwind + Linear Design System
├── docs/          # Architecture, API, DB, Security, Search, UI, QA & Status docs
├── scripts/       # Utility scripts
├── tests/         # Independent QA, integration, security & performance tests
├── compose.yaml   # Production Docker Compose configuration
├── AGENTS.md      # Multi-agent collaboration constitution
└── .env.example   # Environment template
```

## Quick Start (Local Development)

- **Backend**: `cd backend && uv sync && uv run uvicorn app.main:app --reload --port 8000`
- **Frontend**: `cd frontend && npm install && npm run dev -- --port 5173`

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for full details.
