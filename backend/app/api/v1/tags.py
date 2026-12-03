from fastapi import APIRouter, Request
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from app.ai.embedding_jobs import refresh_photo_embeddings
from app.api.v1.dependencies import runtime
from app.core.errors import ApiError, missing
from app.database.engine import new_id, timestamp, utcnow
from app.models.tables import asset_tags, assets, data_sources, tags
from app.schemas.input import TagCreate, TagPatch
from app.schemas.output import Tag, TagList

router = APIRouter(prefix="/tags", tags=["tags"])


def tag_query():
    visible = asset_tags.join(assets).join(data_sources)
    counts = (
        select(
            asset_tags.c.tag_id,
            func.count().label("asset_count"),
        )
        .select_from(visible)
        .where(
            data_sources.c.enabled.is_(True),
        )
        .group_by(asset_tags.c.tag_id)
        .subquery()
    )
    return select(tags, func.coalesce(counts.c.asset_count, 0).label("asset_count")).join(
        counts,
        tags.c.id == counts.c.tag_id,
        isouter=True,
    )


def payload(row):
    return {**row, "created_at": timestamp(row["created_at"])}


def tag_row(conn, tag_id):
    row = conn.execute(tag_query().where(tags.c.id == tag_id)).mappings().first()
    if row is None:
        raise missing("tag")
    return row


@router.get("", response_model=TagList)
def list_tags(request: Request):
    with runtime(request).db.read() as conn:
        records = conn.execute(tag_query().order_by(tags.c.name, tags.c.id)).mappings()
        return {"items": [payload(record) for record in records]}


@router.post("", status_code=201, response_model=Tag)
def create_tag(body: TagCreate, request: Request):
    tag_id = new_id()
    try:
        with runtime(request).db.write() as conn:
            conn.execute(insert(tags).values(id=tag_id, **body.model_dump(), created_at=utcnow()))
            return payload(tag_row(conn, tag_id))
    except IntegrityError as exc:
        raise ApiError(409, "TAG_EXISTS", "A tag with that name already exists.") from exc


@router.patch("/{tag_id}", response_model=Tag)
def update_tag(tag_id: str, body: TagPatch, request: Request):
    try:
        with runtime(request).db.write() as conn:
            values = body.model_dump(exclude_unset=True)
            if values:
                conn.execute(update(tags).where(tags.c.id == tag_id).values(**values))
                if "name" in values:
                    refresh_photo_embeddings(
                        conn,
                        conn.scalars(
                            select(asset_tags.c.asset_id).where(asset_tags.c.tag_id == tag_id)
                        ).all(),
                    )
            return payload(tag_row(conn, tag_id))
    except IntegrityError as exc:
        raise ApiError(409, "TAG_EXISTS", "A tag with that name already exists.") from exc


@router.delete("/{tag_id}", status_code=204)
def delete_tag(tag_id: str, request: Request):
    with runtime(request).db.write() as conn:
        assigned = conn.scalars(
            select(asset_tags.c.asset_id).where(asset_tags.c.tag_id == tag_id)
        ).all()
        if not conn.execute(delete(tags).where(tags.c.id == tag_id)).rowcount:
            raise missing("tag")
        refresh_photo_embeddings(conn, assigned)
