"""Store OCR job targets and seed the built-in text model."""

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


INDEXES = (
    ("idx_asset_chunks_asset_order", "asset_chunks", ["asset_id", "chunk_index"]),
    ("idx_asset_embeddings_asset_model", "asset_embeddings", ["asset_id", "model_id"]),
    ("idx_asset_embeddings_chunk_id", "asset_embeddings", ["chunk_id"]),
    ("idx_asset_embeddings_model_dim", "asset_embeddings", ["model_id", "dim"]),
    ("idx_ocr_job_assets_asset_id", "ocr_job_assets", ["asset_id"]),
)


def upgrade():
    op.create_table(
        "ocr_job_assets",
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
    for name, table, columns in INDEXES:
        op.create_index(name, table, columns)
    catalog = sa.table(
        "ai_models",
        sa.column("id", sa.Text()),
        sa.column("name", sa.Text()),
        sa.column("version", sa.Text()),
        sa.column("model_type", sa.Text()),
        sa.column("status", sa.Text()),
        sa.column("enabled", sa.Boolean()),
        sa.column("updated_at", sa.DateTime()),
    )
    op.bulk_insert(
        catalog,
        [
            {
                "id": "local-zh-en-ngram-384",
                "name": "Local Chinese/English n-gram (384)",
                "version": "1",
                "model_type": "text_embed",
                "status": "ready",
                "enabled": True,
                "updated_at": datetime.now(UTC).replace(tzinfo=None),
            }
        ],
    )


def downgrade():
    for name, table, _ in reversed(INDEXES):
        op.drop_index(name, table_name=table)
    op.drop_table("ocr_job_assets")
    op.execute("DELETE FROM asset_embeddings WHERE model_id = 'local-zh-en-ngram-384'")
    op.execute("DELETE FROM ai_models WHERE id = 'local-zh-en-ngram-384'")
