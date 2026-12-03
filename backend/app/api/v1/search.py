from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import delete, insert, select

from app.api.v1.dependencies import FileType, Page, PageSize, SourceID, TagIDs, runtime
from app.core.errors import ApiError
from app.database.engine import new_id, timestamp, utcnow
from app.models.tables import assets, search_history
from app.repositories.assets import filters
from app.repositories.settings import preferences
from app.schemas.input import Category, SearchMode, parse_date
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
    mode: SearchMode = "hybrid",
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
        result = search(
            conn,
            query,
            conditions,
            page,
            page_size,
            state.guard.upload_root,
            mode=mode,
            models=state.runner.text_models,
        )
    with state.db.write() as conn:
        if preferences(conn)["search_history_enabled"]:
            conn.execute(
                insert(search_history).values(
                    id=new_id(),
                    query=query,
                    mode=mode,
                    result_count=result["total"],
                    created_at=utcnow(),
                )
            )
            older = (
                select(search_history.c.id)
                .order_by(
                    search_history.c.created_at.desc(),
                    search_history.c.id.desc(),
                )
                .offset(200)
            )
            conn.execute(delete(search_history).where(search_history.c.id.in_(older)))
    return result


@router.get("/search/history")
def history(request: Request):
    with runtime(request).db.read() as conn:
        rows = conn.execute(
            select(search_history).order_by(
                search_history.c.created_at.desc(),
                search_history.c.id.desc(),
            )
        ).mappings()
        return {"items": [{**row, "created_at": timestamp(row["created_at"])} for row in rows]}


@router.delete("/search/history", status_code=204)
def clear_history(request: Request):
    with runtime(request).db.write() as conn:
        conn.execute(delete(search_history))
    return Response(status_code=204)
