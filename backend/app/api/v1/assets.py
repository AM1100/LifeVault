from typing import Literal

from fastapi import APIRouter, Request

from app.api.v1.dependencies import FileType, Page, PageSize, SourceID, TagIDs, runtime
from app.models.tables import assets
from app.repositories.assets import (
    asset_query,
    asset_row,
    filters,
    page_response,
    paginate,
    summaries,
)
from app.schemas.input import AssetTags, BatchTags, Category
from app.schemas.output import AssetContent, AssetDetail, AssetSummary, BatchUpdate, PageResponse
from app.services import assets as service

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
    with runtime(request).db.read() as conn:
        rows, total = paginate(query, conn, page, page_size)
        return page_response(summaries(conn, rows), total, page, page_size)


@router.post("/batch/tags", response_model=BatchUpdate)
def batch_tags(body: BatchTags, request: Request):
    with runtime(request).db.write() as conn:
        return service.batch_tags(conn, body.asset_ids, body.tag_id, body.action)


@router.get("/{asset_id}", response_model=AssetDetail)
def detail(asset_id: str, request: Request):
    state = runtime(request)
    with state.db.write() as conn:
        item = asset_row(conn, asset_id)
        with service.open_original(conn, state.guard, item):
            result = service.detail(conn, item)
        service.record_access(conn, asset_id)
        return result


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
    with runtime(request).db.write() as conn:
        return service.replace_tags(conn, asset_id, body.tag_ids)
