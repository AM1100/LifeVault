# LifeVault — Testing Guide

**Owner:** Deepseek (QA). Everything below runs on Debian 12 without Docker for unit work.

---

## 0. Layout

```
backend/     FastAPI app; white-box pytest in backend/tests/ (may import app.*)
frontend/    React 18 + Vite + Vitest
tests/       independent black-box QA/security/perf suites (HTTP only, no app imports)
```

Rule: `backend/tests` = white-box. `tests/` = independent, HTTP-only, one test per
`docs/QA_PLAN.md` case ID (`test_fs_10_symlink_escape`, `test_sec_01_path_traversal`, …).

## 1. Backend — lint + pytest

```bash
cd backend && uv run ruff check . && uv run pytest -v
```

Variants:

```bash
cd backend
uv sync                            # first run / after dependency changes
uv run pytest tests/test_security.py -v
uv run pytest -k "search or fts" -vv
uv run pytest -x --maxfail=1       # CI fast gate
uv run pytest --durations=10       # slow-test hunt
```

Python is pinned to 3.12 (`requires-python = ">=3.12,<3.13"`) — always use `uv`, never the system python.
Tests must never touch real data: fixtures build a temp dir + temp SQLite file per test; if the synthetic
corpus is needed, copy from `/home/yang/LifeVault-Test` into `tmp_path`.
A red `test_security.py` is a **release blocker** (traversal, unauthorized API, sensitive exclusion).

## 2. Frontend — lint + test + build

```bash
cd frontend && npm run lint && npm test && npm run build
```

- `npm test` = `vitest run` (single pass).
- `npm run build` = `tsc -b && vite build` → type errors fail the gate, treat as test failure.
- `npm ci` for a reproducible install; `npm run test:watch` for the local loop.
- Component tests: `@testing-library/react`, query by role/text only.
- XSS case: render hostile Markdown, assert **no** `<script>` node and no `onerror` attribute survives.

## 3. Independent QA / security / perf suites

```bash
cd backend && uv run pytest ../tests -v
```

Full black-box run against a live instance:

```bash
docker compose up -d --build
curl -fsS http://127.0.0.1:8000/api/v1/health

cd backend
export LV_BASE_URL=http://127.0.0.1:8000        # app root
export LV_TEST_ROOT=/home/yang/LifeVault-Test   # read-only synthetic corpus
export LV_USER=... LV_PASS=...                  # from .env, never hardcoded
uv run pytest ../tests/qa       -v
uv run pytest ../tests/security -v
uv run pytest ../tests/perf     -v -s           # prints measured numbers
```

Requirements for `tests/`:

- HTTP + public API only. No `import app` from `backend/app`.
- Read-only against `LV_TEST_ROOT`; mutation fixtures get copied into a temp dir first.
- Assert on API responses only — never on container-internal paths or log lines.
- Env-driven config with skips (not failures) when `LV_BASE_URL` is unreachable, so plain unit CI stays green.

## 4. Performance protocol

1. Warm up 3 requests, then measure.
2. Search P95: 50 queries over the 10k-file index → `PERF-02` < 300 ms (report p50/p95).
3. Idle RAM: `docker stats --no-stream` after 5 idle minutes → `PERF-01` < 300 MB.
4. Record host facts next to every number (target box: i3-8140U / 8 GB, not a CI runner).

## 5. Pre-commit / release gate

```bash
(cd backend && uv run ruff check . && uv run pytest -q) && \
(cd frontend && npm run lint && npm test && npm run build)
```

Green here = unit + lint + types only. Release additionally requires `tests/qa` and
`tests/security` green against the live stack, plus no open `P0`/`P1` in `docs/BUG_TRACKER.md`.
