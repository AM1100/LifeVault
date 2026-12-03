"""Transactional enqueue and conservative, bounded Feishu delivery."""

import json
from datetime import time, timedelta
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import func, select, update
from sqlalchemy.dialects.sqlite import insert

from app.automation.rules import canonical
from app.core.errors import ApiError
from app.database.engine import new_id, timestamp, utcnow
from app.feishu.transport import FeishuDeliveryUnknown, FeishuRateLimited, FeishuSendRejected
from app.models.tables import audit_events
from app.models.tables import notification_outbox as outbox
from app.notifications.brief import at_local, brief, local_time
from app.repositories.settings import preferences

TITLES = {
    "storage.low_space": "磁盘空间不足",
    "storage.recovered": "存储已恢复",
    "storage.unavailable": "存储不可用",
    "task.failed": "索引任务失败",
    "task.stalled": "索引任务心跳超时",
    "backup.failed": "数据库备份失败",
    "schedule.daily": "收件箱待办提醒",
    "daily_brief": "每日资产简报",
}
MAX_ATTEMPTS = 4


def enqueue(conn, recipient, key, *, kind, severity="INFO", title=None, text=None, now=None):
    now = now or utcnow()
    token = str(uuid5(NAMESPACE_URL, key))
    result = conn.scalar(
        insert(outbox)
        .values(
            id=new_id(),
            dedup_key=key,
            provider_uuid=token,
            recipient=recipient,
            kind=kind,
            payload_json=canonical(
                {
                    "severity": severity,
                    "title": title or TITLES.get(kind, "LifeVault 提醒"),
                    "text": text,
                }
            ),
            available_at=now,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_nothing(index_elements=["dedup_key"])
        .returning(outbox.c.id)
    )
    return result or conn.scalar(select(outbox.c.id).where(outbox.c.dedup_key == key))


def enqueue_brief(conn, config, settings, now, recipient=None):
    allowed = config.feishu_allowed_chat_ids
    if recipient is not None and recipient not in allowed:
        raise ApiError(403, "FEISHU_RECIPIENT_DENIED", "Choose an allowlisted Feishu recipient.")
    if not settings["notify_enabled"]:
        raise ApiError(409, "NOTIFICATIONS_DISABLED", "Feishu notifications are disabled.")
    targets = [recipient] if recipient else sorted(allowed)
    if not targets:
        raise ApiError(
            409, "FEISHU_RECIPIENT_REQUIRED", "Configure an allowlisted Feishu recipient."
        )
    report = brief(conn, now, settings)
    return [
        enqueue(
            conn,
            chat,
            f"daily_brief:{report['date_local']}:{chat}",
            kind="daily_brief",
            text=report["text"],
            now=now,
        )
        for chat in targets
    ]


def quiet_until(now, settings, severity):
    if severity == "CRITICAL" and settings["notify_quiet_allow_critical"]:
        return None
    local = local_time(now, settings)
    start, end = (
        time.fromisoformat(settings[key]) for key in ("notify_quiet_start", "notify_quiet_end")
    )
    current = local.time()
    if start == end:
        return None
    if start < end and start <= current < end:
        return at_local(local.date(), settings["notify_quiet_end"], settings)
    if start > end and (current >= start or current < end):
        day = local.date() + timedelta(days=int(current >= start))
        return at_local(day, settings["notify_quiet_end"], settings)
    return None


def public(row):
    payload = json.loads(row["payload_json"])
    category = payload.get("event_type", row["kind"])
    return {
        **{key: row[key] for key in ("id", "status", "attempt_count", "last_error")},
        "dedup_key": row["dedup_key"].replace(row["recipient"], "[chat]"),
        "category": category,
        "severity": payload.get("severity", "INFO"),
        "title": payload.get("title") or TITLES.get(category, "LifeVault 提醒"),
        "created_at": timestamp(row["created_at"]),
        "sent_at": timestamp(row["sent_at"]),
    }


class Delivery:
    def __init__(self, db, config, worker):
        self.db, self.config, self.worker = db, config, worker

    def schedule(self, now):
        if not self.config.feishu_enabled or not self.config.feishu_allowed_chat_ids:
            return
        with self.db.write() as conn:
            settings = preferences(conn, self.config)
            local = local_time(now, settings)
            if (
                settings["notify_enabled"]
                and settings["daily_brief_enabled"]
                and settings["feishu_enabled_override"] is not False
                and local.time() >= time.fromisoformat(settings["daily_brief_time"])
            ):
                expected = {
                    f"daily_brief:{local.date().isoformat()}:{chat}"
                    for chat in self.config.feishu_allowed_chat_ids
                }
                existing = set(
                    conn.scalars(select(outbox.c.dedup_key).where(outbox.c.dedup_key.in_(expected)))
                )
                if expected - existing:
                    enqueue_brief(conn, self.config, settings, now)

    def claim(self, now):
        with self.db.write() as conn:
            conn.execute(
                update(outbox)
                .where(
                    outbox.c.status == "SENDING",
                    outbox.c.lease_until <= now,
                )
                .values(
                    status="DELIVERY_UNKNOWN",
                    last_error="FEISHU_DELIVERY_UNKNOWN",
                    lease_until=None,
                    updated_at=now,
                )
            )
            settings = preferences(conn, self.config)
            row = (
                conn.execute(
                    select(outbox)
                    .where(
                        outbox.c.status == "PENDING",
                        outbox.c.available_at <= now,
                    )
                    .order_by(outbox.c.available_at, outbox.c.created_at, outbox.c.id)
                    .limit(1)
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            view = public(row)
            values = None
            if row["recipient"] not in self.config.feishu_allowed_chat_ids:
                values = {"status": "SUPPRESSED", "last_error": "FEISHU_RECIPIENT_DENIED"}
            elif (
                not self.config.feishu_enabled
                or settings["feishu_enabled_override"] is False
                or not settings["notify_enabled"]
            ):
                values = {"status": "SUPPRESSED", "last_error": "NOTIFICATIONS_DISABLED"}
            elif until := quiet_until(now, settings, view["severity"]):
                values = {"available_at": until}
            elif row["kind"] != "daily_brief" and settings["notify_cooldown_minutes"]:
                category = func.coalesce(
                    func.json_extract(outbox.c.payload_json, "$.event_type"), outbox.c.kind
                )
                recent = conn.scalar(
                    select(outbox.c.id)
                    .where(
                        outbox.c.status == "SENT",
                        outbox.c.recipient == row["recipient"],
                        category == view["category"],
                        outbox.c.sent_at
                        > now - timedelta(minutes=settings["notify_cooldown_minutes"]),
                    )
                    .limit(1)
                )
                if recent:
                    values = {"status": "SUPPRESSED", "last_error": "NOTIFICATION_COOLDOWN"}
            conn.execute(
                update(outbox)
                .where(outbox.c.id == row["id"])
                .values(
                    updated_at=now,
                    **(
                        values
                        if values is not None
                        else {
                            "status": "SENDING",
                            "lease_until": now + timedelta(seconds=45),
                            "attempt_count": row["attempt_count"] + 1,
                        }
                    ),
                )
            )
            return dict(row) if values is None else None

    def step(self, now=None):
        if not self.config.feishu_enabled:
            return False
        now = now or utcnow()
        with self.db.read() as conn:
            ready = conn.scalar(
                select(outbox.c.id)
                .where(
                    ((outbox.c.status == "PENDING") & (outbox.c.available_at <= now))
                    | ((outbox.c.status == "SENDING") & (outbox.c.lease_until <= now)),
                )
                .limit(1)
            )
        if ready is None:
            return False
        row = self.claim(now)
        if row is None:
            return False
        payload = json.loads(row["payload_json"])
        view = public(row)
        try:
            self.worker.transport.send(
                row["recipient"], payload.get("text") or view["title"], row["provider_uuid"]
            )
        except FeishuRateLimited as exc:
            attempts = row["attempt_count"] + 1
            values = {
                "status": "FAILED" if attempts >= MAX_ATTEMPTS else "PENDING",
                "last_error": str(exc),
                "available_at": now
                + timedelta(seconds=exc.retry_after or min(900, 30 * 2 ** (attempts - 1))),
            }
        except FeishuSendRejected as exc:
            values = {"status": "FAILED", "last_error": str(exc)}
        except (FeishuDeliveryUnknown, TimeoutError, OSError):
            values = {"status": "DELIVERY_UNKNOWN", "last_error": "FEISHU_DELIVERY_UNKNOWN"}
        except Exception:
            # A process or provider error after the request may still have delivered it.
            values = {"status": "DELIVERY_UNKNOWN", "last_error": "FEISHU_DELIVERY_UNKNOWN"}
        else:
            values = {"status": "SENT", "last_error": None, "sent_at": now}
        with self.db.write() as conn:
            changed = conn.execute(
                update(outbox)
                .where(
                    outbox.c.id == row["id"],
                    outbox.c.status == "SENDING",
                    outbox.c.attempt_count == row["attempt_count"] + 1,
                )
                .values(lease_until=None, updated_at=now, **values)
            )
            if changed.rowcount and values["status"] != "PENDING":
                conn.execute(
                    insert(audit_events).values(
                        id=new_id(),
                        event_type=f"notification.{values['status'].lower()}",
                        actor_type="background_task",
                        detail_json=canonical(
                            {
                                "notification_id": row["id"],
                                "status": values["status"],
                                "error_code": values["last_error"],
                            }
                        ),
                        created_at=now,
                    )
                )
        return True
