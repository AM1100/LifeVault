"""Record AGY reasoning tiers, models, latency and usage."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "agy_call_logs",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("task_type", sa.Text(), nullable=False),
        sa.Column("tier", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer()),
        sa.Column("output_tokens", sa.Integer()),
        sa.Column("thinking_tokens", sa.Integer()),
        sa.Column("total_tokens", sa.Integer()),
        sa.Column("error_message", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("tier IN ('L2', 'L3')", name="ck_agy_tier"),
        sa.CheckConstraint("status IN ('success', 'failed')", name="ck_agy_status"),
    )
    op.create_index("idx_agy_call_logs_created_at", "agy_call_logs", ["created_at"])


def downgrade():
    op.drop_table("agy_call_logs")
