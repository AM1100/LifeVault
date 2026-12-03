"""In-process scheduling with a persisted due cursor."""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

from app.automation.events import oldest_review_seconds, publish
from app.models.tables import scheduler_state

LOCAL_TIMEZONE = ZoneInfo("Asia/Singapore")
DAILY_AT = time(20, 30)
SCHEDULE = "automation.daily"


def next_date(value, zone):
    return datetime.combine(value, DAILY_AT, zone).astimezone(UTC).replace(tzinfo=None)


def schedule_daily(db, now):
    with db.read() as conn:
        due = conn.scalar(
            select(scheduler_state.c.next_run_at).where(scheduler_state.c.key == SCHEDULE)
        )
    if due is not None and due > now:
        return
    with db.write() as conn:
        due = conn.scalar(
            select(scheduler_state.c.next_run_at).where(scheduler_state.c.key == SCHEDULE)
        )
        if due is not None and due > now:
            return
        local_today = now.replace(tzinfo=UTC).astimezone(LOCAL_TIMEZONE).date()
        next_due = next_date(local_today, LOCAL_TIMEZONE)
        if now >= next_due:
            day = local_today.isoformat()
            publish(
                conn,
                "schedule.daily",
                f"daily:{day}",
                {
                    "day": day,
                    "pending_seconds": oldest_review_seconds(conn, now),
                },
                at=now,
            )
            next_due = next_date(local_today + timedelta(days=1), LOCAL_TIMEZONE)
        values = {"cursor": local_today.isoformat(), "next_run_at": next_due, "updated_at": now}
        conn.execute(
            insert(scheduler_state)
            .values(key=SCHEDULE, **values)
            .on_conflict_do_update(index_elements=["key"], set_=values)
        )
