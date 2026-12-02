# AGENTS.md — LifeVault v0.1.0 Multi-Agent Engineering Constitution

**Product:** LifeVault (`0.1.0`) — *Your digital life, in your hands.*
**Repository:** `/home/yang/Projects/LifeVault` (default branch: `main`)
**Test Data Directory:** `/home/yang/LifeVault-Test` (synthetic non-sensitive fixtures only)

---

## 1. Team Roles & Authority

| Agent | Role | Primary Ownership | Authority |
| --- | --- | --- | --- |
| **Gemini** (`Gemini 4 Neon`) | Team Leader / Architect / Frontend Lead | `frontend/**`, architecture & API/UI/deployment docs, root configs (`AGENTS.md`, `README.md`, `CHANGELOG.md`, `.env.example`, `compose.yaml`) | Final architectural decision, task dispatch, integration & release sign-off |
| **Chatgpt** (`GPT-6.2 Sol`) | Senior Backend & Database Engineer | `backend/**` (FastAPI, SQLite/WAL/FTS5, Alembic, scanner, extractors, jieba search, auth/security, `backend/tests/**`) | Owns backend implementation; performs technical review of frontend & architecture |
| **Deepseek** (`DeepSeek V4.1 Flash`) | QA Engineer / Independent Code Reviewer / Security Tester | `tests/**` (integration/QA/security/perf suites), `docs/QA_PLAN.md`, `docs/QA_REPORT.md`, `docs/BUG_TRACKER.md`, `docs/PERFORMANCE_REPORT.md`, `docs/TESTING.md` | Read-only review of `backend/` and `frontend/`; files defects & patches; cannot overwrite core code without Gemini's authorization |

---

## 2. Strict File Ownership (Zero Concurrent Conflicts)

- **Never edit another agent's owned files without explicit written handoff from Gemini.**
- **Gemini owns:** `frontend/**`, `AGENTS.md`, `README.md`, `CHANGELOG.md`, `.env.example`, `compose.yaml`, `docs/PRODUCT.md`, `docs/ARCHITECTURE.md`, `docs/API.md`, `docs/UI.md`, `docs/DEPLOYMENT.md`, `docs/ROADMAP.md`, `docs/DECISIONS.md`, `docs/TEAM_STATUS.md`, `docs/TEAM_HANDOFF.md`.
- **Chatgpt owns:** `backend/**`, plus technical implementation refinements in `docs/DATABASE.md`, `docs/SEARCH.md`, `docs/SECURITY.md`.
- **Deepseek owns:** `tests/**`, `docs/QA_PLAN.md`, `docs/QA_REPORT.md`, `docs/BUG_TRACKER.md`, `docs/PERFORMANCE_REPORT.md`, `docs/TESTING.md`.
- Any shared contract change (especially `docs/API.md` or `docs/DATABASE.md`) MUST be recorded in `docs/DECISIONS.md` and `docs/TEAM_HANDOFF.md`.

---

## 3. Locked Tech Stack

- **Backend:** Python `3.12` (pinned via `uv`), FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic, SQLite (WAL + FTS5), `jieba`, `pypdf`, `Pillow`, `watchdog`, `pytest`, `ruff`.
- **Frontend:** React 19 (or 18 stable), TypeScript (`strict: true`), Vite, Tailwind CSS, shadcn/ui conventions, Lucide Icons, TanStack Query, React Router, Vitest, ESLint, Playwright.
- **Deployment:** Docker Compose, multi-stage Docker builds, non-root runtime user, persistent DB/data volumes, read-only (`:ro`) mount for original asset directories.
- **Forbidden additions (v0.1.0):** No Redis, PostgreSQL, Kubernetes, microservices, local LLMs, external LLM API calls, or unapproved stack swaps.

---

## 4. Security Redlines (P0 — Non-Negotiable)

1. **Original files are READ-ONLY:** Never modify, rename, or delete user source files.
2. **Strict directory allowlist:** Never scan `$HOME` by default; only scan explicitly registered & allowlisted data sources.
3. **Every file access re-validates authorization:** Preview and download endpoints must resolve symlinks (`realpath`), verify the canonical path sits inside an enabled allowlisted data source, and reject path traversal (`..`, null bytes, symlink escapes).
4. **Default sensitive exclusions:** Always ignore `.env`, `.env.*`, SSH keys (`id_rsa`, `id_ed25519`, `.ssh`), API token/credential files, password manager DBs (`.kdbx`), browser profiles, `.git`, `node_modules`, `.venv`, `cache`.
5. **Authentication & Session Security:** Admin login with Argon2/PBKDF2/bcrypt password hashing, `HttpOnly` + `SameSite=Lax` session cookie, CSRF token verification on state-changing requests, SQL parameterization everywhere, XSS-safe Markdown rendering (no raw HTML/script execution).
6. **Zero Emanon interference:** Never touch, stop, or share ports/databases/configs with Emanon or other host services.
7. **No `sudo` or system upgrades** without explicit user authorization.

---

## 5. UI Design Standard: Linear Design System

- Minimalist, compact, keyboard-first (`Ctrl+K`, `/`, `Esc`, `Enter`, Arrow keys), information-dense.
- Both **Dark** (default) and **Light** themes driven by CSS Design Tokens — no hardcoded color sprawl in components.
- Fixed collapsible sidebar (220–250px), compact list-first asset view (grid toggle for images), fast subtle transitions with `prefers-reduced-motion` support.
- Real API data only — zero fake endpoints, zero fake search results, zero fabricated AI semantics.

---

## 6. Quality & Verification Discipline

- **Priority order:** `P0` Data safety & source protection → `P1` Indexing/search/DB consistency → `P2` Functional completeness, UX & performance → `P3` Code style & docs.
- **Never claim done without real execution:** Every phase gate requires actual command/test output verified by Gemini and reviewed by Deepseek.
- **Defect severity:** `P0` / `P1` must be fixed and re-tested before advancing phases.
- **Stage exit checklist:** Update `docs/TEAM_STATUS.md`, `CHANGELOG.md`, run tests, cross-review, and record open items.
