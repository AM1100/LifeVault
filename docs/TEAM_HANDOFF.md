# LifeVault v0.1.0 — Team Handoff Log

## 2026-12-03 — Phase 0 → Phase 1/2 Handoff (From: Gemini)
- **Shared Repository**: `/home/yang/Projects/LifeVault` (branch: `main`)
- **Synthetic Test Data**: `/home/yang/LifeVault-Test` (10 files across `Documents/`, `Photos/`, `Notes/`, `Code/`)
- **Authoritative Contracts**:
  - `AGENTS.md` — strict file ownership & P0 security redlines
  - `docs/API.md` — `/api/v1` endpoints, cookie session + `X-CSRF-Token`, unified error envelope
  - `docs/DATABASE.md` — SQLite WAL + FTS5 + Alembic schema
  - `docs/SECURITY.md` — `path_guard`, default sensitive exclusions, auth/CSRF/XSS
  - `docs/SEARCH.md` — `jieba.cut_for_search()` + FTS5 `unicode61` + 1-char fallback
  - `docs/UI.md` — Linear Design System tokens & shortcuts
- **Handoff to Chatgpt**: Build `backend/**` strictly adhering to `docs/API.md`, `docs/DATABASE.md`, `docs/SECURITY.md`, `docs/SEARCH.md`. Do NOT touch `frontend/**` or `tests/**` (use `backend/tests/**` for backend unit/API tests).
- **Handoff to Deepseek**: Review Phase 0 contracts for gaps/security edge cases, author `docs/QA_PLAN.md`, `docs/TESTING.md`, `docs/BUG_TRACKER.md`, and prepare independent QA/security/search test scripts under `tests/`. Do NOT modify `backend/**` or `frontend/**`.
