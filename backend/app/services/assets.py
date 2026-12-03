import json
import os
import re
from urllib.parse import quote

from sqlalchemy import delete, insert, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from starlette.responses import StreamingResponse

from app.ai.embedding_jobs import refresh_photo_embeddings
from app.core.errors import ApiError, missing
from app.database.engine import new_id, timestamp, utcnow
from app.extractors.formats import IMAGE_TYPES
from app.models.tables import access_history, asset_contents, asset_tags, assets, data_sources, tags
from app.repositories import sources
from app.repositories.assets import asset_row, summaries

CHUNK_SIZE = 256 * 1024


class FileStream(StreamingResponse):
    def __init__(self, file, content_type: str, disposition: str, range_header: str | None):
        self.file = file
        try:
            size = os.fstat(file.fileno()).st_size
            start, end = self.resolve_range(range_header, size)
            file.seek(start)
            length = end - start + 1
            headers = {
                "Content-Disposition": disposition,
                "Content-Length": str(length),
                "Accept-Ranges": "bytes",
            }
            if range_header:
                headers["Content-Range"] = f"bytes {start}-{end}/{size}"
            super().__init__(
                self.chunks(length),
                status_code=206 if range_header else 200,
                media_type=content_type,
                headers=headers,
            )
        except BaseException:
            file.close()
            raise

    @staticmethod
    def resolve_range(header: str | None, size: int) -> tuple[int, int]:
        if not header:
            return 0, size - 1
        match = re.fullmatch(r"bytes=(\d{0,20})-(\d{0,20})", header)
        if match and size:
            first, last = match.groups()
            if first:
                start = int(first)
                end = min(int(last), size - 1) if last else size - 1
                if start <= end:
                    return start, end
            elif last and int(last):
                return max(0, size - int(last)), size - 1
        raise ApiError(
            416,
            "RANGE_NOT_SATISFIABLE",
            "The requested byte range is unavailable.",
            headers={"Content-Range": f"bytes */{size}"},
        )

    def chunks(self, length):
        while length and (data := self.file.read(min(length, CHUNK_SIZE))):
            length -= len(data)
            yield data

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.file.close()


def disposition(name: str, inline: bool) -> str:
    safe_name = re.sub(r'[\x00-\x1f\x7f"\\/]', "_", name)
    ascii_name = re.sub(r"[^A-Za-z0-9 ._-]", "_", safe_name)
    kind = "inline" if inline else "attachment"
    encoded = quote(safe_name, safe="")
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded}"


def open_original(conn, guard, asset):
    source = sources.row(conn, asset["source_id"])
    root, patterns = sources.policy(conn, guard, source)
    return guard.open_asset(root, asset["relative_path"], patterns)


def content_payload(conn, asset):
    body = (
        conn.execute(
            select(asset_contents).where(
                asset_contents.c.asset_id == asset["id"],
            )
        )
        .mappings()
        .first()
    )
    meta = json.loads(asset["metadata_json"])
    status = asset["extraction_status"]
    return {
        "content": body["raw_text"] if body else "",
        "truncated": meta.get("truncated", False),
        "page_count": meta.get("page_count", 1),
        "extraction_status": "no_text_extracted" if status == "unsupported" else status,
    }


def detail(conn, asset, upload_root=None):
    metadata = json.loads(asset["metadata_json"])
    content = content_payload(conn, asset)
    ocr = (
        conn.execute(
            select(
                asset_contents.c.text_source,
                asset_contents.c.ocr_status,
                asset_contents.c.ocr_error,
            ).where(asset_contents.c.asset_id == asset["id"])
        )
        .mappings()
        .first()
    )
    metadata.pop("truncated", None)
    metadata.pop("_ctime_ns", None)
    return {
        **summaries(conn, [asset], upload_root)[0],
        "metadata": metadata,
        "page_count": metadata.get("page_count"),
        "exif": metadata.get("exif"),
        "error_message": asset["error_message"],
        "content_summary": content["content"][:240],
        **(ocr or {}),
        "created_at": timestamp(asset["created_at"]),
        "updated_at": timestamp(asset["updated_at"]),
    }


def record_access(conn, asset_id):
    conn.execute(
        insert(access_history).values(id=new_id(), asset_id=asset_id, accessed_at=utcnow())
    )


def serve(conn, guard, item, kind, range_header):
    mime_type = item["mime_type"]
    is_image = mime_type in IMAGE_TYPES.values()
    if kind == "preview" and not (is_image or mime_type == "application/pdf"):
        raise ApiError(
            415, "PREVIEW_UNSUPPORTED", "Inline preview is available for PDF and images."
        )
    if kind == "thumbnail":
        name = item["thumbnail_path"]
        if not is_image or not name:
            raise missing("thumbnail")
        with open_original(conn, guard, item):
            file = guard.open_thumbnail(name)
        mime_type = "image/webp" if name.endswith(".webp") else "image/png"
        return FileStream(file, mime_type, disposition(name, True), range_header)
    file = open_original(conn, guard, item)
    return FileStream(
        file, mime_type, disposition(item["filename"], kind == "preview"), range_header
    )


def verify_tags(conn, ids: set[str]):
    if ids and set(conn.scalars(select(tags.c.id).where(tags.c.id.in_(ids)))) != ids:
        raise missing("tag")


def replace_tags(conn, asset_id: str, ids: list[str], upload_root=None):
    asset = asset_row(conn, asset_id)
    distinct = set(ids)
    verify_tags(conn, distinct)
    previous = set(conn.scalars(select(asset_tags.c.tag_id).where(asset_tags.c.asset_id == asset_id)))
    conn.execute(delete(asset_tags).where(asset_tags.c.asset_id == asset_id))
    if distinct:
        conn.execute(
            insert(asset_tags), [{"asset_id": asset_id, "tag_id": tag} for tag in distinct]
        )
    if distinct != previous:
        refresh_photo_embeddings(conn, [asset_id])
    return summaries(conn, [asset], upload_root)[0]


def batch_tags(conn, ids: list[str], tag_id: str, action: str):
    verify_tags(conn, {tag_id})
    distinct = set(ids)
    found = set(
        conn.scalars(
            select(assets.c.id)
            .join(data_sources)
            .where(
                data_sources.c.enabled.is_(True),
                assets.c.id.in_(distinct),
            ),
        )
    )
    if found != distinct:
        raise missing("asset")
    if action == "add":
        changed = conn.execute(
            sqlite_insert(asset_tags).on_conflict_do_nothing(),
            [{"asset_id": item, "tag_id": tag_id} for item in sorted(distinct)],
        )
    else:
        changed = conn.execute(
            delete(asset_tags).where(
                asset_tags.c.asset_id.in_(distinct),
                asset_tags.c.tag_id == tag_id,
            )
        )
    if changed.rowcount:
        refresh_photo_embeddings(conn, distinct)
    return {"updated": changed.rowcount}
