from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import Field, StringConstraints
from sqlalchemy import select, update

from app.ai.organize_jobs import enqueue, inbox_candidates
from app.ai.telemetry import metrics as agy_metrics
from app.api.v1.dependencies import Page, PageSize, runtime
from app.database.engine import utcnow
from app.inbox.state import transition
from app.models.tables import assets, organize_logs
from app.repositories.assets import page_response, paginate, summaries
from app.schemas.input import Identifier, Patch
from app.schemas.output import AgyMetrics, AssetSummary, IndexJob, PageResponse
from app.services.organize import log_payload, managed_asset, move_asset, write_log

router = APIRouter(prefix="/organize", tags=["organize"])


class BatchAnalyze(Patch):
    asset_ids: list[Identifier] | None = Field(default=None, min_length=1, max_length=500)


class Review(Patch):
    target_folder: Annotated[str, StringConstraints(min_length=1, max_length=240)] | None = None
    tags: (
        list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=24)]]
        | None
    ) = Field(default=None, max_length=50)
    summary: Annotated[str, StringConstraints(max_length=120)] | None = None


@router.get("/inbox", response_model=PageResponse[AssetSummary])
def inbox(request: Request, page: Page = 1, page_size: PageSize = 25, include_failed: bool = True):
    state = runtime(request)
    statuses = ("pending_review", "failed") if include_failed else ("pending_review",)
    with state.db.read() as conn:
        query = (
            inbox_candidates(conn, state.guard)
            .where(
                assets.c.organize_status.in_(statuses),
            )
            .order_by(assets.c.updated_at.desc(), assets.c.id)
        )
        rows, total = paginate(query, conn, page, page_size)
        return page_response(summaries(conn, rows, state.guard.upload_root), total, page, page_size)


@router.post("/assets/{asset_id}/analyze", status_code=202, response_model=IndexJob)
def analyze(asset_id: str, request: Request, authorize_once: bool = False):
    state = runtime(request)
    with state.db.write() as conn:
        job = enqueue(
            conn, state.guard, [asset_id], requested_by_user=True, authorized_once=authorize_once
        )
    state.runner.notify()
    return job


@router.post("/batch/analyze", status_code=202, response_model=IndexJob)
def analyze_batch(request: Request, body: BatchAnalyze | None = None):
    state = runtime(request)
    with state.db.write() as conn:
        ids = (
            body.asset_ids
            if body and body.asset_ids is not None
            else conn.scalars(
                inbox_candidates(conn, state.guard)
                .with_only_columns(assets.c.id)
                .where(
                    assets.c.organize_status != "ignored",
                ),
            ).all()
        )
        job = enqueue(conn, state.guard, ids, requested_by_user=True)
    state.runner.notify()
    return job


@router.post("/assets/{asset_id}/accept", response_model=AssetSummary)
def accept(asset_id: str, request: Request, body: Review | None = None):
    state = runtime(request)
    result = move_asset(
        state.db,
        state.guard,
        asset_id,
        action="accept_review",
        options=body.model_dump(exclude_unset=True) if body else None,
    )
    state.runner.notify()
    return result


@router.post("/assets/{asset_id}/ignore", response_model=AssetSummary)
def ignore(asset_id: str, request: Request):
    state = runtime(request)
    with state.db.write() as conn:
        row = managed_asset(conn, state.guard, asset_id)
        conn.execute(
            update(assets)
            .where(assets.c.id == asset_id)
            .values(
                organize_status="ignored",
                organize_error=None,
                updated_at=utcnow(),
            )
        )
        transition(conn, asset_id, "CANCELLED")
        write_log(
            conn,
            row,
            "ignore",
            row["relative_path"],
            "user",
            "Keep the file in its current location.",
        )
        return summaries(
            conn, [managed_asset(conn, state.guard, asset_id)], state.guard.upload_root
        )[0]


@router.post("/assets/{asset_id}/undo", response_model=AssetSummary)
def undo(asset_id: str, request: Request):
    state = runtime(request)
    result = move_asset(state.db, state.guard, asset_id, action="undo")
    state.runner.notify()
    return result


@router.get("/assets/{asset_id}/logs")
def logs(asset_id: str, request: Request):
    state = runtime(request)
    with state.db.read() as conn:
        managed_asset(conn, state.guard, asset_id)
        rows = conn.execute(
            select(organize_logs)
            .where(
                organize_logs.c.asset_id == asset_id,
            )
            .order_by(organize_logs.c.created_at.desc(), organize_logs.c.id.desc())
        ).mappings()
        return {"items": [log_payload(log) for log in rows]}


@router.get("/health")
def health(request: Request):
    return runtime(request).runner.agy.health()


@router.get("/metrics", response_model=AgyMetrics)
def metrics(request: Request):
    with runtime(request).db.read() as conn:
        return agy_metrics(conn)
