from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    text,
)

metadata = MetaData()

users = Table(
    "users",
    metadata,
    Column("id", Text, primary_key=True),
    Column("username", Text, nullable=False, unique=True),
    Column("password_hash", Text, nullable=False),
    Column("created_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
)
sessions = Table(
    "sessions",
    metadata,
    Column("id", Text, primary_key=True),
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("csrf_token", Text, nullable=False),
    Column("expires_at", DateTime, nullable=False),
    Column("created_at", DateTime, nullable=False),
)
data_sources = Table(
    "data_sources",
    metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("root_path", Text, nullable=False, unique=True),
    Column("enabled", Boolean, nullable=False, server_default="1"),
    Column("watch_enabled", Boolean, nullable=False, server_default="0"),
    Column("exclude_patterns_json", Text, nullable=False, server_default="[]"),
    Column("last_scanned_at", DateTime),
    Column("status", Text, nullable=False, server_default="healthy"),
    Column("require_sentinel", Boolean, nullable=False, server_default="0"),
    Column("last_error", Text),
    Column("expected_device_id", Text),
    Column("warn_free_pct", Integer),
    Column("crit_free_pct", Integer),
    Column("last_health_state", Text),
    Column("created_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
)
assets = Table(
    "assets",
    metadata,
    Column("id", Text, primary_key=True),
    Column("source_id", ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False),
    Column("relative_path", Text, nullable=False),
    Column("directory", Text, nullable=False),
    Column("filename", Text, nullable=False),
    Column("extension", Text, nullable=False),
    Column("mime_type", Text, nullable=False),
    Column("category", Text, nullable=False),
    Column("size_bytes", Integer, nullable=False),
    Column("mtime_ns", Integer, nullable=False),
    Column("modified_at", DateTime, nullable=False),
    Column("sha256", Text, nullable=False),
    Column("index_status", Text, nullable=False),
    Column("extraction_status", Text, nullable=False),
    Column("error_message", Text),
    Column("metadata_json", Text, nullable=False, server_default="{}"),
    Column("thumbnail_path", Text),
    Column("summary", Text),
    Column("summary_source", Text, nullable=False, server_default="none"),
    Column("organize_status", Text, nullable=False, server_default="unorganized"),
    Column("suggested_folder", Text),
    Column("suggested_tags_json", Text, nullable=False, server_default="[]"),
    Column("suggested_summary", Text),
    Column("organize_confidence", Float),
    Column("organize_reason", Text),
    Column("organize_error", Text),
    Column("organized_at", DateTime),
    Column("created_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
    UniqueConstraint("source_id", "relative_path"),
)
Index("idx_assets_source_id", assets.c.source_id)
Index("idx_assets_sha256", assets.c.sha256)
Index("idx_assets_category", assets.c.category)
Index("idx_assets_modified_at", assets.c.modified_at)

asset_contents = Table(
    "asset_contents",
    metadata,
    Column("asset_id", ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True),
    Column("raw_text", Text, nullable=False, server_default=""),
    Column("segmented_text", Text, nullable=False, server_default=""),
    Column("pages_json", Text),
    Column("char_count", Integer, nullable=False, server_default="0"),
    Column("text_source", Text, nullable=False, server_default="native"),
    Column("ocr_status", Text, nullable=False, server_default="none"),
    Column("ocr_error", Text),
    Column("ocr_updated_at", DateTime),
    Column("updated_at", DateTime, nullable=False),
)
tags = Table(
    "tags",
    metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False, unique=True),
    Column("color", Text, nullable=False, server_default="#5E6AD2"),
    Column("created_at", DateTime, nullable=False),
)
asset_tags = Table(
    "asset_tags",
    metadata,
    Column("asset_id", ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
    Column("source", Text, nullable=False, server_default="manual"),
)
index_jobs = Table(
    "index_jobs",
    metadata,
    Column("id", Text, primary_key=True),
    Column("source_id", ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False),
    Column("mode", Text, nullable=False),
    Column("job_type", Text, nullable=False, server_default="scan"),
    Column("priority", Integer, nullable=False, server_default="0"),
    Column("paused_at", DateTime),
    Column("worker_id", Text),
    Column("lease_until", DateTime),
    Column("heartbeat_at", DateTime),
    Column("retry_count", Integer, nullable=False, server_default="0"),
    Column("max_retries", Integer, nullable=False, server_default="3"),
    Column("fence", Integer, nullable=False, server_default="0"),
    Column("status", Text, nullable=False),
    Column("total_files", Integer, nullable=False, server_default="0"),
    Column("processed_files", Integer, nullable=False, server_default="0"),
    Column("succeeded_files", Integer, nullable=False, server_default="0"),
    Column("failed_files", Integer, nullable=False, server_default="0"),
    Column("error_message", Text),
    Column("started_at", DateTime),
    Column("finished_at", DateTime),
    Column("created_at", DateTime, nullable=False),
)
access_history = Table(
    "access_history",
    metadata,
    Column("id", Text, primary_key=True),
    Column("asset_id", ForeignKey("assets.id", ondelete="CASCADE"), nullable=False),
    Column("accessed_at", DateTime, nullable=False),
)
Index("idx_access_history_accessed_at", access_history.c.accessed_at)
settings = Table(
    "settings",
    metadata,
    Column("key", Text, primary_key=True),
    Column("value_json", Text, nullable=False),
    Column("updated_at", DateTime, nullable=False),
)


ai_models = Table(
    "ai_models",
    metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("version", Text, nullable=False),
    Column("model_type", Text, nullable=False),
    Column("local_path", Text),
    Column("size_bytes", Integer, nullable=False, server_default="0"),
    Column("status", Text, nullable=False, server_default="not_downloaded"),
    Column("enabled", Boolean, nullable=False, server_default="0"),
    Column("loaded", Boolean, nullable=False, server_default="0"),
    Column("updated_at", DateTime, nullable=False),
)
asset_chunks = Table(
    "asset_chunks",
    metadata,
    Column("id", Text, primary_key=True),
    Column("asset_id", ForeignKey("assets.id", ondelete="CASCADE"), nullable=False),
    Column("chunk_index", Integer, nullable=False),
    Column("page_number", Integer),
    Column("text_content", Text, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("created_at", DateTime, nullable=False),
)
asset_embeddings = Table(
    "asset_embeddings",
    metadata,
    Column("id", Text, primary_key=True),
    Column("asset_id", ForeignKey("assets.id", ondelete="CASCADE"), nullable=False),
    Column("chunk_id", ForeignKey("asset_chunks.id", ondelete="CASCADE")),
    Column("model_id", ForeignKey("ai_models.id"), nullable=False),
    Column("modality", Text, nullable=False),
    Column("dim", Integer, nullable=False),
    Column("vector_blob", LargeBinary, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("created_at", DateTime, nullable=False),
)
search_history = Table(
    "search_history",
    metadata,
    Column("id", Text, primary_key=True),
    Column("query", Text, nullable=False),
    Column("mode", Text, nullable=False),
    Column("result_count", Integer, nullable=False),
    Column("created_at", DateTime, nullable=False),
)
backup_records = Table(
    "backup_records",
    metadata,
    Column("id", Text, primary_key=True),
    Column("filename", Text, nullable=False, unique=True),
    Column("size_bytes", Integer, nullable=False),
    Column("integrity_status", Text, nullable=False),
    Column("trigger", Text, nullable=False),
    Column("error_message", Text),
    Column("created_at", DateTime, nullable=False),
)

ocr_job_assets = Table(
    "ocr_job_assets",
    metadata,
    Column("job_id", ForeignKey("index_jobs.id", ondelete="CASCADE"), primary_key=True),
    Column("asset_id", ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True),
)

Index("idx_asset_chunks_asset_order", asset_chunks.c.asset_id, asset_chunks.c.chunk_index)
Index("idx_asset_embeddings_asset_model", asset_embeddings.c.asset_id, asset_embeddings.c.model_id)
Index("idx_asset_embeddings_chunk_id", asset_embeddings.c.chunk_id)
Index("idx_asset_embeddings_model_dim", asset_embeddings.c.model_id, asset_embeddings.c.dim)
Index("idx_ocr_job_assets_asset_id", ocr_job_assets.c.asset_id)


organize_logs = Table(
    "organize_logs",
    metadata,
    Column("id", Text, primary_key=True),
    Column("asset_id", ForeignKey("assets.id", ondelete="CASCADE"), nullable=False),
    Column("action", Text, nullable=False),
    Column("from_path", Text, nullable=False),
    Column("to_path", Text, nullable=False),
    Column("operator", Text, nullable=False),
    Column("confidence", Float),
    Column("reason", Text),
    Column("created_at", DateTime, nullable=False),
)
Index(
    "idx_organize_logs_asset_created", organize_logs.c.asset_id, organize_logs.c.created_at.desc()
)
organize_job_assets = Table(
    "organize_job_assets",
    metadata,
    Column("job_id", ForeignKey("index_jobs.id", ondelete="CASCADE"), primary_key=True),
    Column("asset_id", ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True),
)


feishu_events = Table(
    "feishu_events",
    metadata,
    Column("id", Text, primary_key=True),
    Column("event_id", Text, unique=True),
    Column("message_id", Text, unique=True),
    Column("chat_id", Text, nullable=False),
    Column("open_id", Text, nullable=False),
    Column("message_type", Text, nullable=False),
    Column("payload_json", Text),
    Column("status", Text, nullable=False, server_default="queued"),
    Column("attempt_count", Integer, nullable=False, server_default="0"),
    Column("next_attempt_at", DateTime),
    Column("lease_until", DateTime),
    Column("effect_state", Text, nullable=False, server_default="none"),
    Column("effect_ref_json", Text),
    Column("error_code", Text),
    Column("received_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
    Column("finished_at", DateTime),
    CheckConstraint("message_type IN ('text','image','file')", name="ck_feishu_message_type"),
    CheckConstraint(
        "status IN ('queued','processing','retry_wait','completed','failed','needs_review')",
        name="ck_feishu_event_status",
    ),
    CheckConstraint(
        "effect_state IN ('none','prepared','applied','replying','replied')",
        name="ck_feishu_effect_state",
    ),
    CheckConstraint("attempt_count >= 0", name="ck_feishu_attempts"),
    CheckConstraint(
        "payload_json IS NULL OR (json_valid(payload_json) AND "
        "length(CAST(payload_json AS BLOB)) <= 16384)",
        name="ck_feishu_payload",
    ),
    CheckConstraint("event_id IS NOT NULL OR message_id IS NOT NULL", name="ck_feishu_identity"),
)
Index(
    "idx_feishu_dispatch",
    feishu_events.c.status,
    feishu_events.c.next_attempt_at,
    feishu_events.c.received_at,
    feishu_events.c.id,
)
Index("idx_feishu_leases", feishu_events.c.status, feishu_events.c.lease_until)
Index("idx_feishu_retention", feishu_events.c.finished_at)

feishu_sessions = Table(
    "feishu_sessions",
    metadata,
    Column("chat_id", Text, primary_key=True),
    Column("open_id", Text, nullable=False),
    Column("revision", Integer, nullable=False, server_default="0"),
    Column("candidate_asset_ids_json", Text, nullable=False, server_default="[]"),
    Column("candidate_reply_message_id", Text),
    Column("candidates_expire_at", DateTime),
    Column("turn_summaries_json", Text, nullable=False, server_default="[]"),
    Column("pending_action_json", Text),
    Column("pending_expires_at", DateTime),
    Column("last_action_asset_id", Text, ForeignKey("assets.id", ondelete="SET NULL")),
    Column("last_archive_log_id", Text, ForeignKey("organize_logs.id", ondelete="SET NULL")),
    Column("updated_at", DateTime, nullable=False),
)
Index("idx_feishu_session_expiry", feishu_sessions.c.updated_at)

feishu_audit_logs = Table(
    "feishu_audit_logs",
    metadata,
    Column("id", Text, primary_key=True),
    Column("event_row_id", Text, ForeignKey("feishu_events.id", ondelete="SET NULL")),
    Column("direction", Text, nullable=False),
    Column("chat_id", Text, nullable=False),
    Column("open_id", Text, nullable=False),
    Column("message_type", Text, nullable=False),
    Column("intent", Text),
    Column("asset_id", Text, ForeignKey("assets.id", ondelete="SET NULL")),
    Column("filename", Text),
    Column("status", Text, nullable=False),
    Column("error_message", Text),
    Column("created_at", DateTime, nullable=False),
)
Index("idx_feishu_audit_created", feishu_audit_logs.c.created_at, feishu_audit_logs.c.id)
Index(
    "idx_feishu_audit_chat",
    feishu_audit_logs.c.chat_id,
    feishu_audit_logs.c.created_at,
    feishu_audit_logs.c.id,
)


agy_call_logs = Table(
    "agy_call_logs",
    metadata,
    Column("id", Text, primary_key=True),
    Column("task_type", Text, nullable=False),
    Column("tier", Text, nullable=False),
    Column("model", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("duration_ms", Integer, nullable=False),
    Column("input_tokens", Integer),
    Column("output_tokens", Integer),
    Column("thinking_tokens", Integer),
    Column("total_tokens", Integer),
    Column("error_message", Text),
    Column("created_at", DateTime, nullable=False),
    Column("request_id", Text),
    Column("trigger_source", Text),
    Column("retry_count", Integer, nullable=False, server_default="0"),
    Column("fallback_reason", Text),
    Column("tokens_estimated", Boolean, nullable=False, server_default="0"),
    CheckConstraint("tier IN ('L2', 'L3')", name="ck_agy_tier"),
    CheckConstraint("status IN ('success', 'failed')", name="ck_agy_status"),
)
Index("idx_agy_call_logs_created_at", agy_call_logs.c.created_at)


automation_rules = Table(
    "automation_rules",
    metadata,
    Column("id", Text, primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("current", Boolean, nullable=False, server_default="1"),
    Column("name", Text, nullable=False),
    Column("description", Text, nullable=False),
    Column("enabled", Boolean, nullable=False, server_default="0"),
    Column("priority", Integer, nullable=False, server_default="100"),
    Column("trigger", Text, nullable=False),
    Column("conditions_json", Text),
    Column("actions_json", Text, nullable=False),
    Column("cooldown_seconds", Integer, nullable=False, server_default="0"),
    Column("max_executions", Integer),
    Column("dry_run", Boolean, nullable=False, server_default="1"),
    Column("execution_count", Integer, nullable=False, server_default="0"),
    Column("last_executed_at", DateTime),
    Column("last_failure_reason", Text),
    Column("created_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
)
Index(
    "idx_automation_rules_current",
    automation_rules.c.id,
    unique=True,
    sqlite_where=text("current = 1"),
)
Index(
    "idx_automation_rules_trigger",
    automation_rules.c.trigger,
    automation_rules.c.current,
    automation_rules.c.enabled,
    automation_rules.c.priority,
)

automation_events = Table(
    "automation_events",
    metadata,
    Column("id", Text, primary_key=True),
    Column("event_key", Text, nullable=False, unique=True),
    Column("event_type", Text, nullable=False),
    Column("payload_json", Text, nullable=False),
    Column("parent_id", ForeignKey("automation_events.id", ondelete="SET NULL")),
    Column("origin_rule_id", Text),
    Column("target_rule_id", Text),
    Column("depth", Integer, nullable=False, server_default="0"),
    Column("status", Text, nullable=False, server_default="pending"),
    Column("created_at", DateTime, nullable=False),
    Column("planned_at", DateTime),
)
Index("idx_automation_events_ready", automation_events.c.status, automation_events.c.created_at)

automation_runs = Table(
    "automation_runs",
    metadata,
    Column("id", Text, primary_key=True),
    Column("event_id", ForeignKey("automation_events.id", ondelete="CASCADE"), nullable=False),
    Column("rule_id", Text, nullable=False),
    Column("rule_version", Integer, nullable=False),
    Column("rule_snapshot_json", Text, nullable=False),
    Column("dry_run", Boolean, nullable=False),
    Column("matched", Boolean, nullable=False),
    Column("status", Text, nullable=False),
    Column("error_message", Text),
    Column("created_at", DateTime, nullable=False),
    Column("started_at", DateTime),
    Column("finished_at", DateTime),
    ForeignKeyConstraint(
        ("rule_id", "rule_version"), ("automation_rules.id", "automation_rules.version")
    ),
    UniqueConstraint("event_id", "rule_id", "rule_version"),
)
Index("idx_automation_runs_created", automation_runs.c.created_at, automation_runs.c.id)
Index("idx_automation_runs_rule", automation_runs.c.rule_id, automation_runs.c.created_at)

automation_action_runs = Table(
    "automation_action_runs",
    metadata,
    Column("id", Text, primary_key=True),
    Column("run_id", ForeignKey("automation_runs.id", ondelete="CASCADE"), nullable=False),
    Column("ordinal", Integer, nullable=False),
    Column("idempotency_key", Text, nullable=False, unique=True),
    Column("action_type", Text, nullable=False),
    Column("params_json", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("attempt_count", Integer, nullable=False, server_default="0"),
    Column("available_at", DateTime, nullable=False),
    Column("job_id", ForeignKey("index_jobs.id", ondelete="SET NULL")),
    Column("result_json", Text),
    Column("error_message", Text),
    Column("created_at", DateTime, nullable=False),
    Column("finished_at", DateTime),
    UniqueConstraint("run_id", "ordinal"),
)
Index(
    "idx_automation_actions_ready",
    automation_action_runs.c.status,
    automation_action_runs.c.available_at,
)

Index("idx_automation_actions_job", automation_action_runs.c.job_id)

inbox_items = Table(
    "inbox_items",
    metadata,
    Column("id", Text, primary_key=True),
    Column("channel", Text, nullable=False),
    Column("origin_key", Text, nullable=False),
    Column("asset_id", ForeignKey("assets.id", ondelete="SET NULL")),
    Column("source_id", ForeignKey("data_sources.id", ondelete="SET NULL")),
    Column("duplicate_of_asset_id", ForeignKey("assets.id", ondelete="SET NULL")),
    Column("status", Text, nullable=False),
    Column("filename", Text),
    Column("relative_path", Text),
    Column("staged_relative_path", Text),
    Column("sha256", Text),
    Column("size_bytes", Integer),
    Column("mime_type", Text),
    Column("error_message", Text),
    Column("created_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
    UniqueConstraint("channel", "origin_key"),
)
Index("idx_inbox_items_sha256", inbox_items.c.sha256)
Index("idx_inbox_items_status", inbox_items.c.status, inbox_items.c.created_at)

Index("idx_inbox_items_source_path", inbox_items.c.source_id, inbox_items.c.relative_path)

ai_admissions = Table(
    "ai_admissions",
    metadata,
    Column("request_id", Text, primary_key=True),
    Column("budget_day", Text, nullable=False),
    Column("tier", Text, nullable=False),
    Column("trigger_source", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("reserved_tokens", Integer),
    Column("created_at", DateTime, nullable=False),
    Column("expires_at", DateTime),
    CheckConstraint("tier IN ('L2', 'L3')", name="ck_ai_admission_tier"),
    CheckConstraint("trigger_source IN ('user', 'background')", name="ck_ai_admission_source"),
)
Index(
    "idx_ai_admissions_budget",
    ai_admissions.c.budget_day,
    ai_admissions.c.tier,
    ai_admissions.c.trigger_source,
    ai_admissions.c.status,
)

notification_outbox = Table(
    "notification_outbox",
    metadata,
    Column("id", Text, primary_key=True),
    Column("dedup_key", Text, nullable=False, unique=True),
    Column("provider_uuid", Text, nullable=False, unique=True),
    Column("recipient", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("payload_json", Text, nullable=False),
    Column("status", Text, nullable=False, server_default="PENDING"),
    Column("attempt_count", Integer, nullable=False, server_default="0"),
    Column("available_at", DateTime, nullable=False),
    Column("lease_until", DateTime),
    Column("last_error", Text),
    Column("created_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
    Column("sent_at", DateTime),
)
Index(
    "idx_notification_outbox_ready",
    notification_outbox.c.status,
    notification_outbox.c.available_at,
)

asset_operations = Table(
    "asset_operations",
    metadata,
    Column("id", Text, primary_key=True),
    Column("idempotency_key", Text, nullable=False, unique=True),
    Column("asset_id", Text, nullable=False),
    Column("source_id", Text, nullable=False),
    Column("operation_type", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("from_path", Text, nullable=False),
    Column("to_path", Text, nullable=False),
    Column("staged_path", Text),
    Column("from_device_id", Text),
    Column("to_device_id", Text),
    Column("sha256", Text, nullable=False),
    Column("size_bytes", Integer, nullable=False),
    Column("undo_of", ForeignKey("asset_operations.id"), unique=True),
    Column("action_run_id", ForeignKey("automation_action_runs.id", ondelete="SET NULL")),
    Column("worker_id", Text),
    Column("lease_until", DateTime),
    Column("fence", Integer, nullable=False, server_default="0"),
    Column("error_message", Text),
    Column("created_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
)
Index("idx_asset_operations_status", asset_operations.c.status, asset_operations.c.updated_at)
Index("idx_asset_operations_asset", asset_operations.c.asset_id, asset_operations.c.created_at)

audit_events = Table(
    "audit_events",
    metadata,
    Column("id", Text, primary_key=True),
    Column("event_type", Text, nullable=False),
    Column("actor_type", Text, nullable=False),
    Column("actor_id", Text),
    Column("asset_id", Text),
    Column("rule_id", Text),
    Column("operation_id", Text),
    Column("detail_json", Text, nullable=False, server_default="{}"),
    Column("created_at", DateTime, nullable=False),
)
Index("idx_audit_events_created", audit_events.c.created_at, audit_events.c.id)
Index("idx_audit_events_asset", audit_events.c.asset_id, audit_events.c.created_at)
Index("idx_audit_events_rule", audit_events.c.rule_id, audit_events.c.created_at)

health_incidents = Table(
    "health_incidents",
    metadata,
    Column("id", Text, primary_key=True),
    Column("kind", Text, nullable=False),
    Column("scope_key", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("expected_device_id", Text),
    Column("details_json", Text, nullable=False, server_default="{}"),
    Column("opened_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
    Column("resolved_at", DateTime),
)
Index(
    "idx_health_incidents_active",
    health_incidents.c.kind,
    health_incidents.c.scope_key,
    unique=True,
    sqlite_where=text("resolved_at IS NULL"),
)

scheduler_state = Table(
    "scheduler_state",
    metadata,
    Column("key", Text, primary_key=True),
    Column("cursor", Text),
    Column("next_run_at", DateTime),
    Column("updated_at", DateTime, nullable=False),
)
