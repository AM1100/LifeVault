from collections import defaultdict

from fastapi import APIRouter, Request
from sqlalchemy import func, select

from app.api.v1.dependencies import runtime
from app.models.tables import assets, data_sources

router = APIRouter(prefix="/folders", tags=["folders"])


def tree_node(path, name):
    return {"path": path, "name": name, "count": 0, "children": {}}


def finalize(node):
    children = node["children"]
    node["children"] = [
        finalize(item)
        for item in sorted(children.values(), key=lambda item: item["name"].casefold())
    ]
    return node


@router.get("/tree")
def tree(request: Request):
    state = runtime(request)
    with state.db.read() as conn:
        sources = conn.execute(
            select(data_sources.c.id, data_sources.c.name, data_sources.c.root_path)
            .where(data_sources.c.enabled.is_(True))
            .order_by(data_sources.c.name, data_sources.c.id)
        ).all()
        counts = defaultdict(list)
        for source_id, path, amount in conn.execute(
            select(assets.c.source_id, assets.c.directory, func.count()).group_by(
                assets.c.source_id,
                assets.c.directory,
            ),
        ):
            counts[source_id].append((path, amount))
    result = []
    for source_id, name, root_path in sources:
        root = tree_node("", name)
        for directory, amount in counts[source_id]:
            node = root
            node["count"] += amount
            path = []
            for component in filter(None, directory.split("/")):
                path.append(component)
                node = node["children"].setdefault(component, tree_node("/".join(path), component))
                node["count"] += amount
        result.append(
            {
                **finalize(root),
                "source_id": source_id,
                "source_name": name,
                "root_path": root_path,
                "managed": state.guard.upload_root is not None
                and root_path == str(state.guard.upload_root),
            }
        )
    return {"items": result}
