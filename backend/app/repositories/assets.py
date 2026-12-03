import json
from collections import defaultdict
from pathlib import Path

from sqlalchemy import bindparam, delete, func, insert, select, text, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.core.errors import missing
from app.database.engine import timestamp
from app.models.tables import asset_contents, asset_tags, assets, data_sources, tags
from app.search.tokenizer import segment
from app.search.vectors import invalidate


def asset_query():
    return select(assets).join(data_sources).where(data_sources.c.enabled.is_(True))


def asset_row(conn, asset_id: str):
    row = conn.execute(asset_query().where(assets.c.id == asset_id)).mappings().first()
    if row is None:
        raise missing("asset")
    return row


def filters(
    category: str | None,
    file_type: str | None,
    source_id: str | None,
    tag_ids: str,
) -> list:
    result = [data_sources.c.enabled.is_(True)]
    if category:
        result.append(assets.c.category == category)
    if file_type:
        normalized = file_type.casefold()
        result.append(
            assets.c.mime_type == normalized
            if "/" in normalized
            else assets.c.extension == "." + normalized.lstrip(".")
        )
    if source_id:
        result.append(assets.c.source_id == source_id)
    ids = set(tag_id.strip() for tag_id in tag_ids.split(",") if tag_id.strip())
    if ids:
        tagged = (
            select(asset_tags.c.asset_id)
            .where(
                asset_tags.c.tag_id.in_(ids),
            )
            .group_by(asset_tags.c.asset_id)
            .having(func.count() == len(ids))
        )
        result.append(assets.c.id.in_(tagged))
    return result


def upload_source_id(conn, upload_root: Path | None) -> str | None:
    if upload_root is None:
        return None
    return conn.scalar(
        select(data_sources.c.id).where(data_sources.c.root_path == str(upload_root))
    )


def summary(row, assigned: list[dict], deletable: bool) -> dict:
    return {
        **{
            key: row[key]
            for key in (
                "id",
                "source_id",
                "filename",
                "relative_path",
                "directory",
                "extension",
                "mime_type",
                "category",
                "size_bytes",
                "sha256",
                "index_status",
                "extraction_status",
                "summary",
                "summary_source",
                "organize_status",
                "suggested_folder",
                "suggested_summary",
                "organize_confidence",
                "organize_reason",
                "organize_error",
            )
        },
        "modified_at": timestamp(row["modified_at"]),
        "has_thumbnail": row["thumbnail_path"] is not None,
        "tags": assigned,
        "deletable": deletable,
        "suggested_tags": json.loads(row["suggested_tags_json"]),
        "organized_at": timestamp(row["organized_at"]),
    }


def summaries(conn, rows, upload_root: Path | None = None) -> list[dict]:
    grouped = defaultdict(list)
    if rows:
        query = (
            select(
                asset_tags.c.asset_id,
                tags.c.id,
                tags.c.name,
                tags.c.color,
                asset_tags.c.source,
            )
            .join(tags)
            .where(asset_tags.c.asset_id.in_([row["id"] for row in rows]))
        )
        for asset_id, tag_id, name, color, source in conn.execute(
            query.order_by(tags.c.name, tags.c.id)
        ):
            grouped[asset_id].append({"id": tag_id, "name": name, "color": color, "source": source})
    writable_source = upload_source_id(conn, upload_root) if rows else None
    return [summary(row, grouped[row["id"]], row["source_id"] == writable_source) for row in rows]


def paginate(query, conn, page: int, size: int):
    total = conn.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    items = conn.execute(query.offset((page - 1) * size).limit(size)).mappings().all()
    return items, total


def page_response(items: list, total: int, page: int, size: int):
    return {"items": items, "total": total, "page": page, "page_size": size}


def put_indexed_asset(conn, previous, values: dict, extraction, segmented: dict) -> None:
    asset_id = values["id"]
    prior = None
    if previous:
        prior = (
            conn.execute(select(asset_contents).where(asset_contents.c.asset_id == asset_id))
            .mappings()
            .first()
        )
    same_file = previous and values["sha256"] and previous["sha256"] == values["sha256"]
    preserve_ocr = same_file and prior and prior["ocr_status"] == "completed"
    if preserve_ocr and prior["raw_text"].strip():
        values["extraction_status"] = "ok"
    if previous:
        conn.execute(update(assets).where(assets.c.id == asset_id).values(**values))
    else:
        conn.execute(insert(assets).values(**values))

    if preserve_ocr:
        segmented["content_seg"] = prior["segmented_text"]
    else:
        pages = json.dumps(extraction.pages, ensure_ascii=False) if extraction.pages else None
        changed = (
            not same_file
            or not prior
            or prior["raw_text"] != extraction.text
            or prior["pages_json"] != pages
        )
        if changed:
            invalidate(conn, asset_id)
        body = {
            "asset_id": asset_id,
            "raw_text": extraction.text,
            "segmented_text": segmented["content_seg"],
            "pages_json": pages,
            "char_count": len(extraction.text),
            "updated_at": values["updated_at"],
        }
        if not same_file:
            body.update(
                text_source="native", ocr_status="none", ocr_error=None, ocr_updated_at=None
            )
        stmt = sqlite_insert(asset_contents).values(**body)
        conn.execute(stmt.on_conflict_do_update(index_elements=["asset_id"], set_=body))
    sync_fts(conn, asset_id, segmented, replace=bool(previous))


def sync_fts(conn, asset_id: str, segmented: dict, *, replace: bool = True) -> None:
    description = conn.scalar(select(assets.c.summary).where(assets.c.id == asset_id))
    if description:
        segmented = {
            **segmented,
            "content_seg": f"{segmented['content_seg']} {segment(description)}",
        }
    if replace:
        conn.execute(text("DELETE FROM assets_fts WHERE asset_id = :id"), {"id": asset_id})
    conn.execute(
        text(
            "INSERT INTO assets_fts(asset_id, filename_seg, path_seg, content_seg) "
            "VALUES (:asset_id, :filename_seg, :path_seg, :content_seg)",
        ),
        {"asset_id": asset_id, **segmented},
    )


def rows_for_deletion(conn, ids: list[str]):
    rows = conn.execute(select(assets).where(assets.c.id.in_(ids))).mappings().all()
    if len(rows) != len(ids):
        raise missing("asset")
    return rows


def remove_assets(conn, ids: list[str]) -> None:
    for offset in range(0, len(ids), 500):
        batch = ids[offset : offset + 500]
        conn.execute(
            text("DELETE FROM assets_fts WHERE asset_id IN :ids").bindparams(
                bindparam("ids", expanding=True),
            ),
            {"ids": batch},
        )
        conn.execute(delete(assets).where(assets.c.id.in_(batch)))


def clear_source_search_index(conn, source_id: str) -> None:
    conn.execute(
        text(
            "DELETE FROM assets_fts WHERE asset_id IN (SELECT id FROM assets WHERE source_id = :id)"
        ),
        {"id": source_id},
    )


def utf8_filename(relative: str) -> tuple[str, str, str]:
    path = Path(relative)
    return (
        path.name,
        "" if path.parent == Path(".") else path.parent.as_posix(),
        path.suffix.lower(),
    )
