"""Add the persistent v0.4 automation engine and service ledgers."""

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ai_admissions",
        sa.Column("request_id", sa.Text(), nullable=False),
        sa.Column("budget_day", sa.Text(), nullable=False),
        sa.Column("tier", sa.Text(), nullable=False),
        sa.Column("trigger_source", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("reserved_tokens", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("tier IN ('L2', 'L3')", name="ck_ai_admission_tier"),
        sa.CheckConstraint(
            "trigger_source IN ('user', 'background')", name="ck_ai_admission_source"
        ),
        sa.PrimaryKeyConstraint("request_id"),
    )
    op.create_index(
        "idx_ai_admissions_budget",
        "ai_admissions",
        ["budget_day", "tier", "trigger_source", "status"],
        unique=False,
    )
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("actor_type", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.Text(), nullable=True),
        sa.Column("asset_id", sa.Text(), nullable=True),
        sa.Column("rule_id", sa.Text(), nullable=True),
        sa.Column("operation_id", sa.Text(), nullable=True),
        sa.Column("detail_json", sa.Text(), server_default="{}", nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_audit_events_asset", "audit_events", ["asset_id", "created_at"], unique=False
    )
    op.create_index("idx_audit_events_created", "audit_events", ["created_at", "id"], unique=False)
    op.create_index(
        "idx_audit_events_rule", "audit_events", ["rule_id", "created_at"], unique=False
    )
    op.create_table(
        "automation_events",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("event_key", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("parent_id", sa.Text(), nullable=True),
        sa.Column("origin_rule_id", sa.Text(), nullable=True),
        sa.Column("target_rule_id", sa.Text(), nullable=True),
        sa.Column("depth", sa.Integer(), server_default="0", nullable=False),
        sa.Column("status", sa.Text(), server_default="pending", nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("planned_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["parent_id"], ["automation_events.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_key"),
    )
    op.create_index(
        "idx_automation_events_ready", "automation_events", ["status", "created_at"], unique=False
    )
    op.create_table(
        "automation_rules",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("current", sa.Boolean(), server_default="1", nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="0", nullable=False),
        sa.Column("priority", sa.Integer(), server_default="100", nullable=False),
        sa.Column("trigger", sa.Text(), nullable=False),
        sa.Column("conditions_json", sa.Text(), nullable=True),
        sa.Column("actions_json", sa.Text(), nullable=False),
        sa.Column("cooldown_seconds", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_executions", sa.Integer(), nullable=True),
        sa.Column("dry_run", sa.Boolean(), server_default="1", nullable=False),
        sa.Column("execution_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_executed_at", sa.DateTime(), nullable=True),
        sa.Column("last_failure_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", "version"),
    )
    op.create_index(
        "idx_automation_rules_current",
        "automation_rules",
        ["id"],
        unique=True,
        sqlite_where=sa.text("current = 1"),
    )
    op.create_index(
        "idx_automation_rules_trigger",
        "automation_rules",
        ["trigger", "current", "enabled", "priority"],
        unique=False,
    )
    op.create_table(
        "health_incidents",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("scope_key", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("expected_device_id", sa.Text(), nullable=True),
        sa.Column("details_json", sa.Text(), server_default="{}", nullable=False),
        sa.Column("opened_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_health_incidents_active",
        "health_incidents",
        ["kind", "scope_key"],
        unique=True,
        sqlite_where=sa.text("resolved_at IS NULL"),
    )
    op.create_table(
        "notification_outbox",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("dedup_key", sa.Text(), nullable=False),
        sa.Column("provider_uuid", sa.Text(), nullable=False),
        sa.Column("recipient", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="PENDING", nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("available_at", sa.DateTime(), nullable=False),
        sa.Column("lease_until", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedup_key"),
        sa.UniqueConstraint("provider_uuid"),
    )
    op.create_index(
        "idx_notification_outbox_ready",
        "notification_outbox",
        ["status", "available_at"],
        unique=False,
    )
    op.create_table(
        "scheduler_state",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("cursor", sa.Text(), nullable=True),
        sa.Column("next_run_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_table(
        "automation_runs",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("event_id", sa.Text(), nullable=False),
        sa.Column("rule_id", sa.Text(), nullable=False),
        sa.Column("rule_version", sa.Integer(), nullable=False),
        sa.Column("rule_snapshot_json", sa.Text(), nullable=False),
        sa.Column("dry_run", sa.Boolean(), nullable=False),
        sa.Column("matched", sa.Boolean(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["event_id"], ["automation_events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["rule_id", "rule_version"],
            ["automation_rules.id", "automation_rules.version"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", "rule_id", "rule_version"),
    )
    op.create_index(
        "idx_automation_runs_created", "automation_runs", ["created_at", "id"], unique=False
    )
    op.create_index(
        "idx_automation_runs_rule", "automation_runs", ["rule_id", "created_at"], unique=False
    )
    op.create_table(
        "automation_action_runs",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("action_type", sa.Text(), nullable=False),
        sa.Column("params_json", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("available_at", sa.DateTime(), nullable=False),
        sa.Column("job_id", sa.Text(), nullable=True),
        sa.Column("result_json", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["job_id"], ["index_jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["run_id"], ["automation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
        sa.UniqueConstraint("run_id", "ordinal"),
    )
    op.create_index(
        "idx_automation_actions_ready",
        "automation_action_runs",
        ["status", "available_at"],
        unique=False,
    )
    op.create_table(
        "inbox_items",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("origin_key", sa.Text(), nullable=False),
        sa.Column("asset_id", sa.Text(), nullable=True),
        sa.Column("source_id", sa.Text(), nullable=True),
        sa.Column("duplicate_of_asset_id", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=True),
        sa.Column("relative_path", sa.Text(), nullable=True),
        sa.Column("staged_relative_path", sa.Text(), nullable=True),
        sa.Column("sha256", sa.Text(), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=True),
        sa.Column("mime_type", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["asset_id"], ["assets.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["duplicate_of_asset_id"], ["assets.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_id"], ["data_sources.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("channel", "origin_key"),
    )
    op.create_index("idx_inbox_items_sha256", "inbox_items", ["sha256"], unique=False)
    op.create_index("idx_inbox_items_status", "inbox_items", ["status", "created_at"], unique=False)
    op.create_table(
        "asset_operations",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("asset_id", sa.Text(), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("operation_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("from_path", sa.Text(), nullable=False),
        sa.Column("to_path", sa.Text(), nullable=False),
        sa.Column("staged_path", sa.Text(), nullable=True),
        sa.Column("from_device_id", sa.Text(), nullable=True),
        sa.Column("to_device_id", sa.Text(), nullable=True),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("undo_of", sa.Text(), nullable=True),
        sa.Column("action_run_id", sa.Text(), nullable=True),
        sa.Column("worker_id", sa.Text(), nullable=True),
        sa.Column("lease_until", sa.DateTime(), nullable=True),
        sa.Column("fence", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["action_run_id"], ["automation_action_runs.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["undo_of"],
            ["asset_operations.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
        sa.UniqueConstraint("undo_of"),
    )
    op.create_index(
        "idx_asset_operations_asset", "asset_operations", ["asset_id", "created_at"], unique=False
    )
    op.create_index(
        "idx_asset_operations_status", "asset_operations", ["status", "updated_at"], unique=False
    )
    op.add_column("agy_call_logs", sa.Column("request_id", sa.Text(), nullable=True))
    op.add_column("agy_call_logs", sa.Column("trigger_source", sa.Text(), nullable=True))
    op.add_column(
        "agy_call_logs", sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column("agy_call_logs", sa.Column("fallback_reason", sa.Text(), nullable=True))
    op.add_column(
        "agy_call_logs",
        sa.Column("tokens_estimated", sa.Boolean(), server_default="0", nullable=False),
    )
    op.add_column("data_sources", sa.Column("expected_device_id", sa.Text(), nullable=True))
    op.add_column("data_sources", sa.Column("warn_free_pct", sa.Integer(), nullable=True))
    op.add_column("data_sources", sa.Column("crit_free_pct", sa.Integer(), nullable=True))
    op.add_column("data_sources", sa.Column("last_health_state", sa.Text(), nullable=True))
    op.add_column("index_jobs", sa.Column("worker_id", sa.Text(), nullable=True))
    op.add_column("index_jobs", sa.Column("lease_until", sa.DateTime(), nullable=True))
    op.add_column("index_jobs", sa.Column("heartbeat_at", sa.DateTime(), nullable=True))
    op.add_column(
        "index_jobs", sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column(
        "index_jobs", sa.Column("max_retries", sa.Integer(), server_default="3", nullable=False)
    )
    op.add_column(
        "index_jobs", sa.Column("fence", sa.Integer(), server_default="0", nullable=False)
    )

    op.create_index("idx_automation_actions_job", "automation_action_runs", ["job_id"])
    op.create_index("idx_inbox_items_source_path", "inbox_items", ["source_id", "relative_path"])
    seed_rules()


def seed_rules():
    table = sa.table(
        "automation_rules",
        sa.column("id", sa.Text),
        sa.column("version", sa.Integer),
        sa.column("name", sa.Text),
        sa.column("description", sa.Text),
        sa.column("priority", sa.Integer),
        sa.column("trigger", sa.Text),
        sa.column("conditions_json", sa.Text),
        sa.column("actions_json", sa.Text),
        sa.column("cooldown_seconds", sa.Integer),
        sa.column("created_at", sa.DateTime),
        sa.column("updated_at", sa.DateTime),
    )
    created = datetime.now(UTC).replace(tzinfo=None)
    op.bulk_insert(
        table,
        [
            {
                "id": rule_id,
                "version": 1,
                "name": name,
                "description": description,
                "priority": priority,
                "trigger": trigger,
                "conditions_json": conditions,
                "actions_json": actions,
                "cooldown_seconds": cooldown,
                "created_at": created,
                "updated_at": created,
            }
            for rule_id, name, description, priority, trigger, conditions, actions, cooldown in TEMPLATES
        ],
    )


def downgrade():
    op.drop_index("idx_inbox_items_source_path", table_name="inbox_items")
    op.drop_index("idx_automation_actions_job", table_name="automation_action_runs")
    op.drop_column("index_jobs", "fence")
    op.drop_column("index_jobs", "max_retries")
    op.drop_column("index_jobs", "retry_count")
    op.drop_column("index_jobs", "heartbeat_at")
    op.drop_column("index_jobs", "lease_until")
    op.drop_column("index_jobs", "worker_id")
    op.drop_column("data_sources", "last_health_state")
    op.drop_column("data_sources", "crit_free_pct")
    op.drop_column("data_sources", "warn_free_pct")
    op.drop_column("data_sources", "expected_device_id")
    op.drop_column("agy_call_logs", "tokens_estimated")
    op.drop_column("agy_call_logs", "fallback_reason")
    op.drop_column("agy_call_logs", "retry_count")
    op.drop_column("agy_call_logs", "trigger_source")
    op.drop_column("agy_call_logs", "request_id")
    op.drop_index("idx_asset_operations_status", table_name="asset_operations")
    op.drop_index("idx_asset_operations_asset", table_name="asset_operations")
    op.drop_table("asset_operations")
    op.drop_index("idx_inbox_items_status", table_name="inbox_items")
    op.drop_index("idx_inbox_items_sha256", table_name="inbox_items")
    op.drop_table("inbox_items")
    op.drop_index("idx_automation_actions_ready", table_name="automation_action_runs")
    op.drop_table("automation_action_runs")
    op.drop_index("idx_automation_runs_rule", table_name="automation_runs")
    op.drop_index("idx_automation_runs_created", table_name="automation_runs")
    op.drop_table("automation_runs")
    op.drop_table("scheduler_state")
    op.drop_index("idx_notification_outbox_ready", table_name="notification_outbox")
    op.drop_table("notification_outbox")
    op.drop_index(
        "idx_health_incidents_active",
        table_name="health_incidents",
        sqlite_where=sa.text("resolved_at IS NULL"),
    )
    op.drop_table("health_incidents")
    op.drop_index("idx_automation_rules_trigger", table_name="automation_rules")
    op.drop_index(
        "idx_automation_rules_current",
        table_name="automation_rules",
        sqlite_where=sa.text("current = 1"),
    )
    op.drop_table("automation_rules")
    op.drop_index("idx_automation_events_ready", table_name="automation_events")
    op.drop_table("automation_events")
    op.drop_index("idx_audit_events_rule", table_name="audit_events")
    op.drop_index("idx_audit_events_created", table_name="audit_events")
    op.drop_index("idx_audit_events_asset", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_index("idx_ai_admissions_budget", table_name="ai_admissions")
    op.drop_table("ai_admissions")


# Frozen template definitions for this revision.
TEMPLATES = (
    (
        "pdf-ocr",
        "新增 PDF 索引与 OCR",
        "新索引的无文字 PDF 进入 OCR 队列。",
        10,
        "asset.indexed",
        '{"and":[{"field":"extension","op":"eq","value":".pdf"},{"field":"has_text","op":"eq","value":false}]}',
        '[{"params":{},"type":"ocr"}]',
        0,
    ),
    (
        "image-index",
        "新增图片索引",
        "为新接收的图片创建索引任务。",
        20,
        "asset.received",
        '{"field":"file_type","op":"eq","value":"images"}',
        '[{"params":{},"type":"index"}]',
        0,
    ),
    (
        "feishu-organize",
        "飞书文件智能整理",
        "为已索引的飞书文件生成整理建议。",
        30,
        "asset.indexed",
        '{"field":"channel","op":"in","value":["feishu_file","feishu_image","feishu_note"]}',
        '[{"params":{},"type":"organize"}]',
        0,
    ),
    (
        "review-low-confidence",
        "低置信度人工确认",
        "将需要确认的归档建议保留在待审核队列。",
        40,
        "asset.pending_review",
        None,
        '[{"params":{},"type":"request_review"}]',
        0,
    ),
    (
        "duplicate-report",
        "重复文件报告",
        "生成只读重复文件报告任务。",
        50,
        "asset.duplicate_detected",
        None,
        '[{"params":{},"type":"duplicate_report"}]',
        0,
    ),
    (
        "inbox-reminder",
        "收件箱待办提醒",
        "每日检查超时待确认项。",
        60,
        "schedule.daily",
        '{"field":"pending_seconds","op":"gte","value":86400}',
        '[{"params":{},"type":"notify_feishu"}]',
        0,
    ),
    (
        "storage-alert",
        "磁盘空间告警",
        "将磁盘空间告警加入飞书发送队列。",
        70,
        "storage.low_space",
        None,
        '[{"params":{},"type":"notify_feishu"}]',
        3600,
    ),
    (
        "daily-brief",
        "每日资产简报",
        "根据本地数据生成资产简报。",
        80,
        "schedule.daily",
        None,
        '[{"params":{},"type":"generate_brief"}]',
        0,
    ),
)
