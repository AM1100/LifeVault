from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.api.v1.dependencies import FileType, Page, PageSize, SourceID, TagIDs, runtime
from app.core.errors import ApiError
from app.models.tables import assets
from app.repositories.assets import filters
from app.schemas.input import Category, parse_date
from app.schemas.output import SearchResponse
from app.search.engine import search

router = APIRouter(tags=["search"])


@router.get("/search", response_model=SearchResponse)
def search_assets(
    request: Request,
    q: Annotated[str, Query(min_length=1, max_length=256)],
    category: Category | None = None,
    file_type: FileType = None,
    source_id: SourceID = None,
    tag_ids: TagIDs = "",
    date_from: Annotated[str | None, Query(max_length=35)] = None,
    date_to: Annotated[str | None, Query(max_length=35)] = None,
    page: Page = 1,
    page_size: PageSize = 20,
):
    query = q.strip()
    if not query:
        raise ApiError(422, "INVALID_QUERY", "Enter a search query.")
    conditions = filters(category, file_type, source_id, tag_ids)
    try:
        start = parse_date(date_from, False) if date_from else None
        end = parse_date(date_to, True) if date_to else None
        if start and end and start > end:
            raise ValueError
    except (ValueError, OverflowError) as exc:
        raise ApiError(422, "INVALID_DATE_RANGE", "Provide a valid ISO date range.") from exc
    if start:
        conditions.append(assets.c.modified_at >= start)
    if end:
        conditions.append(assets.c.modified_at <= end)
    state = runtime(request)
    with state.db.read() as conn:
        return search(conn, query, conditions, page, page_size, state.guard.upload_root)
