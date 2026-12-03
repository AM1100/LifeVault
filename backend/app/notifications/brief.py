"""Daily aggregate reports computed locally in SQLite."""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.models.tables import assets, backup_records, health_incidents, inbox_items, index_jobs


def timezone(settings):
    return ZoneInfo(settings["notify_timezone"])


def local_time(now, settings):
    return now.replace(tzinfo=UTC).astimezone(timezone(settings))


def at_local(day, value, settings):
    return (
        datetime.combine(day, time.fromisoformat(value), timezone(settings))
        .astimezone(UTC)
        .replace(tzinfo=None)
    )


def brief(conn, now, settings):
    day = local_time(now, settings).date()
    start = at_local(day, "00:00", settings)
    end = at_local(day + timedelta(days=1), "00:00", settings)
    stats = {
        "received": conn.scalar(
            select(func.count())
            .select_from(inbox_items)
            .where(
                inbox_items.c.created_at >= start,
                inbox_items.c.created_at < end,
            )
        ),
        "pending_review": conn.scalar(
            select(func.count())
            .select_from(inbox_items)
            .where(
                inbox_items.c.status == "PENDING_REVIEW",
            )
        ),
        "failed_jobs": conn.scalar(
            select(func.count())
            .select_from(index_jobs)
            .where(
                index_jobs.c.status == "failed",
                index_jobs.c.finished_at >= start,
            )
        ),
        "duplicate_groups": conn.scalar(
            select(func.count()).select_from(
                select(assets.c.sha256)
                .where(assets.c.sha256 != "")
                .group_by(assets.c.sha256)
                .having(func.count() > 1)
                .subquery()
            )
        ),
        "active_incidents": conn.scalar(
            select(func.count())
            .select_from(health_incidents)
            .where(
                health_incidents.c.resolved_at.is_(None),
            )
        ),
        "last_backup": conn.scalar(select(func.max(backup_records.c.created_at))),
    }
    if stats["last_backup"] is not None:
        stats["last_backup"] = stats["last_backup"].date().isoformat()
    text = (
        f"LifeVault 资产简报 · {day.isoformat()}\n"
        f"今日收件 {stats['received']}，待确认 {stats['pending_review']}，失败任务 {stats['failed_jobs']}。\n"
        f"重复组 {stats['duplicate_groups']}，活跃告警 {stats['active_incidents']}。\n"
        f"最近备份：{stats['last_backup'] or '暂无'}。"
    )
    return {
        "date_local": day.isoformat(),
        "timezone": settings["notify_timezone"],
        "text": text,
        "stats": stats,
    }
