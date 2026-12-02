import json

from fastapi import APIRouter, Request
from sqlalchemy import delete, insert, update
from sqlalchemy.exc import IntegrityError

from app.api.v1.dependencies import runtime
from app.core.errors import ApiError
from app.database.engine import new_id, utcnow
from app.models.tables import data_sources
from app.repositories import jobs, sources
from app.repositories.assets import clear_source_search_index, remove_assets
from app.schemas.input import ScanRequest, SourceCreate, SourcePatch
from app.schemas.output import DataSource, IndexJob, SourceCheck, SourceList

router = APIRouter(prefix="/sources", tags=["sources"])


@router.get("", response_model=SourceList)
def list_sources(request: Request):
    state = runtime(request)
    with state.db.read() as conn:
        return {
            "items": sources.listing(conn),
            "allowed_roots": list(map(str, state.guard.allowed_roots)),
        }


@router.post("", status_code=201, response_model=DataSource)
def create_source(body: SourceCreate, request: Request):
    state = runtime(request)
    root = state.guard.source(body.root_path)
    now = utcnow()
    source_id = new_id()
    try:
        with state.db.write() as conn:
            conn.execute(
                insert(data_sources).values(
                    id=source_id,
                    name=body.name,
                    root_path=str(root),
                    watch_enabled=body.watch_enabled,
                    exclude_patterns_json=json.dumps(body.exclude_patterns),
                    created_at=now,
                    updated_at=now,
                )
            )
            result = sources.payload(sources.row(conn, source_id), 0)
    except IntegrityError as exc:
        raise ApiError(409, "SOURCE_EXISTS", "This root is already registered.") from exc
    state.watch.notify()
    return result


@router.get("/{source_id}", response_model=DataSource)
def get_source(source_id: str, request: Request):
    with runtime(request).db.read() as conn:
        return sources.payload(sources.row(conn, source_id), sources.count(conn, source_id))


@router.patch("/{source_id}", response_model=DataSource)
def update_source(source_id: str, body: SourcePatch, request: Request):
    state = runtime(request)
    values = body.model_dump(exclude_unset=True)
    with state.db.write() as conn:
        original = sources.row(conn, source_id)
        if values.get("enabled") is True:
            state.guard.source(original["root_path"], registered=True)
        changed_patterns = "exclude_patterns" in values
        if changed_patterns:
            values["exclude_patterns_json"] = json.dumps(values.pop("exclude_patterns"))
        if values:
            conn.execute(
                update(data_sources)
                .where(data_sources.c.id == source_id)
                .values(
                    **values,
                    updated_at=utcnow(),
                )
            )
        current = sources.row(conn, source_id)
        if not current["enabled"] or changed_patterns:
            sources.cancel_active(conn, source_id)
        if changed_patterns:
            remove_assets(conn, sources.stale_paths(conn, current, state.guard))
        result = sources.payload(current, sources.count(conn, source_id))
    state.watch.notify()
    return result


@router.delete("/{source_id}", status_code=204)
def delete_source(source_id: str, request: Request):
    state = runtime(request)
    with state.db.write() as conn:
        sources.row(conn, source_id)
        clear_source_search_index(conn, source_id)
        conn.execute(delete(data_sources).where(data_sources.c.id == source_id))
    state.watch.notify()


@router.post("/{source_id}/scan", status_code=202, response_model=IndexJob)
def scan(source_id: str, body: ScanRequest, request: Request):
    state = runtime(request)
    with state.db.write() as conn:
        sources.policy(conn, state.guard, sources.row(conn, source_id))
        job = jobs.queue(conn, source_id, body.mode)
    state.runner.notify()
    return job


@router.post("/{source_id}/check", response_model=SourceCheck)
def check(source_id: str, request: Request):
    return runtime(request).runner.scanner.check(source_id)
