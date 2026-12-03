import os

from fastapi import APIRouter, Request

from app.api.v1.dependencies import runtime
from app.core.source_mount import MountProblem, access_problem, source_mount
from app.repositories import sources
from app.schemas.output import StorageSourceStatus

router = APIRouter(prefix="/storage", tags=["storage"])


@router.get("/status")
def status(request: Request) -> dict[str, list[StorageSourceStatus]]:
    state = runtime(request)
    with state.db.read() as conn:
        rows = sources.listing(conn)
    return {"items": [status_for(state.guard, row) for row in rows]}


def status_for(guard, row) -> StorageSourceStatus:
    total, used, free = None, None, None
    current, error = row["status"], row["last_error"]
    try:
        with source_mount(guard, row["root_path"], row["require_sentinel"]) as (_, directory):
            info = os.statvfs(directory)
        total = info.f_blocks * info.f_frsize
        used = (info.f_blocks - info.f_bfree) * info.f_frsize
        free = info.f_bavail * info.f_frsize
    except (MountProblem, OSError) as exc:
        problem = exc if isinstance(exc, MountProblem) else access_problem(exc)
        current, error = problem.source_status, problem.message
    return StorageSourceStatus(
        source_id=row["id"],
        name=row["name"],
        root_path=row["root_path"],
        status=current,
        require_sentinel=row["require_sentinel"],
        last_error=error,
        asset_count=row["asset_count"],
        last_scanned_at=row["last_scanned_at"],
        total_bytes=total,
        used_bytes=used,
        free_bytes=free,
    )
