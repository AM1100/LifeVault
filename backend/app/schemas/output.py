from typing import Literal

from pydantic import BaseModel, Field, JsonValue

from app.schemas.input import (
    Category,
    JobMode,
    JobStatus,
    JobType,
    OrganizeStatus,
    SearchMode,
    SourceStatus,
)

ExtractionStatus = Literal["ok", "no_text_extracted", "failed"]


class Health(BaseModel):
    status: Literal["ok"]
    version: str
    db: Literal["ok"]
    fts5: bool


class User(BaseModel):
    username: str


class AuthResponse(BaseModel):
    user: User
    csrf_token: str


class DataSource(BaseModel):
    id: str
    name: str
    root_path: str
    enabled: bool
    watch_enabled: bool
    exclude_patterns: list[str]
    status: SourceStatus
    require_sentinel: bool
    last_error: str | None
    asset_count: int
    last_scanned_at: str | None
    created_at: str


class SourceList(BaseModel):
    items: list[DataSource]
    allowed_roots: list[str]


class StorageSourceStatus(BaseModel):
    source_id: str
    name: str
    root_path: str
    status: SourceStatus
    require_sentinel: bool
    last_error: str | None
    asset_count: int
    last_scanned_at: str | None
    total_bytes: int | None
    used_bytes: int | None
    free_bytes: int | None


class SourceCheck(BaseModel):
    source_id: str
    total_files: int
    missing: list[str]
    added: list[str]
    modified: list[str]


class TagSummary(BaseModel):
    id: str
    name: str
    color: str
    source: Literal["manual", "ai"] = "manual"


class Tag(BaseModel):
    id: str
    name: str
    color: str
    asset_count: int
    created_at: str


class TagList(BaseModel):
    items: list[Tag]


class AssetSummary(BaseModel):
    id: str
    source_id: str
    filename: str
    relative_path: str
    directory: str
    extension: str
    mime_type: str
    category: Category
    size_bytes: int
    sha256: str
    modified_at: str
    index_status: Literal["pending", "indexed", "failed"]
    extraction_status: ExtractionStatus | Literal["unsupported"]
    has_thumbnail: bool
    tags: list[TagSummary]
    deletable: bool = False
    summary: str | None = None
    summary_source: Literal["none", "ai", "manual"] = "none"
    organize_status: OrganizeStatus = "unorganized"
    suggested_folder: str | None = None
    suggested_tags: list[str] = Field(default_factory=list)
    suggested_summary: str | None = None
    organize_confidence: float | None = None
    organize_reason: str | None = None
    organize_error: str | None = None
    organized_at: str | None = None


class UploadedFile(BaseModel):
    filename: str
    relative_path: str
    size_bytes: int


class UploadResponse(BaseModel):
    source_id: str
    job_id: str
    uploaded: list[UploadedFile]


class AssetDetail(AssetSummary):
    metadata: dict[str, JsonValue]
    page_count: int | None
    exif: dict[str, str] | None
    error_message: str | None
    content_summary: str
    text_source: str = "native"
    ocr_status: str = "none"
    ocr_error: str | None = None
    created_at: str
    updated_at: str


class AssetContent(BaseModel):
    content: str
    truncated: bool
    page_count: int
    extraction_status: ExtractionStatus


class BatchUpdate(BaseModel):
    updated: int


class BatchDeleteResult(BaseModel):
    deleted: int


class PageResponse[T](BaseModel):
    items: list[T]
    total: int
    page: int
    page_size: int


class SearchExplanation(BaseModel):
    match_type: SearchMode
    keyword_score: float
    semantic_score: float
    matched_fields: list[str]
    matched_terms: list[str]


class SearchHit(BaseModel):
    asset: AssetSummary
    score: float
    snippet: str
    matched_fields: list[Literal["filename", "path", "content", "summary", "tags"]]
    matched_page: int | None
    explanation: SearchExplanation


class SearchResponse(PageResponse[SearchHit]):
    query: str
    tokens: list[str]
    mode: SearchMode
    mode_used: str
    fallback_used: bool
    fallback_reason: str | None
    took_ms: float


class IndexJob(BaseModel):
    id: str
    source_id: str
    source_name: str
    mode: JobMode
    job_type: JobType
    priority: int
    paused_at: str | None
    status: JobStatus
    total_files: int
    processed_files: int
    succeeded_files: int
    failed_files: int
    error_message: str | None
    started_at: str | None
    finished_at: str | None
    created_at: str


class Stats(BaseModel):
    total_assets: int
    indexed_assets: int
    failed_assets: int
    total_size_bytes: int
    active_jobs: int
    by_category: dict[Category, int]
    recent_added: list[AssetSummary]
    recent_accessed: list[AssetSummary]
    recent_jobs: list[IndexJob]


class Settings(BaseModel):
    notify_enabled: bool
    notify_quiet_start: str
    notify_quiet_end: str
    notify_quiet_allow_critical: bool
    notify_cooldown_minutes: int
    notify_timezone: str
    daily_brief_enabled: bool
    daily_brief_time: str
    disk_warn_free_pct: int
    disk_crit_free_pct: int
    disk_warn_free_gb: int
    disk_crit_free_gb: int
    audit_retention_days: int
    ai_daily_bg_l2_limit: int
    ai_daily_user_l2_limit: int
    ai_daily_l3_limit: int
    ai_l2_timeout_s: int
    ai_l3_timeout_s: int
    ai_circuit_failures: int
    ai_circuit_cooldown_s: int
    ai_data_policy: Literal["deny", "metadata_only", "snippet", "explicit_once"]
    inbox_max_file_mb: int
    theme: Literal["dark", "light"]
    default_view_mode: Literal["list", "grid"]
    exclude_patterns_global: list[str]
    search_history_enabled: bool
    ai_organize_enabled: bool
    ai_auto_archive_enabled: bool
    ai_confidence_threshold: float
    ai_allow_new_subfolders: bool
    ai_max_folder_depth: int
    managed_top_folders: list[str]
    agy_model: str
    agy_l2_model: str
    agy_l3_model: str
    allowed_roots: list[str]
    max_file_size_mb: int
    index_max_workers: int
    upload_enabled: bool
    version: str


class AgyCallSummary(BaseModel):
    calls: int
    failed: int
    avg_duration_ms: float
    total_tokens: int


class AgyCallLog(BaseModel):
    id: str
    request_id: str | None
    trigger_source: Literal["user", "background"] | None
    retry_count: int
    fallback_reason: str | None
    tokens_estimated: bool
    task_type: Literal["organize", "feishu_intent", "feishu_qa"]
    tier: Literal["L2", "L3"]
    model: str
    status: Literal["success", "failed"]
    duration_ms: int
    input_tokens: int | None
    output_tokens: int | None
    thinking_tokens: int | None
    total_tokens: int | None
    error_message: str | None
    created_at: str


class AgyMetrics(BaseModel):
    total_calls: int
    by_tier: dict[Literal["L2", "L3"], AgyCallSummary]
    by_model: dict[str, AgyCallSummary]
    recent: list[AgyCallLog]


class DuplicateGroup(BaseModel):
    sha256: str
    size_bytes: int
    count: int
    reclaimable_bytes: int
    recommended_keep_id: str
    assets: list[AssetSummary]


class DuplicatesResponse(BaseModel):
    total_groups: int
    total_duplicate_files: int
    reclaimable_bytes: int
    groups: list[DuplicateGroup]


class BackupRecord(BaseModel):
    id: str
    filename: str
    size_bytes: int
    integrity_status: Literal["ok", "failed"]
    trigger: Literal["manual", "scheduled"]
    error_message: str | None
    created_at: str


class RestoreResult(BaseModel):
    restored: bool
    pre_restore_backup: BackupRecord
    safety_backup_id: str


class AiModelInfo(BaseModel):
    id: str
    name: str
    version: str
    model_type: Literal["text_embed", "ocr", "image_embed"]
    local_path: str | None
    size_bytes: int
    status: Literal["not_downloaded", "downloading", "ready", "error"]
    enabled: bool
    loaded: bool
    updated_at: str
