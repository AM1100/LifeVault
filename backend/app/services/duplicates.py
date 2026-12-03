from collections import defaultdict

from sqlalchemy import func

from app.models.tables import assets
from app.repositories.assets import asset_query, summaries


def eligible_assets(source_id: str | None = None):
    query = asset_query().where(assets.c.index_status == "indexed", assets.c.sha256 != "")
    if source_id is not None:
        query = query.where(assets.c.source_id == source_id)
    return query


def duplicate_hashes(query):
    return (
        query.with_only_columns(assets.c.sha256).group_by(assets.c.sha256).having(func.count() >= 2)
    )


def report(conn, upload_root) -> dict:
    eligible = eligible_assets()
    hashes = duplicate_hashes(eligible)
    rows = conn.execute(eligible.where(assets.c.sha256.in_(hashes))).mappings().all()
    grouped = defaultdict(list)
    for item in summaries(conn, rows, upload_root):
        grouped[item["sha256"]].append(item)

    groups = []
    for sha256, items in grouped.items():
        items.sort(
            key=lambda asset: (
                asset["modified_at"],
                len(asset["relative_path"]),
                asset["relative_path"],
                asset["id"],
            )
        )
        keep = items[0]
        groups.append(
            {
                "sha256": sha256,
                "size_bytes": keep["size_bytes"],
                "count": len(items),
                "reclaimable_bytes": sum(asset["size_bytes"] for asset in items[1:]),
                "recommended_keep_id": keep["id"],
                "assets": items,
            }
        )
    groups.sort(key=lambda group: (-group["reclaimable_bytes"], group["sha256"]))
    return {
        "total_groups": len(groups),
        "total_duplicate_files": sum(group["count"] for group in groups),
        "reclaimable_bytes": sum(group["reclaimable_bytes"] for group in groups),
        "groups": groups,
    }
