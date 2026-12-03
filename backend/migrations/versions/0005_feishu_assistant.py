"""Add the Feishu event inbox, chat state and audit ledger."""

from alembic import op
from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
)

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

metadata = MetaData()
# Declare FK targets for DDL compilation. These tables are already present at 0004.
Table("assets", metadata, Column("id", Text, primary_key=True))
Table("organize_logs", metadata, Column("id", Text, primary_key=True))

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


def upgrade():
    conn = op.get_bind()
    for table in (feishu_events, feishu_sessions, feishu_audit_logs):
        table.create(conn)


def downgrade():
    for name in ("feishu_audit_logs", "feishu_sessions", "feishu_events"):
        op.drop_table(name)
