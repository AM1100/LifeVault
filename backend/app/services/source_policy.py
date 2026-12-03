from pathlib import Path

from sqlalchemy import select, update

from app.core.errors import ApiError
from app.models.tables import data_sources
from app.repositories import sources as source_repository
from app.repositories.assets import remove_assets


def reconcile_policy(db, guard):
    with db.write() as conn:
        records = conn.execute(select(data_sources)).mappings().all()
        if any(guard.overlaps_writable_storage(Path(source["root_path"])) for source in records):
            raise ValueError("LifeVault's writable storage overlaps a registered source.")
        for source in records:
            try:
                guard.source(source["root_path"], registered=True)
            except ApiError as exc:
                if exc.status in {400, 403}:
                    conn.execute(
                        update(data_sources)
                        .where(
                            data_sources.c.id == source["id"],
                        )
                        .values(enabled=False)
                    )
                    source_repository.cancel_active(conn, source["id"])
            remove_assets(conn, source_repository.stale_paths(conn, source, guard))
