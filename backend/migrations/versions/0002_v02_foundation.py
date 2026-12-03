"""Add the v0.2 foundation without rewriting existing tables."""

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

ADDITIONS = {
    "data_sources": [
        sa.Column("status", sa.Text(), nullable=False, server_default="healthy"),
        sa.Column("require_sentinel", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text()),
    ],
    "asset_contents": [
        sa.Column("text_source", sa.Text(), nullable=False, server_default="native"),
        sa.Column("ocr_status", sa.Text(), nullable=False, server_default="none"),
        sa.Column("ocr_error", sa.Text()),
        sa.Column("ocr_updated_at", sa.DateTime()),
    ],
    "index_jobs": [
        sa.Column("job_type", sa.Text(), nullable=False, server_default="scan"),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("paused_at", sa.DateTime()),
    ],
}


def upgrade():
    for table, columns in ADDITIONS.items():
        for column in columns:
            op.add_column(table, column)

    catalog = op.create_table(
        "ai_models",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("version", sa.Text(), nullable=False),
        sa.Column("model_type", sa.Text(), nullable=False),
        sa.Column("local_path", sa.Text()),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.Text(), nullable=False, server_default="not_downloaded"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("loaded", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    now = datetime.now(UTC).replace(tzinfo=None)
    op.bulk_insert(
        catalog,
        [
            {
                "id": identifier,
                "name": name,
                "version": version,
                "model_type": kind,
                "updated_at": now,
            }
            for identifier, name, version, kind in (
                ("bge-small-zh-v1.5", "BGE Small Chinese", "1.5", "text_embed"),
                ("rapidocr-ppocrv4", "RapidOCR PP-OCRv4", "4", "ocr"),
                ("mobileclip-s0", "MobileCLIP S0", "S0", "image_embed"),
            )
        ],
    )
    op.create_table(
        "asset_chunks",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "asset_id", sa.Text(), sa.ForeignKey("assets.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer()),
        sa.Column("text_content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "asset_embeddings",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "asset_id", sa.Text(), sa.ForeignKey("assets.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("chunk_id", sa.Text(), sa.ForeignKey("asset_chunks.id", ondelete="CASCADE")),
        sa.Column("model_id", sa.Text(), sa.ForeignKey("ai_models.id"), nullable=False),
        sa.Column("modality", sa.Text(), nullable=False),
        sa.Column("dim", sa.Integer(), nullable=False),
        sa.Column("vector_blob", sa.LargeBinary(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "search_history",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("result_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "backup_records",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("filename", sa.Text(), nullable=False, unique=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("integrity_status", sa.Text(), nullable=False),
        sa.Column("trigger", sa.Text(), nullable=False),
        sa.Column("error_message", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade():
    for table in (
        "backup_records",
        "search_history",
        "asset_embeddings",
        "asset_chunks",
        "ai_models",
    ):
        op.drop_table(table)
    for table, columns in ADDITIONS.items():
        for column in reversed(columns):
            op.drop_column(table, column.name)
