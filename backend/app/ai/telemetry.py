import logging
from math import isfinite

from sqlalchemy import func, insert, select
from sqlalchemy.exc import SQLAlchemyError

from app.database.engine import new_id, timestamp, utcnow
from app.models.tables import agy_call_logs

logger = logging.getLogger(__name__)
TOKEN_FIELDS = ("input_tokens", "output_tokens", "thinking_tokens", "total_tokens")
RECENT_LIMIT = 20


def valid_token_count(value):
    return value if type(value) is int and 0 <= value <= 2**31 - 1 else None


def duration_ms(value, fallback):
    if type(value) in (int, float) and 0 <= value <= 2**31 - 1 and isfinite(value):
        return round(value)
    return fallback


def record_call(
    db,
    *,
    task_type,
    tier,
    model,
    error,
    elapsed_ms,
    meta,
    request_id=None,
    trigger_source=None,
    fallback_reason=None,
    estimate=None,
    retry_count=0,
):
    if db is None:
        return
    usage = meta.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    tokens = {key: valid_token_count(usage.get(key)) for key in TOKEN_FIELDS}
    if tokens["total_tokens"] is None and all(
        tokens[name] is not None for name in ("input_tokens", "output_tokens")
    ):
        tokens["total_tokens"] = sum(tokens[name] or 0 for name in TOKEN_FIELDS[:-1])
    estimated = error is None and tokens["input_tokens"] is None and estimate is not None
    if estimated:
        tokens["input_tokens"] = estimate
    try:
        with db.write() as conn:
            conn.execute(
                insert(agy_call_logs).values(
                    id=new_id(),
                    task_type=task_type,
                    tier=tier,
                    model=model,
                    status="failed" if error is not None else "success",
                    duration_ms=duration_ms(meta.get("duration_ms"), elapsed_ms),
                    error_message=error,
                    request_id=request_id,
                    trigger_source=trigger_source,
                    fallback_reason=fallback_reason,
                    tokens_estimated=estimated,
                    retry_count=retry_count,
                    created_at=utcnow(),
                    **tokens,
                )
            )
    except SQLAlchemyError:
        logger.warning("Unable to persist AGY call metrics.")


def summarize(conn, group):
    table = agy_call_logs
    rows = conn.execute(
        select(
            group,
            func.count(),
            func.count().filter(table.c.status == "failed"),
            func.avg(table.c.duration_ms),
            func.coalesce(func.sum(table.c.total_tokens), 0),
        )
        .group_by(group)
        .order_by(group)
    ).all()
    return {
        key: {
            "calls": calls,
            "failed": failed,
            "avg_duration_ms": round(average, 2),
            "total_tokens": tokens,
        }
        for key, calls, failed, average, tokens in rows
    }


def metrics(conn):
    table = agy_call_logs
    tiers = summarize(conn, table.c.tier)
    recent = conn.execute(
        select(table).order_by(table.c.created_at.desc(), table.c.id.desc()).limit(RECENT_LIMIT)
    ).mappings()
    empty = {"calls": 0, "failed": 0, "avg_duration_ms": 0.0, "total_tokens": 0}
    return {
        "total_calls": sum(item["calls"] for item in tiers.values()),
        "by_tier": {tier: tiers.get(tier, empty) for tier in ("L2", "L3")},
        "by_model": summarize(conn, table.c.model),
        "recent": [{**row, "created_at": timestamp(row["created_at"])} for row in recent],
    }
