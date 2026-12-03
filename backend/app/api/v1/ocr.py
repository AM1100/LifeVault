from fastapi import APIRouter, Request
from sqlalchemy import select

from app.ai import ocr_jobs
from app.api.v1.dependencies import runtime
from app.core.errors import ApiError
from app.models.tables import assets
from app.repositories import sources
from app.repositories.assets import asset_row, summaries
from app.schemas.input import Input
from app.schemas.output import AssetSummary, IndexJob

router = APIRouter(prefix="/ocr", tags=["ocr"])


class OcrBatch(Input):
    source_id: str | None = None


class OcrOverview(Input):
    engine: str
    available: bool
    counts: dict[str, int]
    candidates: list[AssetSummary]


@router.get("/status", response_model=OcrOverview)
def status(request: Request):
    state = runtime(request)
    with state.db.read() as conn:
        eligible = ocr_jobs.eligible(select(assets), candidates=True)
        rows = (
            conn.execute(eligible.order_by(assets.c.modified_at.desc(), assets.c.id).limit(100))
            .mappings()
            .all()
        )
        return {
            "engine": "rapidocr-onnxruntime",
            "available": ocr_jobs.available(conn),
            "counts": ocr_jobs.counts(conn),
            "candidates": summaries(conn, rows, state.guard.upload_root),
        }


@router.post("/assets/{asset_id}", status_code=202, response_model=IndexJob)
def enqueue_one(asset_id: str, request: Request):
    state = runtime(request)
    with state.db.write() as conn:
        asset = asset_row(conn, asset_id)
        if asset["extension"] not in ocr_jobs.SUPPORTED or asset["index_status"] != "indexed":
            raise ApiError(400, "OCR_UNSUPPORTED", "OCR requires an indexed PDF or image.")
        job = ocr_jobs.enqueue(conn, asset["source_id"], [asset_id])
    state.runner.notify()
    return job


@router.post("/batch", status_code=202, response_model=IndexJob)
def enqueue_batch(request: Request, body: OcrBatch | None = None):
    state = runtime(request)
    source_id = body.source_id if body else None
    with state.db.write() as conn:
        if source_id is not None:
            sources.require_enabled(sources.row(conn, source_id))
        candidates = ocr_jobs.pending_targets(conn, source_id)
        if not candidates:
            raise ApiError(409, "OCR_NO_CANDIDATES", "No indexed files need OCR.")
        job = ocr_jobs.enqueue(conn, candidates[0].source_id, [row.id for row in candidates])
    state.runner.notify()
    return job
