from typing import Literal

from pydantic import BaseModel, JsonValue

from app.schemas.input import Category, JobMode, JobStatus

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
    asset_count: int
    last_scanned_at: str | None
    created_at: str


class SourceList(BaseModel):
    items: list[DataSource]
    allowed_roots: list[str]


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


class Tag(TagSummary):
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


class SearchHit(BaseModel):
    asset: AssetSummary
    score: float
    snippet: str
    matched_fields: list[Literal["filename", "path", "content"]]
    matched_page: int | None


class SearchResponse(PageResponse[SearchHit]):
    query: str
    tokens: list[str]
    fallback_used: bool
    took_ms: float


class IndexJob(BaseModel):
    id: str
    source_id: str
    source_name: str
    mode: JobMode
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
    theme: Literal["dark", "light"]
    default_view_mode: Literal["list", "grid"]
    exclude_patterns_global: list[str]
    allowed_roots: list[str]
    max_file_size_mb: int
    index_max_workers: int
    upload_enabled: bool
    version: str
