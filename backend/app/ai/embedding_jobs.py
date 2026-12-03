from sqlalchemy import and_, func, or_, select, update

from app.ai.embedder import BUILTIN_ID
from app.core.errors import ApiError
from app.database.engine import utcnow
from app.models.tables import (
    ai_models,
    asset_contents,
    asset_tags,
    assets,
    data_sources,
    index_jobs,
    tags,
)
from app.repositories import jobs, sources
from app.search.vectors import chunks, has_vector, invalidate, store

PHOTO_DESCRIPTION = "图片摘要："
PHOTO_TAGS = "图片标签："


def photo_has_metadata():
    return and_(
        assets.c.category == "images",
        or_(
            func.length(func.trim(func.coalesce(assets.c.summary, ""))) > 0,
            select(asset_tags.c.asset_id).where(asset_tags.c.asset_id == assets.c.id).exists(),
        ),
    )


def eligible_embeddings():
    return (
        select(assets.c.id)
        .outerjoin(asset_contents)
        .where(
            assets.c.index_status == "indexed",
            or_(asset_contents.c.char_count > 0, photo_has_metadata()),
        )
    )


def existing_vector(model_id):
    metadata = photo_has_metadata()
    # Photo metadata occupies the first chunk. Older OCR-only vectors must be rebuilt.
    return or_(
        and_(metadata, has_vector(assets.c.id, model_id, prefixes=(PHOTO_DESCRIPTION, PHOTO_TAGS))),
        and_(~metadata, has_vector(assets.c.id, model_id)),
    )


def auto_embed_enabled(conn):
    return conn.scalar(select(ai_models.c.enabled).where(ai_models.c.id == BUILTIN_ID))


def queue_new_embeddings(conn, source_id):
    if auto_embed_enabled(conn) and conn.scalar(
        eligible_embeddings()
        .where(
            assets.c.source_id == source_id,
            ~existing_vector(BUILTIN_ID),
        )
        .limit(1)
    ):
        jobs.queue(conn, source_id, "incremental", job_type="embed_text")


def queue_photo_backfill(conn):
    if not auto_embed_enabled(conn):
        return
    source_ids = conn.scalars(
        eligible_embeddings()
        .with_only_columns(assets.c.source_id)
        .join(data_sources, data_sources.c.id == assets.c.source_id)
        .where(data_sources.c.enabled.is_(True), photo_has_metadata(), ~existing_vector(BUILTIN_ID))
        .distinct()
    ).all()
    for source_id in source_ids:
        jobs.queue(conn, source_id, "incremental", job_type="embed_text")


def photo_description(conn, asset):
    if asset["category"] != "images":
        return ""
    names = conn.scalars(
        select(tags.c.name)
        .join(asset_tags)
        .where(asset_tags.c.asset_id == asset["id"])
        .order_by(tags.c.name)
    ).all()
    summary = (asset["summary"] or "").strip()
    return "\n".join(
        part
        for part in (
            f"{PHOTO_DESCRIPTION}{summary}" if summary else "",
            f"{PHOTO_TAGS}{'、'.join(names)}" if names else "",
        )
        if part
    )


def refresh_photo_embeddings(conn, asset_ids):
    if not asset_ids:
        return
    images = conn.execute(
        select(assets.c.id, assets.c.source_id).where(
            assets.c.id.in_(asset_ids), assets.c.category == "images"
        )
    ).all()
    for asset_id, _ in images:
        invalidate(conn, asset_id)
    for source_id in sorted({item.source_id for item in images}):
        queue_new_embeddings(conn, source_id)


def embedding_input(conn, asset_id):
    row = (
        conn.execute(
            select(
                assets.c.id,
                assets.c.category,
                assets.c.summary,
                asset_contents.c.raw_text,
                asset_contents.c.pages_json,
                asset_contents.c.updated_at,
            )
            .outerjoin(asset_contents)
            .where(assets.c.id == asset_id, assets.c.index_status == "indexed")
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    return (
        row["updated_at"],
        photo_description(conn, row),
        row["raw_text"] or "",
        row["pages_json"],
    )


def run_embeddings(runner, job, check_cancel):
    source_id = job["source_id"]
    job_id = job["id"]
    with runner.db.read() as conn:
        sources.require_enabled(sources.row(conn, source_id))
        selected = runner.text_models.enabled(conn)
        ids = list(conn.scalars(eligible_embeddings().where(assets.c.source_id == source_id)))
    if not selected:
        raise ApiError(409, "EMBEDDING_DISABLED", "No text embedding model is enabled.")
    for count, asset_id in enumerate(ids, 1):
        check_cancel()
        with runner.db.read() as conn:
            content = embedding_input(conn, asset_id)
            present = conn.scalar(
                select(existing_vector(selected[0]))
                .select_from(assets)
                .where(assets.c.id == asset_id)
            )
        if content is not None and (job["mode"] == "full" or not present):
            _, description, raw, pages = content
            pieces = [*chunks(description, None), *chunks(raw, pages)]
            if pieces:
                vectors = build_vectors(runner, selected, pieces, check_cancel)
                with runner.db.write() as conn:
                    runner.scanner.require_running(conn, job_id)
                    if embedding_input(conn, asset_id) == content:
                        store(conn, asset_id, vectors[0], pieces, vectors[1])
        with runner.db.write() as conn:
            runner.scanner.require_running(conn, job_id)
            conn.execute(
                update(index_jobs)
                .where(index_jobs.c.id == job_id)
                .values(
                    status="parsing",
                    total_files=len(ids),
                    processed_files=count,
                    succeeded_files=count,
                )
            )
    with runner.db.write() as conn:
        runner.scanner.require_running(conn, job_id)
        conn.execute(
            update(index_jobs)
            .where(index_jobs.c.id == job_id)
            .values(
                status="completed",
                finished_at=utcnow(),
            )
        )


def build_vectors(runner, selected, pieces, check_cancel):
    import numpy as np

    matrices = []
    model_id = None
    for offset in range(0, len(pieces), 32):
        check_cancel()
        vectors = runner.text_models.embed(
            selected if model_id is None else [model_id],
            [text for _, text in pieces[offset : offset + 32]],
        )
        if vectors is None:
            raise ApiError(
                409, "EMBEDDING_UNAVAILABLE", "The enabled embedding model is unavailable."
            )
        model_id, matrix = vectors
        matrices.append(matrix)
    return model_id, np.concatenate(matrices)
