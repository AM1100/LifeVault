import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, func, insert, or_, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.database.engine import new_id, utcnow
from app.feishu.contracts import safe_text
from app.feishu.transport import ID
from app.models.tables import feishu_audit_logs, feishu_events, feishu_sessions

MAX_AGE = timedelta(hours=24)


def event_time(value):
    return datetime.fromtimestamp(int(value) / 1000, UTC).replace(tzinfo=None)


def authorized(config, chat_id, open_id):
    return chat_id in config.feishu_allowed_chat_ids and (
        not config.feishu_allowed_open_ids or open_id in config.feishu_allowed_open_ids
    )


def normalize_event(config, raw, floor):
    try:
        header, event = raw["header"], raw["event"]
        if header["event_type"] != "im.message.receive_v1":
            return None
        msg, sender = event["message"], event["sender"]
        chat, user = msg["chat_id"], sender["sender_id"]["open_id"]
        if msg["chat_type"] != "p2p" or sender["sender_type"] != "user":
            return None
        if not all(isinstance(x, str) and ID.fullmatch(x) for x in (chat, user)):
            return None
        if not authorized(config, chat, user):
            return None
        identifiers = (header.get("event_id"), msg.get("message_id"))
        if not any(identifiers) or any(
            x is not None and (not isinstance(x, str) or not ID.fullmatch(x)) for x in identifiers
        ):
            return None
        now = utcnow()
        created = event_time(msg["create_time"])
        if created < now - MAX_AGE or created > now + timedelta(minutes=5) or created <= floor:
            return None
        kind = msg["message_type"]
        content = json.loads(msg["content"])
        if kind == "text":
            content = {"text": safe_text(content["text"], 2000)}
            if not content["text"]:
                return None
        elif kind in ("image", "file") and identifiers[1]:
            key = content[f"{kind}_key"]
            if not ID.fullmatch(key):
                return None
            original = content.get("file_name")
            content = {"key": key, "name": original[:255] if isinstance(original, str) else None}
        else:
            return None
        parent_id = msg.get("parent_id")
        if isinstance(parent_id, str) and ID.fullmatch(parent_id):
            content["parent_id"] = parent_id
        payload = json.dumps(content, ensure_ascii=False)
        if len(payload.encode()) > 16384 or (
            config.feishu_app_secret and config.feishu_app_secret in msg["content"]
        ):
            return None
        return dict(
            id=new_id(),
            event_id=identifiers[0],
            message_id=identifiers[1],
            chat_id=chat,
            open_id=user,
            message_type=kind,
            payload_json=payload,
            received_at=now,
            updated_at=now,
        )
    except (KeyError, TypeError, ValueError, OverflowError, OSError, AttributeError):
        return None


def audit(conn, row, direction, status, *, intent=None, asset=None, error=None):
    conn.execute(
        insert(feishu_audit_logs).values(
            id=new_id(),
            event_row_id=row["id"],
            chat_id=row["chat_id"],
            open_id=row["open_id"],
            direction=direction,
            message_type=row["message_type"],
            status=status,
            intent=intent,
            asset_id=asset["id"] if asset else None,
            filename=safe_text(asset["filename"], 255).encode()[:255].decode(errors="ignore")
            if asset
            else None,
            error_message=error,
            created_at=utcnow(),
        )
    )


def enqueue(db, row):
    with db.write(busy_timeout=1200) as conn:
        existing = [
            feishu_events.c[key] == row[key] for key in ("event_id", "message_id") if row[key]
        ]
        if conn.scalar(select(feishu_events.c.id).where(or_(*existing)).limit(1)):
            return True
        queued = count_pending(conn)
        if queued >= 100:
            return False
        result = conn.execute(sqlite_insert(feishu_events).values(**row).on_conflict_do_nothing())
        if result.rowcount:
            audit(conn, row, "inbound", "accepted")
    return True


def count_pending(conn):
    return conn.scalar(
        select(func.count())
        .select_from(feishu_events)
        .where(feishu_events.c.status.in_(("queued", "processing", "retry_wait")))
    )


def change(conn, row, **values):
    conn.execute(
        update(feishu_events)
        .where(feishu_events.c.id == row["id"])
        .values(updated_at=utcnow(), **values)
    )


def claim(db):
    now = utcnow()
    with db.write() as conn:
        row = (
            conn.execute(
                select(feishu_events)
                .where(
                    feishu_events.c.status.in_(("queued", "retry_wait")),
                    or_(
                        feishu_events.c.next_attempt_at.is_(None),
                        feishu_events.c.next_attempt_at <= now,
                    ),
                )
                .order_by(feishu_events.c.received_at, feishu_events.c.id)
                .limit(1)
            )
            .mappings()
            .first()
        )
        if row:
            change(
                conn,
                row,
                status="processing",
                lease_until=now + timedelta(minutes=5),
                attempt_count=row["attempt_count"] + 1,
            )
        return row


def finish(db, row, status, *, intent=None, error=None, asset=None):
    with db.write() as conn:
        change(
            conn,
            row,
            status=status,
            error_code="FEISHU_EVENT_FAILED" if error else None,
            payload_json=None,
            effect_ref_json=None,
            lease_until=None,
            finished_at=utcnow(),
        )
        audit(conn, row, "outbound", status, intent=intent, asset=asset, error=error)


def recover(db):
    with db.write() as conn:
        now = utcnow()
        conn.execute(
            update(feishu_events)
            .where(
                feishu_events.c.status == "processing",
                feishu_events.c.effect_state == "none",
            )
            .values(status="queued", lease_until=None, updated_at=now)
        )
        conn.execute(
            update(feishu_events)
            .where(
                feishu_events.c.status == "processing",
            )
            .values(
                status="needs_review",
                payload_json=None,
                effect_ref_json=None,
                lease_until=None,
                finished_at=now,
                updated_at=now,
                error_code="FEISHU_OUTCOME_UNKNOWN",
            )
        )


def cleanup(db):
    with db.write() as conn:
        now = utcnow()
        conn.execute(
            update(feishu_events)
            .where(
                feishu_events.c.status.in_(("queued", "retry_wait")),
                feishu_events.c.received_at < now - MAX_AGE,
            )
            .values(
                status="failed",
                payload_json=None,
                effect_ref_json=None,
                finished_at=now,
                updated_at=now,
                error_code="FEISHU_EVENT_EXPIRED",
            )
        )
        for table, column in (
            (feishu_events, feishu_events.c.finished_at),
            (feishu_audit_logs, feishu_audit_logs.c.created_at),
        ):
            ids = select(table.c.id).where(column < now - timedelta(days=30)).limit(250)
            conn.execute(delete(table).where(table.c.id.in_(ids)))
        conn.execute(delete(feishu_sessions).where(feishu_sessions.c.updated_at < now - MAX_AGE))


def session(conn, row):
    existing = (
        conn.execute(
            select(feishu_sessions).where(
                feishu_sessions.c.chat_id == row["chat_id"],
                feishu_sessions.c.open_id == row["open_id"],
                feishu_sessions.c.updated_at >= utcnow() - MAX_AGE,
            )
        )
        .mappings()
        .first()
    )
    return existing or {}


def save_session(conn, row, **values):
    values["updated_at"] = utcnow()
    conn.execute(
        sqlite_insert(feishu_sessions)
        .values(
            chat_id=row["chat_id"],
            open_id=row["open_id"],
            **values,
        )
        .on_conflict_do_update(
            index_elements=[feishu_sessions.c.chat_id],
            set_=values,
            where=feishu_sessions.c.open_id == row["open_id"],
        )
    )


class ReplayFloor:
    def __init__(self, data_dir):
        self.path = Path(data_dir) / ".feishu-replay-floor"
        self.value = datetime.min

    def persist(self, *, advance=False, require_existing=False):
        # Verify persistence on every startup, including when the file already exists.
        flags = os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
        try:
            with os.fdopen(os.open(self.path, os.O_RDONLY | flags)) as existing:
                self.value = datetime.fromisoformat(existing.read(80))
                if self.value.tzinfo is not None:
                    raise ValueError("Invalid replay floor")
        except FileNotFoundError:
            if require_existing:
                raise
        value = max(self.value, utcnow()) if advance else self.value
        staging = self.path.with_name(f".feishu-floor-{new_id()}.tmp")
        try:
            with os.fdopen(
                os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL | flags, 0o600), "w"
            ) as stream:
                stream.write(value.isoformat())
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(staging, self.path)
            fd = os.open(self.path.parent, os.O_DIRECTORY | os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            staging.unlink(missing_ok=True)
        self.value = value
