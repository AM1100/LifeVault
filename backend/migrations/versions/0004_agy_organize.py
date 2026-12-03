"""Add AGY organizer asset metadata, logs and durable job targets."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

ASSET_COLUMNS = (
    sa.Column("summary", sa.Text()),
    sa.Column("summary_source", sa.Text(), nullable=False, server_default="none"),
    sa.Column("organize_status", sa.Text(), nullable=False, server_default="unorganized"),
    sa.Column("suggested_folder", sa.Text()),
    sa.Column("suggested_tags_json", sa.Text(), nullable=False, server_default="[]"),
    sa.Column("suggested_summary", sa.Text()),
    sa.Column("organize_confidence", sa.Float()),
    sa.Column("organize_reason", sa.Text()),
    sa.Column("organize_error", sa.Text()),
    sa.Column("organized_at", sa.DateTime()),
)


def upgrade():
    for column in ASSET_COLUMNS:
        op.add_column("assets", column)
    op.add_column(
        "asset_tags", sa.Column("source", sa.Text(), nullable=False, server_default="manual")
    )
    op.create_table(
        "organize_logs",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "asset_id", sa.Text(), sa.ForeignKey("assets.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("from_path", sa.Text(), nullable=False),
        sa.Column("to_path", sa.Text(), nullable=False),
        sa.Column("operator", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Float()),
        sa.Column("reason", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index(
        "idx_organize_logs_asset_created", "organize_logs", ["asset_id", sa.text("created_at DESC")]
    )
    op.create_table(
        "organize_job_assets",
        sa.Column(
            "job_id",
            sa.Text(),
            sa.ForeignKey("index_jobs.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "asset_id", sa.Text(), sa.ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True
        ),
    )


def downgrade():
    op.drop_table("organize_job_assets")
    op.drop_index("idx_organize_logs_asset_created", table_name="organize_logs")
    op.drop_table("organize_logs")
    op.drop_column("asset_tags", "source")
    for column in reversed(ASSET_COLUMNS):
        op.drop_column("assets", column.name)
