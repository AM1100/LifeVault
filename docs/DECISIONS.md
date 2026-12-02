# Architectural Decision Records (ADR)

## ADR-001: Python 3.12 Pinned via `uv`
- **Date**: 2026-12-03
- **Decision**: Pin project Python to `3.12` (`.python-version`) via `uv`, leaving host CachyOS Python `3.14.10` untouched.
- **Rationale**: Matches `python:3.12-slim-bookworm` deployment image on Debian 12 and avoids C-extension/wheel incompatibilities on bleeding-edge Python 3.14.

## ADR-002: SQLite WAL + FTS5 + `jieba` Singleton for Chinese Search
- **Date**: 2026-12-03
- **Decision**: Use `jieba.cut_for_search()` at index time + FTS5 `unicode61` virtual table (`assets_fts`), with parameterized `LIKE` fallback for 1-char CJK queries.
- **Rationale**: Verified empirically that raw `unicode61` misses unsegmented Chinese and `trigram` misses 2-char Chinese words (`电机`, `极限`, `列表`). A lazy process-wide `jieba` singleton keeps RAM usage within the 300MB idle target on 8GB Debian 12 hardware.

## ADR-003: Single-Process Modular Monolith with Bounded Background Indexer
- **Date**: 2026-12-03
- **Decision**: Run FastAPI as a single process with a bounded background worker (`LIFEVAULT_INDEX_MAX_WORKERS=1`) instead of Celery/Redis.
- **Rationale**: Eliminates external broker overhead, fits 2C/4T i3-8140U + 8GB RAM comfortably, and keeps API requests non-blocking.

## ADR-004: Cookie Session + Synchronizer CSRF Token
- **Date**: 2026-12-03
- **Decision**: Use `HttpOnly` + `SameSite=Lax` session cookie (`lv_session`) paired with `X-CSRF-Token` header on mutating API calls.
- **Rationale**: Enables native browser `<img>` / `<iframe>` / download requests to `/api/v1/assets/{id}/preview` and `/thumbnail` with full authentication while preventing CSRF and XSS token theft.

## ADR-005: Strict File Ownership Across 3 Agents
- **Date**: 2026-12-03
- **Decision**: Partition repository paths strictly: Gemini (`frontend/**`, root & architecture/UI/deploy docs), Chatgpt (`backend/**`, DB/Search/Security technical docs), Deepseek (`tests/**`, QA/Bug/Perf docs).
- **Rationale**: Prevents concurrent edit conflicts in the shared local repository `/home/yang/Projects/LifeVault`.
