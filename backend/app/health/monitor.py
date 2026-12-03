"""Read-only resource probes and persistent incident transitions."""

import json
import logging
import os
from threading import Lock
from time import monotonic

from sqlalchemy import func, insert, select, update

from app.ai.gateway import BREAKER, daily_count
from app.automation.events import publish
from app.automation.rules import canonical
from app.core.source_mount import EMPTY_ROOT_ERROR, MountProblem, mount_identity, source_mount
from app.database.engine import new_id, timestamp, utcnow
from app.indexer.leases import recover_stalled
from app.models.tables import (
    ai_models,
    asset_embeddings,
    assets,
    audit_events,
    automation_events,
    backup_records,
    data_sources,
    health_incidents,
    index_jobs,
    notification_outbox,
    scheduler_state,
)
from app.notifications.outbox import enqueue
from app.repositories import jobs, sources
from app.repositories.settings import preferences
from app.services.backups import payload as backup_payload

logger = logging.getLogger(__name__)
GIB = 1024**3
HYSTERESIS_PCT = 2
INODE_WARN = 5
INODE_CRIT = 2


def severity(info, settings, prior=None):
    total = info.f_blocks * info.f_frsize
    free = info.f_bavail * info.f_frsize
    free_pct = 100 * free / total if total else 100
    inode_pct = 100 * info.f_favail / info.f_files if info.f_files else 100
    for level, prefix, inodes in (
        ("CRITICAL", "crit", INODE_CRIT),
        ("WARNING", "warn", INODE_WARN),
    ):
        sticky = prior == level or prior == "CRITICAL" and level == "WARNING"
        pct = settings[f"disk_{prefix}_free_pct"]
        available = settings[f"disk_{prefix}_free_gb"] * GIB
        if (
            (pct > 0 and free_pct < pct + (HYSTERESIS_PCT if sticky else 0))
            or (available > 0 and free < available + (GIB if sticky else 0))
            or inode_pct < inodes + (HYSTERESIS_PCT if sticky else 0)
        ):
            return level
    return "HEALTHY"


def incident_view(row):
    detail = json.loads(row["details_json"])
    return {
        "id": row["id"],
        "incident_key": f"{row['kind']}:{row['scope_key']}",
        "category": row["kind"],
        "severity": row["status"],
        "status": "resolved" if row["resolved_at"] else "active",
        "message": detail.get("message"),
        "first_seen_at": timestamp(row["opened_at"]),
        "last_seen_at": timestamp(row["updated_at"]),
        "resolved_at": timestamp(row["resolved_at"]),
    }


def incident(conn, config, settings, now, kind, scope, level, message, *, identity=None):
    current = (
        conn.execute(
            select(health_incidents).where(
                health_incidents.c.kind == kind,
                health_incidents.c.scope_key == scope,
                health_incidents.c.resolved_at.is_(None),
            )
        )
        .mappings()
        .first()
    )
    if level is None and current is None:
        return None
    if current:
        incident_id = current["id"]
        values = {"updated_at": now}
        if level is None:
            values["resolved_at"] = now
        else:
            values.update(status=level, details_json=canonical({"message": message}))
        conn.execute(
            update(health_incidents).where(health_incidents.c.id == incident_id).values(**values)
        )
        changed = level is None or current["status"] != level
    else:
        incident_id = new_id()
        conn.execute(
            insert(health_incidents).values(
                id=incident_id,
                kind=kind,
                scope_key=scope,
                status=level,
                expected_device_id=identity,
                details_json=canonical({"message": message}),
                opened_at=now,
                updated_at=now,
            )
        )
        changed = True
    if changed:
        recovery = level is None
        conn.execute(
            insert(audit_events).values(
                id=new_id(),
                event_type=f"health.{kind}.{'recovered' if recovery else 'alert'}",
                actor_type="background_task",
                detail_json=canonical({"status": level or "HEALTHY", "incident_id": incident_id}),
                created_at=now,
            )
        )
        event = {
            "disk": "storage.recovered" if recovery else "storage.low_space",
            "mount": "storage.recovered" if recovery else "storage.unavailable",
        }.get(kind)
        suffix = "resolved" if recovery else str(level)
        if event:
            payload = {"resource_status": level or "HEALTHY"}
            if scope != "system":
                payload["source_id"] = scope
            publish(conn, event, f"health:{incident_id}:{suffix}", payload, at=now)
        if config.feishu_enabled and settings["notify_enabled"]:
            for recipient in sorted(config.feishu_allowed_chat_ids):
                enqueue(
                    conn,
                    recipient,
                    f"health:{incident_id}:{suffix}:{recipient}",
                    kind=(
                        event
                        if event and not recovery
                        else f"{kind}.recovered"
                        if recovery
                        else kind
                    ),
                    severity=level or "INFO",
                    title=message,
                    now=now,
                )
    return incident_id


def resource_metrics(info):
    return {
        "total_bytes": info.f_blocks * info.f_frsize,
        "used_bytes": (info.f_blocks - info.f_bfree) * info.f_frsize,
        "free_bytes": info.f_bavail * info.f_frsize,
        "total_inodes": info.f_files,
        "free_inodes": info.f_favail,
    }


def cached_sizes(cache):
    size = 0
    try:
        with os.scandir(cache) as entries:
            for index, entry in enumerate(entries):
                if index == 512:
                    return {"thumbnail_bytes": size, "thumbnail_sampled": True}
                if entry.is_file(follow_symlinks=False):
                    size += entry.stat(follow_symlinks=False).st_size
    except OSError:
        return {"thumbnail_bytes": None, "thumbnail_sampled": None}
    return {"thumbnail_bytes": size, "thumbnail_sampled": False}


def probe_source(guard, row, settings, count):
    try:
        with source_mount(guard, row["root_path"], row["require_sentinel"]) as (root, fd):
            observed = mount_identity(fd)
            if row["expected_device_id"] and row["expected_device_id"] != observed:
                raise MountProblem(
                    "unmounted", "The installed device does not match the trusted source."
                )
            if count and (not row["expected_device_id"] or row["last_error"] == EMPTY_ROOT_ERROR):
                with os.scandir(fd) as files:
                    if not any(not entry.name.startswith(".") for entry in files):
                        raise MountProblem(
                            "unmounted", "The source is empty while indexed assets remain."
                        )
            info = os.fstatvfs(fd)
            writable = os.access(root, os.W_OK) if root == guard.upload_root else False
            if root == guard.upload_root and not writable:
                raise MountProblem("permission_denied", "The managed directory is not writable.")
            return {
                "identity": observed,
                "status": "healthy",
                "last_error": None,
                "level": severity(info, settings, row["last_health_state"]),
                "writable": writable,
                **resource_metrics(info),
            }
    except (MountProblem, OSError) as exc:
        return {
            "identity": None,
            "status": getattr(exc, "source_status", "inaccessible"),
            "last_error": getattr(exc, "message", "The device is inaccessible."),
            "level": "UNAVAILABLE",
            "total_bytes": None,
            "used_bytes": None,
            "free_bytes": None,
            "total_inodes": None,
            "free_inodes": None,
            "writable": False,
        }


class Monitor:
    def __init__(self, db, config, guard, runner, feishu):
        self.db, self.config, self.guard, self.runner, self.feishu = (
            db,
            config,
            guard,
            runner,
            feishu,
        )
        self.lock = Lock()
        self.last_clock = -100.0
        self.checked_at = None
        self.storage = {}
        self.derived = {}
        self.agy = "UNKNOWN"

    def check(self, now=None, *, force=False, provider=False):
        if not self.lock.acquire(blocking=False):
            return False
        try:
            clock = monotonic()
            if not force and clock - self.last_clock < 15:
                return False
            self.last_clock = clock
            now = now or utcnow()
            with self.db.read() as conn:
                settings = preferences(conn, self.config)
                rows = (
                    conn.execute(select(data_sources).where(data_sources.c.enabled.is_(True)))
                    .mappings()
                    .all()
                )
                counts = dict(
                    conn.execute(
                        select(assets.c.source_id, func.count()).group_by(assets.c.source_id)
                    ).all()
                )
                vector_bytes = conn.scalar(
                    select(func.coalesce(func.sum(func.length(asset_embeddings.c.vector_blob)), 0))
                )
            storage = {
                row["id"]: probe_source(self.guard, row, settings, counts.get(row["id"], 0))
                for row in rows
            }
            system_info = os.statvfs(self.db.path.parent)
            with self.db.write() as conn:
                for row in rows:
                    value = storage[row["id"]]
                    current = sources.row(conn, row["id"])
                    if current["root_path"] != row["root_path"] or not current["enabled"]:
                        continue
                    unavailable = value["level"] == "UNAVAILABLE"
                    previous = current["last_health_state"]
                    if unavailable:
                        updates = {"status": value["status"], "last_error": value["last_error"]}
                    else:
                        updates = {
                            "expected_device_id": current["expected_device_id"] or value["identity"]
                        }
                        if previous == "UNAVAILABLE":
                            updates.update(status="healthy", last_error=None)
                            jobs.queue(conn, row["id"], "incremental")
                    conn.execute(
                        update(data_sources)
                        .where(data_sources.c.id == row["id"])
                        .values(
                            last_health_state=value["level"],
                            **updates,
                        )
                    )
                    incident(
                        conn,
                        self.config,
                        settings,
                        now,
                        "mount",
                        row["id"],
                        "CRITICAL" if unavailable else None,
                        "数据源不可用" if unavailable else "数据源已恢复",
                        identity=current["expected_device_id"],
                    )
                    if not unavailable:
                        level = value["level"] if value["level"] != "HEALTHY" else None
                        incident(
                            conn,
                            self.config,
                            settings,
                            now,
                            "disk",
                            row["id"],
                            level,
                            "数据源容量或 inode 不足" if level else "数据源容量已恢复",
                        )
                system_prior = conn.scalar(
                    select(health_incidents.c.status).where(
                        health_incidents.c.kind == "disk",
                        health_incidents.c.scope_key == "system",
                        health_incidents.c.resolved_at.is_(None),
                    )
                )
                system_level = severity(system_info, settings, system_prior)
                incident(
                    conn,
                    self.config,
                    settings,
                    now,
                    "disk",
                    "system",
                    system_level if system_level != "HEALTHY" else None,
                    "LifeVault 存储空间或 inode 不足"
                    if system_level != "HEALTHY"
                    else "LifeVault 存储空间已恢复",
                )
                for stalled in recover_stalled(conn, now):
                    incident(
                        conn,
                        self.config,
                        settings,
                        now,
                        "task",
                        stalled["id"],
                        "WARNING",
                        "索引任务心跳超时",
                    )
                active_tasks = conn.scalars(
                    select(health_incidents.c.scope_key).where(
                        health_incidents.c.kind == "task",
                        health_incidents.c.resolved_at.is_(None),
                    )
                ).all()
                for job_id in active_tasks:
                    status = conn.scalar(
                        select(index_jobs.c.status).where(index_jobs.c.id == job_id)
                    )
                    if status in (None, "completed", "cancelled"):
                        incident(
                            conn, self.config, settings, now, "task", job_id, None, "索引任务已恢复"
                        )
                queued, oldest = conn.execute(
                    select(
                        func.count(),
                        func.min(index_jobs.c.created_at),
                    ).where(index_jobs.c.status == "pending")
                ).one()
                age = (now - oldest).total_seconds() if oldest else 0
                backlog_open = conn.scalar(
                    select(health_incidents.c.id).where(
                        health_incidents.c.kind == "queue",
                        health_incidents.c.scope_key == "system",
                        health_incidents.c.resolved_at.is_(None),
                    )
                )
                backlog = queued > (20 if backlog_open else 30) or age > (
                    720 if backlog_open else 900
                )
                incident(
                    conn,
                    self.config,
                    settings,
                    now,
                    "queue",
                    "system",
                    "WARNING" if backlog else None,
                    "索引任务排队积压" if backlog else "索引队列已恢复",
                )
                latest_failure = conn.scalar(
                    select(func.max(automation_events.c.created_at)).where(
                        automation_events.c.event_type == "backup.failed",
                    )
                )
                latest_backup = conn.scalar(
                    select(func.max(backup_records.c.created_at)).where(
                        backup_records.c.integrity_status == "ok",
                    )
                )
                bad_backup = latest_failure and (
                    latest_backup is None or latest_failure > latest_backup
                )
                incident(
                    conn,
                    self.config,
                    settings,
                    now,
                    "backup",
                    "system",
                    "WARNING" if bad_backup else None,
                    "数据库备份失败" if bad_backup else "数据库备份已恢复",
                )
            self.storage = storage
            self.derived = {
                "database_bytes": self.db.path.stat().st_size,
                "vector_bytes": vector_bytes,
                "state_volume": resource_metrics(system_info),
                **cached_sizes(self.guard.cache_root),
            }
            self.checked_at = now
            if provider:
                bridge = self.runner.agy.health() if self.runner.agy.configured else {}
                self.agy = "HEALTHY" if bridge.get("ok") else "DEGRADED" if bridge else "UNKNOWN"
            return True
        finally:
            self.lock.release()

    def overview(self, now=None):
        now = now or utcnow()
        with self.db.read() as conn:
            conn.exec_driver_sql("SELECT 1 FROM assets_fts LIMIT 1")
            settings = preferences(conn, self.config)
            rows = sources.listing(conn)
            statuses = dict(
                conn.execute(
                    select(index_jobs.c.status, func.count()).group_by(index_jobs.c.status)
                ).all()
            )
            first_waiting = conn.scalar(
                select(func.min(index_jobs.c.created_at)).where(index_jobs.c.status == "pending")
            )
            until = conn.scalar(
                select(scheduler_state.c.next_run_at).where(scheduler_state.c.key == BREAKER)
            )
            records = (
                conn.execute(
                    select(health_incidents)
                    .order_by(health_incidents.c.updated_at.desc())
                    .limit(100)
                )
                .mappings()
                .all()
            )
            model_rows = conn.execute(select(ai_models.c.model_type, ai_models.c.enabled)).all()
            outbox = conn.scalar(
                select(func.count())
                .select_from(notification_outbox)
                .where(
                    notification_outbox.c.status == "DELIVERY_UNKNOWN",
                )
            )
            last = (
                conn.execute(
                    select(backup_records).order_by(backup_records.c.created_at.desc()).limit(1)
                )
                .mappings()
                .first()
            )
            budgets = {
                "l2_bg_used": daily_count(conn, "L2", "background", now.date().isoformat()),
                "l2_user_used": daily_count(conn, "L2", "user", now.date().isoformat()),
                "l3_used": daily_count(conn, "L3", "user", now.date().isoformat()),
                "l2_bg_limit": settings["ai_daily_bg_l2_limit"],
                "l2_user_limit": settings["ai_daily_user_l2_limit"],
                "l3_limit": settings["ai_daily_l3_limit"],
                "circuit_open": bool(until and until > now),
                "circuit_until": timestamp(until),
            }
        active = [incident_view(row) for row in records if not row["resolved_at"]]
        current_storage = self.storage
        if self.checked_at is None:
            current_storage = {
                row["id"]: probe_source(self.guard, row, settings, row["asset_count"])
                for row in rows
            }
        bridge = "DEGRADED" if budgets["circuit_open"] else self.agy
        seen = timestamp(self.checked_at or now)
        services = {
            "backend": "HEALTHY",
            "sqlite": "HEALTHY",
            "ocr": "HEALTHY" if ("ocr", True) in model_rows else "UNKNOWN",
            "vector": "HEALTHY"
            if any(
                kind in {"text_embedding", "embedding_text"} and enabled
                for kind, enabled in model_rows
            )
            else "UNKNOWN",
            "agy_bridge": bridge,
            "feishu_ws": (
                "HEALTHY"
                if self.feishu.state == "connected"
                else "DEGRADED"
                if self.config.feishu_enabled
                else "UNKNOWN"
            ),
            "outbox": "DEGRADED" if outbox else "HEALTHY",
            "automation": "HEALTHY",
        }
        queued = statuses.get("pending", 0)
        age = max(0, (now - first_waiting).total_seconds()) if first_waiting else None
        return {
            "overall_status": "DEGRADED"
            if active or "DEGRADED" in services.values() or queued > 30 or (age or 0) > 900
            else "HEALTHY",
            "services": [
                {"name": name, "status": value, "checked_at": seen, "detail": None}
                for name, value in services.items()
            ],
            "storage": [
                {
                    **row,
                    "source_id": row["id"],
                    **current_storage.get(
                        row["id"],
                        {
                            "total_bytes": None,
                            "used_bytes": None,
                            "free_bytes": None,
                        },
                    ),
                }
                for row in rows
            ],
            "resources": self.derived,
            "tasks": {
                "queued": queued,
                "running": sum(statuses.get(key, 0) for key in jobs.RUNNING),
                "failed": statuses.get("failed", 0),
                "stalled": sum(item["category"] == "task" for item in active),
                "oldest_queued_seconds": int(age) if age is not None else None,
            },
            "ai_budget": budgets,
            "last_backup": backup_payload(last) if last else None,
            "active_incidents": active,
            "recent_recoveries": [incident_view(row) for row in records if row["resolved_at"]][:20],
            "checked_at": seen,
        }
