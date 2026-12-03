"""Local commands that never invoke the external AI provider."""

import os
import re
from types import SimpleNamespace

from sqlalchemy import func, select

from app.api.v1.inbox import apply_item
from app.core.errors import ApiError
from app.database.engine import utcnow
from app.models.tables import (
    asset_operations,
    assets,
    automation_rules,
    health_incidents,
    inbox_items,
    index_jobs,
)
from app.notifications.brief import brief
from app.services.asset_operations import AssetOperations

COMMANDS = {"待处理", "任务", "失败", "重复", "磁盘", "规则", "简报", "历史", "帮助"}
EXPLICIT = re.compile(r"(确认|撤销)[\s：:]+([a-fA-F0-9-]{36})")


def handle(assistant, row, text, settings):
    value = text.strip()
    match = EXPLICIT.fullmatch(value)
    if match:
        action, item_id = match.groups()
        try:
            if action == "撤销":
                AssetOperations(assistant.db, assistant.guard).undo(item_id, actor="user_feishu")
                assistant.runner.notify()
                assistant.reply(row, "已撤销该操作。")
            else:
                state = SimpleNamespace(
                    db=assistant.db,
                    guard=assistant.guard,
                    config=assistant.worker.config,
                    runner=assistant.runner,
                )
                apply_item(state, item_id, "confirm", actor="user_feishu")
                assistant.reply(row, "已确认归档。")
        except ApiError:
            assistant.reply(row, "该记录当前无法执行。请查看「待处理」或「历史」核对编号与状态。")
        return "local_operation"
    if value not in COMMANDS:
        return None
    with assistant.db.read() as conn:
        message = report(conn, value, settings)
    if value == "磁盘":
        try:
            info = os.statvfs(assistant.worker.config.db_path.parent)
            message += f"\n状态盘可用 {info.f_frsize * info.f_bavail / (1024**3):.1f} GiB，空闲 inode {info.f_favail}。"
        except OSError:
            pass
    assistant.reply(row, message)
    return "local_report"


def report(conn, command, settings):
    if command == "帮助":
        return "可用命令：状态、最近、待处理、任务、失败、重复、磁盘、规则、简报、历史、帮助。使用「确认 <收件 ID>」或「撤销 <操作 ID>」选择记录。"
    if command == "简报":
        return brief(conn, utcnow(), settings)["text"]
    if command == "待处理":
        rows = conn.execute(
            select(inbox_items.c.id, inbox_items.c.filename)
            .where(
                inbox_items.c.status.in_(("PENDING_REVIEW", "UNDONE")),
            )
            .order_by(inbox_items.c.updated_at.desc())
            .limit(5)
        ).all()
        return "待处理收件：\n" + (
            "\n".join(f"{i}. {item.filename} · {item.id}" for i, item in enumerate(rows, 1))
            or "暂无。"
        )
    if command == "历史":
        rows = conn.execute(
            select(
                asset_operations.c.id, asset_operations.c.operation_type, asset_operations.c.status
            )
            .order_by(asset_operations.c.updated_at.desc())
            .limit(5)
        ).all()
        return "最近操作：\n" + (
            "\n".join(
                f"{i}. {item.operation_type} · {item.status} · {item.id}"
                for i, item in enumerate(rows, 1)
            )
            or "暂无。"
        )
    if command == "任务":
        rows = dict(
            conn.execute(
                select(index_jobs.c.status, func.count()).group_by(index_jobs.c.status)
            ).all()
        )
        running = rows.get("scanning", 0) + rows.get("parsing", 0)
        return (
            f"任务：排队 {rows.get('pending', 0)}，运行 {running}，失败 {rows.get('failed', 0)}。"
        )
    if command == "失败":
        rows = conn.execute(
            select(index_jobs.c.id, index_jobs.c.job_type)
            .where(
                index_jobs.c.status == "failed",
            )
            .order_by(index_jobs.c.finished_at.desc())
            .limit(5)
        ).all()
        return "最近失败任务：\n" + (
            "\n".join(f"{task.job_type} · {task.id}" for task in rows) or "暂无。"
        )
    if command == "重复":
        groups = conn.scalar(
            select(func.count()).select_from(
                select(assets.c.sha256)
                .where(assets.c.sha256 != "")
                .group_by(assets.c.sha256)
                .having(func.count() > 1)
                .subquery()
            )
        )
        return f"检测到 {groups} 组重复文件。可到 Web 端查看详情。"
    if command == "磁盘":
        rows = conn.execute(
            select(health_incidents.c.kind, health_incidents.c.status)
            .where(
                health_incidents.c.kind.in_(("disk", "mount")),
                health_incidents.c.resolved_at.is_(None),
            )
            .order_by(health_incidents.c.opened_at.desc())
            .limit(5)
        ).all()
        return "存储告警：\n" + (
            "\n".join(f"{item.kind} · {item.status}" for item in rows) or "暂无活跃告警。"
        )
    rows = conn.execute(
        select(automation_rules.c.name, automation_rules.c.enabled, automation_rules.c.dry_run)
        .where(automation_rules.c.current.is_(True))
        .order_by(automation_rules.c.priority)
    ).all()
    return "自动化规则：\n" + "\n".join(
        f"{item.name} · "
        + ("演练" if item.enabled and item.dry_run else "启用" if item.enabled else "停用")
        for item in rows
    )
