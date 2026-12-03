import json

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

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
    "agy_model": "gemini-4-hydrogen-medium",
}


def preferences(conn) -> dict:
    return {
        **DEFAULTS,
        **{
            key: json.loads(value)
            for key, value in conn.execute(select(settings.c.key, settings.c.value_json))
            if key in DEFAULTS
        },
    }


def save(conn, updates: dict) -> None:
    for key, value in updates.items():
        values = {"value_json": json.dumps(value, ensure_ascii=False), "updated_at": utcnow()}
        conn.execute(
            sqlite_insert(settings)
            .values(key=key, **values)
            .on_conflict_do_update(index_elements=["key"], set_=values),
        )
