import json
from hashlib import sha256

from sqlalchemy import delete, insert, or_, select

from app.database.engine import new_id, utcnow
from app.models.tables import asset_chunks, asset_embeddings, assets

CHUNK_LENGTH = 500
OVERLAP = 80
MIN_COSINE = 0.15
TOP_K = 60


def chunks(text, pages_json):
    pages = json.loads(pages_json) if pages_json else [{"page": None, "text": text}]
    for page in pages:
        value = page["text"].strip()
        for start in range(0, len(value), CHUNK_LENGTH - OVERLAP):
            yield page["page"], value[start : start + CHUNK_LENGTH]
            if start + CHUNK_LENGTH >= len(value):
                break


def invalidate(conn, asset_id):
    conn.execute(delete(asset_embeddings).where(asset_embeddings.c.asset_id == asset_id))
    conn.execute(delete(asset_chunks).where(asset_chunks.c.asset_id == asset_id))


def has_vector(asset_id, model_id, *, prefixes=()):
    query = select(asset_embeddings.c.id).where(
        asset_embeddings.c.asset_id == asset_id,
        asset_embeddings.c.model_id == model_id,
        asset_embeddings.c.modality == "text",
    )
    if prefixes:
        query = query.join(asset_chunks, asset_chunks.c.id == asset_embeddings.c.chunk_id).where(
            asset_chunks.c.chunk_index == 0,
            or_(
                *(
                    asset_chunks.c.text_content.startswith(prefix, autoescape=True)
                    for prefix in prefixes
                )
            ),
        )
    return query.exists()


def store(conn, asset_id, model_id, pieces, matrix):
    stored = conn.execute(
        select(asset_chunks.c.id, asset_chunks.c.page_number, asset_chunks.c.text_content)
        .where(asset_chunks.c.asset_id == asset_id)
        .order_by(asset_chunks.c.chunk_index)
    ).all()
    existing = [row.id for row in stored]
    now = utcnow()
    if [(row.page_number, row.text_content) for row in stored] != pieces:
        invalidate(conn, asset_id)
        existing = [new_id() for _ in pieces]
        conn.execute(
            insert(asset_chunks),
            [
                {
                    "id": chunk_id,
                    "asset_id": asset_id,
                    "chunk_index": i,
                    "page_number": page,
                    "text_content": text,
                    "content_hash": sha256(text.encode()).hexdigest(),
                    "created_at": now,
                }
                for i, (chunk_id, (page, text)) in enumerate(zip(existing, pieces, strict=True))
            ],
        )
    conn.execute(
        delete(asset_embeddings).where(
            asset_embeddings.c.asset_id == asset_id,
            asset_embeddings.c.model_id == model_id,
        )
    )
    rows = []
    for chunk_id, (_, text), vector in zip(existing, pieces, matrix, strict=True):
        if vector.any():
            rows.append(
                {
                    "id": new_id(),
                    "asset_id": asset_id,
                    "chunk_id": chunk_id,
                    "model_id": model_id,
                    "modality": "text",
                    "dim": len(vector),
                    "vector_blob": vector.astype("<f4", copy=False).tobytes(),
                    "content_hash": sha256(text.encode()).hexdigest(),
                    "created_at": now,
                }
            )
    if rows:
        conn.execute(insert(asset_embeddings), rows)


def nearest(conn, base, model_id, query_vector):
    import numpy as np

    eligible = base.with_only_columns(assets.c.id).subquery()
    cursor = conn.execute(
        select(
            asset_embeddings.c.asset_id,
            asset_embeddings.c.chunk_id,
            asset_embeddings.c.vector_blob,
        )
        .join(eligible, eligible.c.id == asset_embeddings.c.asset_id)
        .where(
            asset_embeddings.c.model_id == model_id,
            asset_embeddings.c.modality == "text",
            asset_embeddings.c.dim == len(query_vector),
        )
    )
    best = {}
    available = False
    while batch := cursor.fetchmany(512):
        rows = [row for row in batch if len(row.vector_blob) == len(query_vector) * 4]
        if not rows:
            continue
        available = True
        matrix = np.frombuffer(b"".join(row.vector_blob for row in rows), dtype="<f4").reshape(
            len(rows),
            len(query_vector),
        )
        for row, cosine in zip(rows, matrix @ query_vector, strict=True):
            if np.isfinite(cosine) and cosine >= MIN_COSINE:
                score = min(1.0, float(cosine))
                if row.asset_id not in best or score > best[row.asset_id][0]:
                    best[row.asset_id] = score, row.chunk_id
    return sorted(best.items(), key=lambda item: (-item[1][0], item[0]))[:TOP_K], available
