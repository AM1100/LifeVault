FROM ghcr.io/astral-sh/uv:0.13.10 AS uv

FROM python:3.12-slim-bookworm AS dependencies
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

FROM python:3.12-slim-bookworm AS runtime
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    OPENBLAS_NUM_THREADS=1 \
    ORT_NUM_THREADS=2 \
    LIFEVAULT_ENV=production \
    LIFEVAULT_HOST=0.0.0.0 \
    LIFEVAULT_DATA_DIR=/app/data

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 1000 lifevault \
    && useradd --uid 1000 --gid 1000 --no-create-home --home-dir /app lifevault \
    && install -d -m 0750 -o lifevault -g lifevault /app/data

COPY --from=dependencies /app/.venv /app/.venv
COPY alembic.ini ./
COPY app ./app
COPY migrations ./migrations

USER 1000:1000
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1"]
