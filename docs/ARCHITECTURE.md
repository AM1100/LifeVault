# LifeVault v0.1.0 — System Architecture

## 1. Architectural Style
**Modular Monolith** with a clean React SPA frontend and a single FastAPI backend process backed by embedded SQLite (WAL + FTS5). No Redis, no external DB server, no microservices.

```text
┌────────────────────────────────────────────────────────────────────┐
│  Browser (Linear-inspired React + TS + Vite SPA)                   │
│  Dark/Light Tokens │ Ctrl+K Command Palette │ TanStack Query       │
└───────────────────────────────┬────────────────────────────────────┘
                                │ HTTP /api/v1 (Cookie Session + CSRF)
┌───────────────────────────────▼────────────────────────────────────┐
│  FastAPI Backend (Python 3.12, single process)                     │
│  ┌─────────────┐ ┌─────────────┐ ┌──────────────┐ ┌─────────────┐  │
│  │ Auth & CSRF │ │ Path Guard  │ │ REST Routers │ │ Error Layer │  │
│  └─────────────┘ └─────────────┘ └──────┬───────┘ └─────────────┘  │
│                                         ▼                          │
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │ Services Layer (DataSource, Asset, Search, Tag, Job, Setting)│  │
│  └──────┬──────────────────────┬───────────────────────┬────────┘  │
│         ▼                      ▼                       ▼           │
│  ┌─────────────┐      ┌─────────────────┐      ┌────────────────┐  │
│  │ Indexer &   │      │ Extractor       │      │ Search Engine  │  │
│  │ Job Runner  │─────▶│ Registry        │      │ SQLite FTS5 +  │  │
│  │ (1 worker)  │      │ (PDF/Img/MD/..) │      │ jieba singleton│  │
│  └──────┬──────┘      └─────────────────┘      └───────┬────────┘  │
│         ▼                                              ▼           │
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │ SQLAlchemy 2.x + Alembic ──▶ SQLite (WAL + FTS5 + FK)        │  │
│  └──────────────────────────────────────────────────────────────┘  │
└───────────────────────────────┬────────────────────────────────────┘
                                │ Read-Only (:ro) + Allowlist Guard
                    ┌───────────▼───────────┐
                    │ Local Asset Folders   │  (e.g. ~/LifeVault-Test)
                    └───────────────────────┘
```

## 2. Backend Module Layout (`backend/`)
```text
backend/
├── pyproject.toml
├── uv.lock
├── alembic.ini
├── migrations/
└── app/
    ├── main.py           # FastAPI app factory, lifespan, middleware, exception handlers
    ├── api/v1/           # Thin route handlers only (auth, health, sources, assets, search, tags, jobs, settings)
    ├── core/             # config.py, security.py, path_guard.py, exceptions.py, logging.py
    ├── database/         # engine.py (WAL/FK/busy_timeout), session.py, base.py
    ├── models/           # SQLAlchemy ORM models
    ├── schemas/          # Pydantic v2 request/response DTOs
    ├── repositories/     # Data access queries & FTS5 SQL
    ├── services/         # Business logic & transaction boundaries
    ├── extractors/       # BaseExtractor + PDF, Text/MD, Code, Image(+EXIF/thumb)
    ├── indexer/          # Scanner, incremental diff, move detection, bounded background runner, watchdog
    └── search/           # jieba singleton tokenizer, FTS5 query builder, snippet/highlight
```

## 3. Frontend Module Layout (`frontend/`)
```text
frontend/
├── package.json
├── vite.config.ts
├── tsconfig.json         # strict: true
└── src/
    ├── main.tsx
    ├── App.tsx
    ├── styles/tokens.css # Linear Design System CSS variables (dark & light)
    ├── lib/api.ts        # Fetch client with credentials, CSRF header, typed error handling
    ├── hooks/            # useTheme, useKeyboardShortcuts, useAuth, query hooks
    ├── components/
    │   ├── ui/           # Button, IconButton, Input, Dialog, Drawer, Tabs, Toast, Skeleton, Badge, Tag...
    │   └── layout/       # AppShell, Sidebar, TopBar, CommandMenu
    └── pages/            # LoginPage, HomePage, SearchPage, AssetsPage, AssetDetailPage, TagsPage, JobsPage, SettingsPage
```

## 4. Key Architectural Invariants
1. **Path Guard Single Chokepoint**: Every filesystem read (scan, extract, thumbnail, preview, download) goes through `app/core/path_guard.py`.
2. **Non-blocking Indexing**: Index jobs run in a bounded background worker (`LIFEVAULT_INDEX_MAX_WORKERS=1`) so API requests remain responsive on i3-8140U.
3. **FTS5 Consistency**: Creating, updating, or deleting an asset updates `assets_fts` inside the same SQLite transaction.
4. **Extensible Extractor Registry**: New formats (DOCX, PPTX, audio, video) register by MIME/extension implementing `BaseExtractor.extract(path) -> ExtractionResult`.
