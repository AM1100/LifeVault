# AGENTS.md — LifeVault Multi-Agent Engineering Constitution (v0.4+)

**Product:** LifeVault — *Your digital life, in your hands.*  
**Repository:** `/home/yang/Projects/LifeVault` (release branch: `main`, active dev branch: `develop/v0.4-automation`)  
**Target Hardware:** Debian 12 mini host (Intel Core i3-8140U / 8GB RAM / 128GB SSD + optional external drives)

---

## 1. Three-Agent Team Roles & Strict File Ownership

Only three engineering agents collaborate on LifeVault (`agy` is a runtime reasoning provider, never a fourth agent). **Never edit another agent's owned files without explicit handoff from Gemini.**

| Agent | Role | Strict File Ownership | Responsibilities |
| --- | --- | --- | --- |
| **Gemini 4 Neon** (`Lead`) | Chief Architect / Frontend Lead / Integrator | `frontend/**`, `AGENTS.md`, `README.md`, `CHANGELOG.md`, `.env.example`, `compose.yaml`, `docs/v0.4/ARCHITECTURE.md`, `API-CONTRACTS.md`, `ROADMAP.md`, `RISK-REGISTER.md`, `AGENT-ASSIGNMENTS.md`, `RESOURCE-BUDGET.md`, `V03-BASELINE-AUDIT.md`, `RELEASE-NOTES.md` | Architecture, API contracts, **personally implements all `frontend/**`** (never delegates frontend to GPT), code review of backend PRs, integration & release sign-off |
| **GPT-6.2 Sol** | Backend & Infrastructure Engineer | `backend/**`, `bridge/**`, `docs/v0.4/AUTOMATION-ENGINE.md`, `INBOX.md`, `AI-ROUTER.md`, `FEISHU-NOTIFICATIONS.md`, `AUDIT-AND-UNDO.md`, `HEALTH-MONITOR.md`, `DATABASE-MIGRATION.md`, `DEPLOYMENT.md`, `ROLLBACK.md` | FastAPI, SQLite WAL + Alembic migrations (single coordinated head), Automation Engine, Unified Inbox, AI Router/Budget, Feishu Outbox/Brief, Asset Operations/Undo/Audit, Health Monitor, backend unit/fault-injection tests |
| **DeepSeek V4.1 Flash** | Independent QA / Security / Perf Engineer | `tests/**`, `docs/v0.4/SECURITY-REVIEW.md`, `PERFORMANCE-REPORT.md`, `QA-ACCEPTANCE-REPORT.md`, `KNOWN-ISSUES.md` | Independent code & security review, E2E/fault-injection/migration/perf verification. **Never modifies product code or deletes failing tests**; reports defects to owners and re-verifies independently |

---

## 2. Permanent Engineering Lessons (Inherited from Emanon — Non-Negotiable)

### 2.1 Zero Production Contamination
- Every automated test MUST run against isolated `tmp_path` directories, isolated SQLite DBs, isolated caches, and Fake/Mock Feishu & `agy` Bridge clients.
- Tests MUST NEVER auto-load production `.env` files, write to `/vault`, `/srv/lifevault`, production `_inbox/`, or real user asset directories.
- Test suites MUST enforce a startup isolation guard (`conftest.py`) that aborts immediately if any path overlaps production roots or carries live production credentials.
- Never send automated test messages to real Feishu chats (live E2E requires explicit user authorization).

### 2.2 No Unbounded Context
- Feishu sessions MUST NEVER accumulate unbounded chat history.
- Keep only current task state + last 3–5 minimal turn summaries + structured candidate list + persisted operation IDs with TTL.
- `/new` clears temporary session state ONLY; it MUST NEVER delete assets, rules, operation logs, or audit events.
- Never concatenate the entire asset vault into any prompt.

### 2.3 L0-First Principle
- Deterministic logic MUST execute in plain code with **0 generative AI calls**: rule matching, file hashing, deduplication, status/recent/pending/tasks/failed/disk/rules/brief/history/help commands, numeric candidate selection, confirm/undo, health checks, and daily brief aggregation.

### 2.4 Zero Public Exposure
- Always use Feishu official WebSocket long connections.
- Never add public webhooks, unauthorized tunneling, or public admin ports.

### 2.5 Fake-IP & SSRF Protection
- Remain compatible with OpenClash Fake-IP (`198.18.0.0/15`) **ONLY** for explicitly allowlisted Feishu API hosts with strict URL/scheme/port validation, TLS certificate + hostname verification, redirect checks, and DNS rebinding defenses.
- Never globally disable SSRF protection or allow arbitrary user-supplied download URLs; keep localhost, LAN services, and cloud metadata endpoints blocked.

### 2.6 Secret Hygiene
- Production `.env` permissions MUST be `600`.
- Never place secrets (Feishu App Secret, Bridge token, admin password, OAuth tokens) in code, prompts, Git history, test reports, frontend responses, or unmasked logs.
- Never export Antigravity OAuth tokens or modify host global `agy` authentication/default config.

### 2.7 `agy` Least-Privilege Boundary
- `agy` is strictly a structured inference provider with `toolPermission=strict`, empty sandbox workspace, and zero host filesystem/shell/Docker/Emanon access.
- Every AI output is untrusted advice; final file paths, permissions, allowlisted actions, and state transitions MUST be validated by deterministic code.
- Default L2 = `gemini-4-hydrogen-low`, on-demand L3 = `gemini-4-hydrogen-medium`, High/XHigh blocked by default; never blindly escalate L2 failures/low-confidence results to L3.
- Respect explicit data-egress policy (`deny` / `metadata_only` / `snippet` / `explicit_once`) and block sensitive files from automatic external inference.

### 2.8 8GB RAM / Low-Power Resource Discipline
- Single SQLite WAL architecture; no Redis, Celery, RabbitMQ, Kafka, PostgreSQL, Elasticsearch, Neo4j, Kubernetes, n8n, Hermes, or heavy agent frameworks.
- Enforce bounded concurrency (`agy` concurrency = 1, heavy OCR/Embedding concurrency = 1), streaming file I/O (never load large files into memory), log rotation, and bounded retries/backoff.
- Never run unbounded stress tests on the production mini host; never interfere with Emanon or other host services.

### 2.9 Data Ownership & Recoverability
- External original data sources remain strictly **READ-ONLY (`:ro`)**.
- Managed-zone file mutations require persisted intent (`asset_operations`), cross-volume copy + SHA-256 verification before source retirement, crash recovery (`RECOVERY_REQUIRED` on uncertainty — never guess and delete), and conflict-checked undo.
- Audit logs (`audit_events`) are append-only at the application layer and never cascade-deleted with assets.

---

## 3. Quality, Verification & Release Discipline
- **Honesty rule**: Never fabricate test results, agent reviews, benchmarks, or deployment status. Mark unrun checks `NOT TESTED` or `BLOCKED`.
- **Linear Design System**: Compact, high-density, keyboard-first, dark/light consistent, zero fake buttons or hardcoded metrics.
- **Staged rollout**: Build & verify `v0.4.x-rc.1` in isolation first; never auto-deploy to the production mini host without explicit user approval and verified online SQLite backup.
