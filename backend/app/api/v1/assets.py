from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from app.api.v1.dependencies import FileType, Page, PageSize, SourceID, TagIDs, runtime
from app.core.errors import ApiError
from app.core.multipart import upload_form
from app.models.tables import assets
from app.repositories.assets import (
    asset_query,
    asset_row,
    filters,
    page_response,
    paginate,
    summaries,
)
from app.schemas.input import AssetTags, BatchDelete, BatchTags, Category, OrganizeStatus
from app.schemas.output import (
    AssetContent,
    AssetDetail,
    AssetSummary,
    BatchDeleteResult,
    BatchUpdate,
    PageResponse,
    UploadResponse,
)
from app.services import assets as service
from app.services.deletions import delete_assets
from app.services.uploads import save_uploads

router = APIRouter(prefix="/assets", tags=["assets"])


@router.get("", response_model=PageResponse[AssetSummary])
def list_assets(
    request: Request,
    page: Page = 1,
    page_size: PageSize = 25,
    category: Category | None = None,
    file_type: FileType = None,
    source_id: SourceID = None,
    tag_ids: TagIDs = "",
    directory: Annotated[str | None, Query(max_length=4096)] = None,
    directory_prefix: Annotated[str | None, Query(max_length=4096)] = None,
    organize_status: OrganizeStatus | None = None,
    sort_by: Literal["name", "modified_at", "size_bytes", "created_at"] = "modified_at",
    sort_order: Literal["asc", "desc"] = "desc",
):
    sort = assets.c["filename" if sort_by == "name" else sort_by]
    query = (
        asset_query()
        .where(*filters(category, file_type, source_id, tag_ids))
        .order_by(
            sort.asc() if sort_order == "asc" else sort.desc(),
            assets.c.id,
        )
    )
    if directory is not None:
        query = query.where(assets.c.directory == directory)
    if directory_prefix:
        clean = directory_prefix.rstrip("/")
        query = query.where(
            (assets.c.directory == clean)
            | assets.c.directory.startswith(clean + "/", autoescape=True)
        )
    if organize_status is not None:
        query = query.where(assets.c.organize_status == organize_status)
    state = runtime(request)
    with state.db.read() as conn:
        rows, total = paginate(query, conn, page, page_size)
        return page_response(summaries(conn, rows, state.guard.upload_root), total, page, page_size)


@router.post("/batch/delete", response_model=BatchDeleteResult)
def delete_batch(body: BatchDelete, request: Request):
    state = runtime(request)
    count = delete_assets(state.db, state.guard, body.asset_ids)
    state.runner.notify()
    return {"deleted": count}


@router.post("/batch/tags", response_model=BatchUpdate)
def batch_tags(body: BatchTags, request: Request):
    with runtime(request).db.write() as conn:
        return service.batch_tags(conn, body.asset_ids, body.tag_id, body.action)


@router.post(
    "/upload",
    status_code=201,
    response_model=UploadResponse,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["files"],
                        "properties": {
                            "files": {
                                "type": "array",
                                "items": {"type": "string", "format": "binary"},
                            },
                            "subdir": {"type": "string"},
                        },
                    },
                },
            },
        },
    },
)
async def upload(request: Request):
    state = runtime(request)
    if state.config.upload_dir is None:
        raise ApiError(400, "UPLOAD_DISABLED", "File uploads are disabled.")

    form = await upload_form(request, state.config.max_bytes)
    try:
        parts = form.getlist("files")
        files = [part for part in parts if isinstance(part, UploadFile)]
        subdir = form.get("subdir")
        if (
            not files
            or len(files) != len(parts)
            or set(form) - {"files", "subdir"}
            or (subdir is not None and not isinstance(subdir, str))
        ):
            raise ApiError(
                400, "UPLOAD_INVALID_FORM", "Send one or more files and an optional folder."
            )
        result = await run_in_threadpool(
            save_uploads,
            state.db,
            state.guard,
            state.config.max_bytes,
            files,
            subdir,
        )
    finally:
        await form.close()
    state.runner.notify()
    return result


@router.get("/{asset_id}", response_model=AssetDetail)
def detail(asset_id: str, request: Request):
    state = runtime(request)
    with state.db.write() as conn:
        item = asset_row(conn, asset_id)
        with service.open_original(conn, state.guard, item):
            result = service.detail(conn, item, state.guard.upload_root)
        service.record_access(conn, asset_id)
        return result


@router.delete("/{asset_id}", status_code=204)
def delete_one(asset_id: str, request: Request):
    state = runtime(request)
    delete_assets(state.db, state.guard, [asset_id])
    state.runner.notify()
    return Response(status_code=204)


@router.get("/{asset_id}/content", response_model=AssetContent)
def content(asset_id: str, request: Request):
    state = runtime(request)
    with state.db.read() as conn:
        item = asset_row(conn, asset_id)
        with service.open_original(conn, state.guard, item):
            return service.content_payload(conn, item)


def file_response(asset_id: str, request: Request, kind: str):
    state = runtime(request)
    with state.db.read() as conn:
        return service.serve(
            conn, state.guard, asset_row(conn, asset_id), kind, request.headers.get("Range")
        )


@router.get("/{asset_id}/preview")
def preview(asset_id: str, request: Request):
    return file_response(asset_id, request, "preview")


@router.get("/{asset_id}/thumbnail")
def thumbnail(asset_id: str, request: Request):
    return file_response(asset_id, request, "thumbnail")


@router.get("/{asset_id}/download")
def download(asset_id: str, request: Request):
    return file_response(asset_id, request, "download")


@router.put("/{asset_id}/tags", response_model=AssetSummary)
def replace_tags(asset_id: str, body: AssetTags, request: Request):
    state = runtime(request)
    with state.db.write() as conn:
        return service.replace_tags(conn, asset_id, body.tag_ids, state.guard.upload_root)
