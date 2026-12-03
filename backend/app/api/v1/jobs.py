from fastapi import APIRouter, Request

from app.api.v1.dependencies import Page, PageSize, SourceID, runtime
from app.core.errors import ApiError
from app.models.tables import index_jobs
from app.repositories import jobs, sources
from app.repositories.assets import page_response, paginate
from app.schemas.input import JobStatus, JobType
from app.schemas.output import IndexJob, PageResponse

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("", response_model=PageResponse[IndexJob])
def list_jobs(
    request: Request,
    status: JobStatus | None = None,
    job_type: JobType | None = None,
    source_id: SourceID = None,
    page: Page = 1,
    page_size: PageSize = 25,
):
    query = jobs.query().order_by(index_jobs.c.created_at.desc(), index_jobs.c.id)
    if status:
        query = query.where(index_jobs.c.status == status)
    if job_type:
        query = query.where(index_jobs.c.job_type == job_type)
    if source_id:
        query = query.where(index_jobs.c.source_id == source_id)
    with runtime(request).db.read() as conn:
        rows, total = paginate(query, conn, page, page_size)
        return page_response([jobs.payload(job) for job in rows], total, page, page_size)


@router.get("/{job_id}", response_model=IndexJob)
def get_job(job_id: str, request: Request):
    with runtime(request).db.read() as conn:
        return jobs.payload(jobs.row(conn, job_id))


@router.post("/{job_id}/cancel", response_model=IndexJob)
def cancel(job_id: str, request: Request):
    with runtime(request).db.write() as conn:
        return jobs.cancel(conn, job_id)


@router.post("/{job_id}/retry", status_code=202, response_model=IndexJob)
def retry(job_id: str, request: Request):
    state = runtime(request)
    with state.db.write() as conn:
        previous = jobs.row(conn, job_id)
        if previous["status"] not in {"failed", "cancelled"}:
            raise ApiError(
                409, "JOB_NOT_RETRYABLE", "Only failed or cancelled jobs can be retried."
            )
        source = sources.row(conn, previous["source_id"])
        sources.require_enabled(source)
        job = jobs.queue(
            conn, previous["source_id"], previous["mode"], job_type=previous["job_type"]
        )
        if previous["job_type"] == "ocr":
            jobs.transfer_ocr_targets(conn, job_id, job["id"])
    state.runner.notify()
    return job


@router.post("/{job_id}/pause", response_model=IndexJob)
def pause(job_id: str, request: Request):
    with runtime(request).db.write() as conn:
        return jobs.pause(conn, job_id)


@router.post("/{job_id}/resume", response_model=IndexJob)
def resume(job_id: str, request: Request):
    state = runtime(request)
    with state.db.write() as conn:
        previous = jobs.row(conn, job_id)
        sources.require_enabled(sources.row(conn, previous["source_id"]))
        job = jobs.resume(conn, job_id)
    state.runner.notify()
    return job
