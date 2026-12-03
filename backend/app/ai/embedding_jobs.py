from sqlalchemy import select, update

from app.ai.embedder import BUILTIN_ID
from app.core.errors import ApiError
from app.database.engine import utcnow
from app.models.tables import ai_models, asset_contents, assets, index_jobs
from app.repositories import jobs, sources
from app.search.vectors import chunks, has_vector, store


def queue_new_embeddings(conn, source_id):
    enabled = conn.scalar(select(ai_models.c.enabled).where(ai_models.c.id == BUILTIN_ID))
    if enabled and conn.scalar(
        select(assets.c.id)
        .join(asset_contents)
        .where(
            assets.c.source_id == source_id,
            assets.c.index_status == "indexed",
            asset_contents.c.char_count > 0,
            ~has_vector(assets.c.id, BUILTIN_ID),
        )
        .limit(1)
    ):
        jobs.queue(conn, source_id, "incremental", job_type="embed_text")


def run_embeddings(runner, job, check_cancel):
    source_id = job["source_id"]
    job_id = job["id"]
    with runner.db.read() as conn:
        sources.require_enabled(sources.row(conn, source_id))
        selected = runner.text_models.enabled(conn)
        ids = list(
            conn.scalars(
                select(assets.c.id)
                .join(asset_contents)
                .where(
                    assets.c.source_id == source_id,
                    assets.c.index_status == "indexed",
                    asset_contents.c.char_count > 0,
                )
            )
        )
    if not selected:
        raise ApiError(409, "EMBEDDING_DISABLED", "No text embedding model is enabled.")
    for count, asset_id in enumerate(ids, 1):
        check_cancel()
        with runner.db.read() as conn:
            content = (
                conn.execute(
                    select(asset_contents).where(
                        asset_contents.c.asset_id == asset_id,
                    )
                )
                .mappings()
                .first()
            )
            present = conn.scalar(select(has_vector(asset_id, selected[0])))
        if content is not None and (job["mode"] == "full" or not present):
            pieces = list(chunks(content["raw_text"], content["pages_json"]))
            if pieces:
                vectors = build_vectors(runner, selected, pieces, check_cancel)
                with runner.db.write() as conn:
                    runner.scanner.require_running(conn, job_id)
                    current = conn.scalar(
                        select(asset_contents.c.updated_at).where(
                            asset_contents.c.asset_id == asset_id,
                        )
                    )
                    if current == content["updated_at"]:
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
