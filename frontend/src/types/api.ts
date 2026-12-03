export type AssetCategory = 'documents' | 'images' | 'notes' | 'code' | 'other'
export type IndexStatus = 'pending' | 'indexed' | 'failed'
export type ExtractionStatus = 'ok' | 'no_text_extracted' | 'unsupported' | 'failed'
export type JobStatus = 'pending' | 'scanning' | 'parsing' | 'paused' | 'completed' | 'failed' | 'cancelled'
export type JobType = 'scan' | 'dedup' | 'ocr' | 'embed_text' | 'embed_image' | 'reindex'
export type SourceStatus = 'healthy' | 'unmounted' | 'inaccessible' | 'permission_denied' | 'scanning' | 'error'
export type SearchMode = 'hybrid' | 'keyword' | 'semantic'
export type OcrStatus = 'none' | 'pending' | 'running' | 'completed' | 'failed' | 'cancelled'
export type ThemeMode = 'dark' | 'light'

export interface UserInfo {
  username: string
}

export interface AuthResponse {
  user: UserInfo
  csrf_token: string
}

export interface Tag {
  id: string
  name: string
  color: string
  asset_count?: number
  created_at?: string
}

export interface AssetSummary {
  id: string
  source_id: string
  filename: string
  relative_path: string
  directory: string
  extension: string
  mime_type: string
  category: AssetCategory
  size_bytes: number
  sha256: string
  modified_at: string
  index_status: IndexStatus
  extraction_status: ExtractionStatus
  has_thumbnail: boolean
  deletable?: boolean
  tags: Tag[]
}

export interface AssetDetail extends AssetSummary {
  error_message: string | null
  metadata: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface AssetContentResponse {
  content: string
  truncated: boolean
  page_count: number | null
  extraction_status: ExtractionStatus
}

export interface PaginatedResponse<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export interface DataSource {
  id: string
  name: string
  root_path: string
  enabled: boolean
  watch_enabled: boolean
  exclude_patterns: string[]
  asset_count: number
  status?: SourceStatus
  require_sentinel?: boolean
  last_error?: string | null
  last_scanned_at: string | null
  created_at: string
}

export interface StorageSourceStatus {
  source_id: string
  name: string
  root_path: string
  status: SourceStatus
  require_sentinel: boolean
  last_error: string | null
  asset_count: number
  last_scanned_at: string | null
  total_bytes: number | null
  used_bytes: number | null
  free_bytes: number | null
}

export interface DataSourceListResponse {
  items: DataSource[]
  allowed_roots: string[]
}

export interface IndexJob {
  id: string
  source_id: string
  source_name: string
  mode: 'incremental' | 'full'
  job_type?: JobType
  priority?: number
  status: JobStatus
  total_files: number
  processed_files: number
  succeeded_files: number
  failed_files: number
  error_message: string | null
  paused_at?: string | null
  started_at: string | null
  finished_at: string | null
  created_at: string
}

export interface SearchExplanation {
  match_type: 'hybrid' | 'keyword' | 'semantic'
  keyword_score: number
  semantic_score: number
  matched_fields: string[]
  matched_terms: string[]
}

export interface SearchHit {
  asset: AssetSummary
  score: number
  snippet: string
  matched_fields: string[]
  matched_page: number | null
  explanation?: SearchExplanation
}

export interface SearchResponse {
  query: string
  tokens: string[]
  mode?: SearchMode
  mode_used?: string
  fallback_used: boolean
  fallback_reason?: string | null
  took_ms: number
  total: number
  page: number
  page_size: number
  items: SearchHit[]
}

export interface DuplicateGroup {
  sha256: string
  size_bytes: number
  count: number
  reclaimable_bytes: number
  recommended_keep_id: string
  assets: AssetSummary[]
}

export interface DuplicatesResponse {
  total_groups: number
  total_duplicate_files: number
  reclaimable_bytes: number
  groups: DuplicateGroup[]
}

export interface BackupRecord {
  id: string
  filename: string
  size_bytes: number
  integrity_status: string
  trigger: 'manual' | 'scheduled'
  error_message: string | null
  created_at: string
}

export interface AiModelInfo {
  id: string
  name: string
  version: string
  model_type: 'text_embed' | 'ocr' | 'image_embed'
  local_path: string | null
  size_bytes: number
  status: 'not_downloaded' | 'downloading' | 'ready' | 'error'
  enabled: boolean
  loaded: boolean
  updated_at: string
}

export interface OcrOverviewResponse {
  engine: string
  available: boolean
  counts: Record<string, number>
  candidates: AssetSummary[]
}

export interface SearchHistoryItem {
  id: string
  query: string
  mode: string
  result_count: number
  created_at: string
}

export interface StatsResponse {
  total_assets: number
  indexed_assets: number
  failed_assets: number
  total_size_bytes: number
  active_jobs: number
  by_category: Record<AssetCategory, number>
  recent_added: AssetSummary[]
  recent_accessed: AssetSummary[]
  recent_jobs: IndexJob[]
}

export interface SettingsResponse {
  theme: ThemeMode
  default_view_mode: 'list' | 'grid'
  exclude_patterns_global: string[]
  allowed_roots: string[]
  max_file_size_mb: number
  index_max_workers: number
  upload_enabled?: boolean
  version: string
}

export interface UploadFileResult {
  filename: string
  relative_path: string
  size_bytes: number
}

export interface UploadResponse {
  source_id: string
  job_id: string
  uploaded: UploadFileResult[]
}

export interface HealthResponse {
  status: string
  version: string
  db: string
  fts5: boolean
}
