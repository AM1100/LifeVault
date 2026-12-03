"""Inbox receipt transitions shared by indexing and organization."""

from sqlalchemy import select, update

from app.database.engine import utcnow
from app.inbox.ingest import receipt_audit
from app.models.tables import inbox_items


def transition(conn, asset_id, status, *, error=None, relative=None, filename=None):
    changes = {"status": status, "error_message": error, "updated_at": utcnow()}
    if relative is not None:
        changes["relative_path"] = relative
    if filename is not None:
        changes["filename"] = filename
    rows = (
        conn.execute(
            select(inbox_items).where(
                inbox_items.c.asset_id == asset_id,
                inbox_items.c.status != status,
                inbox_items.c.status != "CANCELLED",
            )
        )
        .mappings()
        .all()
    )
    for row in rows:
        conn.execute(update(inbox_items).where(inbox_items.c.id == row["id"]).values(**changes))
        receipt_audit(conn, row, status, error=error)
