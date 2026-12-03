import json

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.core.config import (
    DEFAULT_AGY_ALLOWED_MODELS,
    DEFAULT_AGY_L2_MODEL,
    DEFAULT_AGY_L3_MODEL,
    Config,
)
from app.core.errors import ApiError
from app.database.engine import utcnow
from app.models.tables import settings

FEISHU_DEFAULTS = {
    "feishu_enabled_override": None,
    "auto_archive_reply": True,
    "save_text_as_note": False,
    "max_return_file_mb": 20,
}

DEFAULTS = {
    **FEISHU_DEFAULTS,
    "theme": "dark",
    "default_view_mode": "list",
    "exclude_patterns_global": [],
    "search_history_enabled": True,
    "ai_organize_enabled": True,
    "ai_auto_archive_enabled": True,
    "ai_confidence_threshold": 0.80,
    "ai_allow_new_subfolders": True,
    "ai_max_folder_depth": 2,
    "managed_top_folders": ["Documents", "Study", "Code", "Notes", "Photos", "Archive"],
    "ai_daily_bg_l2_limit": 50,
    "ai_daily_user_l2_limit": 100,
    "ai_daily_l3_limit": 10,
    "ai_l2_timeout_s": 60,
    "ai_l3_timeout_s": 120,
    "ai_circuit_failures": 3,
    "ai_circuit_cooldown_s": 300,
    "ai_data_policy": "snippet",
    "inbox_max_file_mb": 50,
    "notify_enabled": True,
    "notify_quiet_start": "23:00",
    "notify_quiet_end": "08:00",
    "notify_quiet_allow_critical": True,
    "notify_cooldown_minutes": 60,
    "notify_timezone": "Asia/Singapore",
    "daily_brief_enabled": True,
    "daily_brief_time": "20:30",
    "disk_warn_free_pct": 20,
    "disk_warn_free_gb": 10,
    "disk_crit_free_pct": 10,
    "disk_crit_free_gb": 5,
    "audit_retention_days": 180,
    "agy_model": DEFAULT_AGY_L2_MODEL,
    "agy_l2_model": DEFAULT_AGY_L2_MODEL,
    "agy_l3_model": DEFAULT_AGY_L3_MODEL,
}


def default_model_allowed(model):
    return isinstance(model, str) and model in DEFAULT_AGY_ALLOWED_MODELS


def preferences(conn, config: Config | None = None) -> dict:
    stored = {
        key: json.loads(value)
        for key, value in conn.execute(select(settings.c.key, settings.c.value_json))
        if key in DEFAULTS
    }
    values = {**DEFAULTS, **stored}
    # Preserve explicitly saved pre-tier choices if the deployment still allows them.
    legacy = stored.get("agy_model")
    l2_override = stored.get("agy_l2_model", legacy)
    l3_override = stored.get("agy_l3_model")
    if config is None:
        allowed = default_model_allowed
        l2_default, l3_default = DEFAULT_AGY_L2_MODEL, DEFAULT_AGY_L3_MODEL
    else:
        allowed = config.agy_model_allowed
        l2_default, l3_default = config.agy_l2_model, config.agy_l3_model
    l2 = l2_override if allowed(l2_override) else l2_default
    l3 = l3_override if allowed(l3_override) else l3_default
    return {**values, "agy_model": l2, "agy_l2_model": l2, "agy_l3_model": l3}


def validated_agy_settings(values: dict, config: Config) -> dict:
    keys = ("agy_model", "agy_l2_model", "agy_l3_model")
    invalid = [key for key in keys if key in values and not config.agy_model_allowed(values[key])]
    if invalid:
        raise ApiError(
            422,
            "AGY_MODEL_NOT_ALLOWED",
            "The selected AGY model is not allowed.",
            {"fields": invalid},
        )
    if (
        "agy_model" in values
        and "agy_l2_model" in values
        and values["agy_model"] != values["agy_l2_model"]
    ):
        raise ApiError(422, "AGY_MODEL_CONFLICT", "agy_model and agy_l2_model must agree.")
    if "agy_l2_model" in values or "agy_model" in values:
        l2 = values.get("agy_l2_model", values.get("agy_model"))
        return {**values, "agy_model": l2, "agy_l2_model": l2}
    return values


def save(conn, updates: dict) -> None:
    for key, value in updates.items():
        values = {"value_json": json.dumps(value, ensure_ascii=False), "updated_at": utcnow()}
        conn.execute(
            sqlite_insert(settings)
            .values(key=key, **values)
            .on_conflict_do_update(index_elements=["key"], set_=values),
        )
