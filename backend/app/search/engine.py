import json
from time import perf_counter
from unicodedata import name

from sqlalchemy import column, literal, literal_column, or_, select, table

from app.models.tables import asset_contents, assets, data_sources
from app.repositories.assets import paginate, summaries
from app.search.snippets import matcher, snippet
from app.search.tokenizer import match_expression, query_tokens

fts = table("assets_fts", column("asset_id"))
raw = asset_contents.c.raw_text


def search(conn, query: str, conditions: list, page: int, size: int, upload_root=None) -> dict:
    started = perf_counter()
    tokens = query_tokens(query)
    rows, total, fallback = [], 0, False
    base = (
        select(assets, raw, asset_contents.c.pages_json)
        .join(data_sources)
        .outerjoin(
            asset_contents,
            asset_contents.c.asset_id == assets.c.id,
        )
        .where(*conditions)
    )
    single_han = len(query) == 1 and name(query, "").startswith(
        ("CJK UNIFIED IDEOGRAPH", "CJK COMPATIBILITY IDEOGRAPH"),
    )
    if tokens and not single_han:
        rank = literal_column("bm25(assets_fts, 0.0, 5.0, 2.0, 1.0)")
        ranked = (
            base.join(
                fts,
                fts.c.asset_id == assets.c.id,
            )
            .where(literal_column("assets_fts").match(match_expression(tokens)))
            .add_columns(
                (-rank).label("score"),
            )
            .order_by(rank, assets.c.modified_at.desc(), assets.c.id)
        )
        rows, total = paginate(ranked, conn, page, size)
    if tokens and len(query) <= 2 and not total:
        fallback = True
        matches = or_(
            *(
                field.contains(query, autoescape=True)
                for field in (
                    assets.c.filename,
                    assets.c.relative_path,
                    raw,
                )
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
    pattern = matcher([query, *tokens])
    items = [
        result(row, asset, pattern)
        for row, asset in zip(rows, summaries(conn, rows, upload_root), strict=True)
    ]
    return {
        "query": query,
        "tokens": tokens,
        "fallback_used": fallback,
        "took_ms": round((perf_counter() - started) * 1000, 2),
        "total": total,
        "page": page,
        "page_size": size,
        "items": items,
    }


def result(row, asset, pattern):
    body = row["raw_text"] or ""
    fields = {
        "filename": row["filename"],
        "path": row["relative_path"],
        "content": body,
    }
    matched = [name for name, value in fields.items() if pattern and pattern.search(value)]
    matched_page = None
    if row["pages_json"] and pattern:
        for page in json.loads(row["pages_json"]):
            if pattern.search(page["text"]):
                matched_page = page["page"]
                body = page["text"]
                break
    context = (
        body
        if "content" in matched
        else next(
            (fields[field] for field in matched),
            body or row["filename"],
        )
    )
    return {
        "asset": asset,
        "score": row["score"],
        "snippet": snippet(context, pattern),
        "matched_fields": matched,
        "matched_page": matched_page,
    }
