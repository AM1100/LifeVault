# LifeVault v0.1.0 — Deployment Guide (Local & Debian 12 Docker Compose)

*(Initial Phase 0 guide — will be finalized with verified `compose.yaml` and Dockerfiles in Phase 5.)*

## 1. Local Development (CachyOS Linux)
- **Backend (`:8000`)**:
  ```bash
  cd ~/Projects/LifeVault/backend
  uv sync
  uv run alembic upgrade head
  uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
  ```
- **Frontend (`:5173`)**:
  ```bash
  cd ~/Projects/LifeVault/frontend
  npm install
  npm run dev -- --host 127.0.0.1 --port 5173
  ```

## 2. Target Deployment (Debian 12 / i3-8140U / 8GB RAM / 128GB SSD)
- Multi-stage Docker builds:
  - Backend: `python:3.12-slim-bookworm` running as non-root user (`uid=1000`).
  - Frontend: built with `node:22-slim`, served as static files via lightweight Nginx/Caddy (or FastAPI static) with `/api/v1` reverse proxy.
- Mount original asset directories strictly read-only (`:ro`), e.g. `/srv/my-assets:/vault/assets:ro`.
- Persist SQLite database and thumbnail cache in dedicated local SSD volume (`/app/data`).
- Resource caps in `compose.yaml`: `mem_limit: 1g`, `cpus: "1.5"`, JSON log rotation (`10m` x 3).
- Single-worker deployment constraint (`--workers 1` in `backend/Dockerfile`): required for SQLite WAL write serialization, single `jieba` dictionary footprint (~150MB RSS), and in-process `LoginLimiter` state (`LV-005`).
- In production over HTTPS, set `LIFEVAULT_ENV=production` (defaults `LIFEVAULT_COOKIE_SECURE=true`); for plain HTTP LAN access, explicitly set `LIFEVAULT_COOKIE_SECURE=false` and note the startup security warning.
- Completely isolated from Emanon and other host services.
