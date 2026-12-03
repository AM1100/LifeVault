from datetime import UTC, date, datetime, time
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)

from app.core.config import AGY_MODEL_PATTERN
from app.core.organize_paths import top_folder_names

Category = Literal["documents", "images", "notes", "code", "other"]
JobStatus = Literal["pending", "scanning", "parsing", "paused", "completed", "failed", "cancelled"]
JobType = Literal["scan", "dedup", "ocr", "embed_text", "embed_image", "reindex", "ai_organize"]
SourceStatus = Literal[
    "healthy", "unmounted", "inaccessible", "permission_denied", "scanning", "error"
]
JobMode = Literal["incremental", "full"]
SearchMode = Literal["hybrid", "keyword", "semantic"]
OrganizeStatus = Literal[
    "unorganized", "pending_review", "auto_organized", "manual_organized", "ignored", "failed"
]
ModelName = Annotated[str, StringConstraints(pattern=rf"^{AGY_MODEL_PATTERN}$")]
FolderNames = Annotated[
    list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]],
    Field(min_length=1, max_length=30),
    AfterValidator(top_folder_names),
]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Password = Annotated[str, StringConstraints(min_length=1, max_length=1024)]
Pattern = Annotated[str, StringConstraints(min_length=1, max_length=256)]
Identifier = Annotated[str, StringConstraints(min_length=1, max_length=64)]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
Patterns = Annotated[list[Pattern], Field(max_length=100)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Patch(Input):
    @field_validator("*", mode="before")
    @classmethod
    def reject_null(cls, value):
        if value is None:
            raise ValueError("Null values are unsupported")
        return value


class Login(Input):
    username: Name
    password: Password


class PasswordChange(Input):
    current_password: Password
    new_password: Annotated[str, StringConstraints(min_length=8, max_length=1024)]


class SourceCreate(Input):
    name: Name
    root_path: Annotated[str, StringConstraints(min_length=1, max_length=4096)]
    exclude_patterns: Patterns = Field(default_factory=list)
    watch_enabled: bool = False
    require_sentinel: bool = False


class SourcePatch(Patch):
    name: Name | None = None
    enabled: bool | None = None
    exclude_patterns: Patterns | None = None
    watch_enabled: bool | None = None
    require_sentinel: bool | None = None


class ScanRequest(Input):
    mode: JobMode = "incremental"
    job_type: JobType = "scan"


class TagCreate(Input):
    name: Name
    color: Color = "#5E6AD2"


class TagPatch(Patch):
    name: Name | None = None
    color: Color | None = None


class AssetTags(Input):
    tag_ids: list[Identifier] = Field(max_length=100)


class BatchDelete(Input):
    asset_ids: list[Identifier] = Field(min_length=1, max_length=500)


class BatchTags(Input):
    asset_ids: list[Identifier] = Field(min_length=1, max_length=500)
    tag_id: Identifier
    action: Literal["add", "remove"]


def validate_timezone(value):
    try:
        ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("Choose a valid IANA time zone.") from None
    return value


LocalTime = Annotated[str, StringConstraints(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]
LocalZone = Annotated[
    str, StringConstraints(min_length=1, max_length=80), AfterValidator(validate_timezone)
]


AIDataPolicy = Literal["deny", "metadata_only", "snippet", "explicit_once"]


class PreferencesPatch(Patch):
    notify_enabled: bool | None = None
    notify_quiet_start: LocalTime | None = None
    notify_quiet_end: LocalTime | None = None
    notify_quiet_allow_critical: bool | None = None
    notify_cooldown_minutes: Annotated[int, Field(ge=0, le=1440)] | None = None
    notify_timezone: LocalZone | None = None
    daily_brief_enabled: bool | None = None
    daily_brief_time: LocalTime | None = None
    disk_warn_free_pct: Annotated[int, Field(ge=1, le=99)] | None = None
    disk_crit_free_pct: Annotated[int, Field(ge=0, le=98)] | None = None
    disk_warn_free_gb: Annotated[int, Field(ge=0, le=100000)] | None = None
    disk_crit_free_gb: Annotated[int, Field(ge=0, le=100000)] | None = None
    audit_retention_days: Annotated[int, Field(ge=1, le=3650)] | None = None
    ai_daily_bg_l2_limit: Annotated[int, Field(ge=0, le=10000)] | None = None
    ai_daily_user_l2_limit: Annotated[int, Field(ge=0, le=10000)] | None = None
    ai_daily_l3_limit: Annotated[int, Field(ge=0, le=1000)] | None = None
    ai_l2_timeout_s: Annotated[int, Field(ge=1, le=120)] | None = None
    ai_l3_timeout_s: Annotated[int, Field(ge=1, le=180)] | None = None
    ai_circuit_failures: Annotated[int, Field(ge=1, le=50)] | None = None
    ai_circuit_cooldown_s: Annotated[int, Field(ge=1, le=86400)] | None = None
    ai_data_policy: AIDataPolicy | None = None
    inbox_max_file_mb: Annotated[int, Field(ge=1, le=4096)] | None = None
    theme: Literal["dark", "light"] | None = None
    default_view_mode: Literal["list", "grid"] | None = None
    exclude_patterns_global: Patterns | None = None
    search_history_enabled: bool | None = None
    ai_organize_enabled: bool | None = None
    ai_auto_archive_enabled: bool | None = None
    ai_confidence_threshold: Annotated[float, Field(ge=0, le=1)] | None = None
    ai_allow_new_subfolders: bool | None = None
    ai_max_folder_depth: Annotated[int, Field(ge=1, le=3)] | None = None
    managed_top_folders: FolderNames | None = None
    agy_model: ModelName | None = None
    agy_l2_model: ModelName | None = None
    agy_l3_model: ModelName | None = None


def parse_date(value: str, end: bool) -> datetime:
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        parsed_datetime = datetime.fromisoformat(value)
        if parsed_datetime.tzinfo is not None:
            parsed_datetime = parsed_datetime.astimezone(UTC).replace(tzinfo=None)
        return parsed_datetime
    return datetime.combine(parsed, time.max if end else time.min)
