import json
from time import perf_counter
from unicodedata import name

from sqlalchemy import and_, column, literal, literal_column, or_, select, table

from app.models.tables import (
    asset_chunks,
    asset_contents,
    asset_tags,
    assets,
    data_sources,
    tags,
)
from app.repositories.assets import paginate, summaries
from app.search.phrases import search_phrase
from app.search.snippets import matcher, snippet
from app.search.tokenizer import match_expression, query_tokens
from app.search.vectors import TOP_K, nearest

fts = table("assets_fts", column("asset_id"))
raw = asset_contents.c.raw_text


def keyword_rows(conn, base, query, tokens, page, size):
    rows, total, fallback = [], 0, False
    single_han = len(query) == 1 and name(query, "").startswith(
        ("CJK UNIFIED IDEOGRAPH", "CJK COMPATIBILITY IDEOGRAPH"),
    )
    if tokens and not single_han:
        rank = literal_column("bm25(assets_fts, 0.0, 5.0, 2.0, 1.0)")
        ranked = (
            base.join(fts, fts.c.asset_id == assets.c.id)
            .where(literal_column("assets_fts").match(match_expression(tokens)))
            .add_columns((-rank).label("score"))
            .order_by(rank, assets.c.modified_at.desc(), assets.c.id)
        )
        rows, total = paginate(ranked, conn, page, size)
    if 0 < len(tokens) <= 6 and len(query) <= 32 and not total:
        fallback = True
        fields = (assets.c.filename, assets.c.relative_path, assets.c.summary, raw)
        matches = and_(
            *(
                or_(
                    *(field.contains(token, autoescape=True) for field in fields),
                    assets.c.id.in_(
                        select(asset_tags.c.asset_id)
                        .join(tags, tags.c.id == asset_tags.c.tag_id)
                        .where(tags.c.name.contains(token, autoescape=True))
                    ),
                )
                for token in tokens
            )
        )
        rows, total = paginate(
            base.where(matches)
            .add_columns(literal(0.0).label("score"))
            .order_by(assets.c.modified_at.desc(), assets.c.id),
            conn,
            page,
            size,
        )
    return rows, total, fallback


def search(
    conn,
    query: str,
    conditions: list,
    page: int,
    size: int,
    upload_root=None,
    *,
    mode="keyword",
    models=None,
) -> dict:
    started = perf_counter()
    phrase = search_phrase(query)
    tokens = query_tokens(phrase)
    base = (
        select(assets, raw, asset_contents.c.pages_json)
        .join(data_sources)
        .outerjoin(asset_contents, asset_contents.c.asset_id == assets.c.id)
        .where(*conditions)
    )
    pattern = matcher(tokens)
    mode_used, fallback_reason = mode, None
    semantic = []
    if mode != "keyword" and tokens:
        enabled = models.enabled(conn) if models is not None else []
        if not enabled:
            fallback_reason = "no_embedding_model_enabled"
        else:
            fallback_reason = "embedding_model_unavailable"
            # Try another enabled model if the preferred model has no vectors in this scope.
            for model_id in enabled:
                encoded = models.embed([model_id], [phrase])
                if encoded is None:
                    continue
                semantic, available = nearest(conn, base, model_id, encoded[1][0])
                if available:
                    fallback_reason = None
                    break
                fallback_reason = "no_indexed_embeddings"

    if fallback_reason or mode == "keyword" or not tokens:
        rows, total, like_fallback = keyword_rows(conn, base, phrase, tokens, page, size)
        items = [
            result(row, asset, pattern, tokens, row["score"], row["score"] / (1 + row["score"]))
            for row, asset in zip(rows, summaries(conn, rows, upload_root), strict=True)
        ]
        if fallback_reason:
            mode_used = "keyword_fallback"
    else:
        keyword, _, like_fallback = (
            keyword_rows(conn, base, phrase, tokens, 1, TOP_K)
            if mode == "hybrid"
            else ([], 0, False)
        )
        items = combine(conn, base, keyword, semantic, pattern, tokens, mode, upload_root)
        total = len(items)
        items = items[(page - 1) * size : page * size]
    if like_fallback and not fallback_reason:
        fallback_reason = "short_query_like"
    return {
        "query": query,
        "tokens": tokens,
        "mode": mode,
        "mode_used": mode_used,
        "fallback_used": bool(fallback_reason),
        "fallback_reason": fallback_reason,
        "took_ms": round((perf_counter() - started) * 1000, 2),
        "total": total,
        "page": page,
        "page_size": size,
        "items": items,
    }


def combine(conn, base, keyword, semantic, pattern, tokens, mode, upload_root):
    kw_ranks = {row["id"]: rank for rank, row in enumerate(keyword, 1)}
    sem_ranks = {
        asset_id: (rank, score, chunk)
        for rank, (asset_id, (score, chunk)) in enumerate(semantic, 1)
    }
    rows = (
        conn.execute(base.where(assets.c.id.in_(kw_ranks.keys() | sem_ranks.keys())))
        .mappings()
        .all()
    )
    best_chunks = set(chunk for _, _, chunk in sem_ranks.values() if chunk)
    contexts = {
        row.id: (row.page_number, row.text_content)
        for row in conn.execute(
            select(
                asset_chunks.c.id, asset_chunks.c.page_number, asset_chunks.c.text_content
            ).where(asset_chunks.c.id.in_(best_chunks))
        )
    }
    results = []
    for row, asset in zip(rows, summaries(conn, rows, upload_root), strict=True):
        kw = kw_ranks.get(row["id"])
        sem, cosine, chunk = sem_ranks.get(row["id"], (None, 0.0, None))
        score = (
            cosine
            if mode == "semantic"
            else ((0.55 / (60 + kw) if kw else 0.0) + (0.45 / (60 + sem) if sem else 0.0))
        )
        kind = "hybrid" if kw and sem else "keyword" if kw else "semantic"
        item = result(
            row,
            asset,
            pattern,
            tokens,
            score,
            61 / (60 + kw) if kw else 0.0,
            cosine,
            kind,
            contexts.get(chunk),
        )
        if mode == "hybrid":
            item["score"] += 0.0005 * sum(
                field in item["matched_fields"] for field in ("filename", "path", "tags")
            )
        results.append(item)
    return sorted(results, key=lambda item: (-item["score"], item["asset"]["id"]))


def result(
    row,
    asset,
    pattern,
    tokens,
    score,
    keyword_score,
    semantic_score=0.0,
    kind="keyword",
    chunk=None,
):
    body = row["raw_text"] or ""
    fields = {
        "filename": row["filename"],
        "path": row["relative_path"],
        "content": body,
        "summary": row["summary"] or "",
        "tags": " ".join(tag["name"] for tag in asset["tags"]),
    }
    matched = [field for field, value in fields.items() if pattern and pattern.search(value)]
    terms = [term for term in tokens if any(term in fields[field].casefold() for field in matched)]
    matched_page = None
    if row["pages_json"] and pattern:
        for page in json.loads(row["pages_json"]):
            if pattern.search(page["text"]):
                matched_page, body = page["page"], page["text"]
                break
    if chunk is not None and "content" not in matched:
        matched_page, context = chunk
    elif "content" in matched:
        context = body
    else:
        context = next((fields[field] for field in matched), body or row["filename"])
    return {
        "asset": asset,
        "score": score,
        "snippet": snippet(context, pattern),
        "matched_fields": matched,
        "matched_page": matched_page,
        "explanation": {
            "match_type": kind,
            "keyword_score": keyword_score,
            "semantic_score": semantic_score,
            "matched_fields": matched,
            "matched_terms": terms,
        },
    }
