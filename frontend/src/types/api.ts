export type AssetCategory = 'documents' | 'images' | 'notes' | 'code' | 'other'
export type IndexStatus = 'pending' | 'indexed' | 'failed'
export type ExtractionStatus = 'ok' | 'no_text_extracted' | 'unsupported' | 'failed'
export type JobStatus = 'pending' | 'scanning' | 'parsing' | 'completed' | 'failed' | 'cancelled'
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
  last_scanned_at: string | null
  created_at: string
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
  status: JobStatus
  total_files: number
  processed_files: number
  succeeded_files: number
  failed_files: number
  error_message: string | null
  started_at: string | null
  finished_at: string | null
  created_at: string
}

export interface SearchHit {
  asset: AssetSummary
  score: number
  snippet: string
  matched_fields: string[]
  matched_page: number | null
}

export interface SearchResponse {
  query: string
  tokens: string[]
  fallback_used: boolean
  took_ms: number
  total: number
  page: number
  page_size: number
  items: SearchHit[]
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
