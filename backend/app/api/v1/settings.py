from fastapi import APIRouter, Request
from sqlalchemy import select

from app.api.v1.dependencies import runtime
from app.core.config import VERSION
from app.core.errors import ApiError
from app.models.tables import data_sources
from app.repositories import settings, sources
from app.repositories.assets import remove_assets
from app.schemas.input import PreferencesPatch
from app.schemas.output import Settings

router = APIRouter(prefix="/settings", tags=["settings"])


def payload(conn, state):
    return {
        **settings.preferences(conn, state.config),
        "allowed_roots": list(map(str, state.guard.allowed_roots)),
        "max_file_size_mb": state.config.max_file_size_mb,
        "index_max_workers": 1,
        "upload_enabled": state.config.upload_dir is not None,
        "version": VERSION,
    }


@router.get("", response_model=Settings)
def get_settings(request: Request):
    state = runtime(request)
    with state.db.read() as conn:
        return payload(conn, state)


@router.patch("", response_model=Settings)
def update_settings(body: PreferencesPatch, request: Request):
    state = runtime(request)
    values = settings.validated_agy_settings(body.model_dump(exclude_unset=True), state.config)
    changed_patterns = "exclude_patterns_global" in values
    with state.db.write() as conn:
        if any(key.startswith("disk_") for key in values):
            merged = {**settings.preferences(conn, state.config), **values}
            if any(
                merged[f"disk_crit_free_{unit}"] > merged[f"disk_warn_free_{unit}"]
                for unit in ("pct", "gb")
            ):
                raise ApiError(
                    422,
                    "DISK_THRESHOLDS_INVALID",
                    "Critical thresholds cannot exceed warning thresholds.",
                )
        settings.save(conn, values)
        if changed_patterns:
            sources.cancel_active(conn)
            for source in conn.execute(select(data_sources)).mappings().all():
                remove_assets(conn, sources.stale_paths(conn, source, state.guard))
        result = payload(conn, state)
    if changed_patterns:
        state.watch.notify()
    return result
