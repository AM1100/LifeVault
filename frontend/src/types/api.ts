export type AssetCategory = 'documents' | 'images' | 'notes' | 'code' | 'other'
export type IndexStatus = 'pending' | 'indexed' | 'failed'
export type ExtractionStatus = 'ok' | 'no_text_extracted' | 'unsupported' | 'failed'
export type JobStatus = 'pending' | 'scanning' | 'parsing' | 'paused' | 'completed' | 'failed' | 'cancelled'
export type JobType = 'scan' | 'dedup' | 'ocr' | 'embed_text' | 'embed_image' | 'reindex' | 'ai_organize'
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

export interface TagItem extends Tag {
  source: 'ai' | 'manual'
}

export type OrganizeStatus = 'unorganized' | 'pending_review' | 'auto_organized' | 'manual_organized' | 'ignored' | 'failed'

export interface FolderTreeNode {
  path: string
  name: string
  count: number
  children: FolderTreeNode[]
}

export interface FolderTreeSource extends FolderTreeNode {
  source_id: string
  source_name: string
  root_path: string
  managed: boolean
}

export interface FolderTreeResponse {
  items: FolderTreeSource[]
}

export interface OrganizeLog {
  id: string
  asset_id: string
  action: 'auto_move' | 'manual_move' | 'accept_review' | 'undo' | 'ignore'
  from_path: string
  to_path: string
  operator: string
  confidence: number | null
  reason: string | null
  created_at: string
}

export interface OrganizeHealth {
  configured: boolean
  reachable: boolean
  ok: boolean
  agy_version: string | null
  default_model: string | null
  error?: string
}

export interface OrganizeAccept {
  target_folder?: string
  tags?: string[]
  summary?: string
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
  tags: TagItem[]
  summary: string | null
  summary_source: 'none' | 'ai' | 'manual'
  organize_status: OrganizeStatus
  suggested_folder: string | null
  suggested_tags: string[]
  suggested_summary: string | null
  organize_confidence: number | null
  organize_reason: string | null
  organize_error: string | null
  organized_at: string | null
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

export interface OrganizeSettings {
  ai_organize_enabled: boolean
  ai_auto_archive_enabled: boolean
  ai_confidence_threshold: number
  ai_allow_new_subfolders: boolean
  ai_max_folder_depth: number
  managed_top_folders: string[]
  agy_model: string
  agy_l2_model?: string
  agy_l3_model?: string
}

export interface TierMetric {
  calls: number
  failed: number
  avg_duration_ms: number
  total_tokens: number
}

export interface OrganizeMetrics {
  total_calls: number
  by_tier: Record<string, TierMetric>
  by_model: Record<string, TierMetric>
}

export interface SettingsResponse extends OrganizeSettings, AutomationSettingsExtension {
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

export type FeishuConnectionState =
  | 'disabled'
  | 'misconfigured'
  | 'connecting'
  | 'connected'
  | 'reconnecting'
  | 'stopping'

export interface FeishuStatus {
  effective_enabled: boolean
  state: FeishuConnectionState
  deploy_enabled: boolean
  app_id_configured: boolean
  app_secret_configured: boolean
  allowed_chat_count: number
  allowed_open_id_count: number
  last_connected_at: string | null
  last_event_at: string | null
  last_error_code: string | null
  last_error_message: string | null
  queued_events: number
}

export interface FeishuSettings {
  feishu_enabled_override: boolean | null
  auto_archive_reply: boolean
  save_text_as_note: boolean
  max_return_file_mb: number
  effective_enabled: boolean
  deploy_enabled: boolean
}

export type FeishuSettingsPatch = Partial<
  Pick<
    FeishuSettings,
    'feishu_enabled_override' | 'auto_archive_reply' | 'save_text_as_note' | 'max_return_file_mb'
  >
>

export interface FeishuAuditLog {
  id: string
  direction: 'inbound' | 'outbound'
  chat_id_masked: string
  open_id_masked: string
  message_type: string
  intent: string | null
  asset_id: string | null
  filename: string | null
  status: string
  error_message: string | null
  created_at: string
}

export interface HealthResponse {
  status: string
  version: string
  db: string
  fts5: boolean
}

// ---------- v0.4 Automation, Unified Inbox, Activity, Health & Notifications ----------

export type AutomationTrigger =
  | 'asset.received'
  | 'asset.indexed'
  | 'asset.ocr_completed'
  | 'asset.duplicate_detected'
  | 'asset.pending_review'
  | 'storage.low_space'
  | 'storage.unavailable'
  | 'storage.recovered'
  | 'task.failed'
  | 'task.stalled'
  | 'backup.failed'
  | 'schedule.daily'
  | 'manual.trigger'

export interface AutomationRule {
  rule_id: string
  name: string
  description: string
  enabled: boolean
  dry_run: boolean
  priority: number
  trigger: AutomationTrigger | string
  conditions: Record<string, unknown>
  actions: Array<Record<string, unknown>>
  version: number
  cooldown_seconds: number
  max_executions: number | null
  execution_count: number
  last_executed_at: string | null
  last_error: string | null
  created_at: string
  updated_at: string
}

export interface AutomationRulePatch {
  enabled?: boolean
  dry_run?: boolean
  priority?: number
  cooldown_seconds?: number
  max_executions?: number | null
  conditions?: Record<string, unknown>
  actions?: Array<Record<string, unknown>>
}

export interface AutomationRun {
  run_id: string
  event_id: string
  rule_id: string
  rule_name?: string
  rule_version: number
  dry_run: boolean
  status: 'queued' | 'running' | 'completed' | 'failed' | 'skipped' | 'suppressed' | string
  matched: boolean
  actions_planned: number
  actions_succeeded: number
  actions_failed: number
  error_message: string | null
  started_at: string | null
  finished_at: string | null
  created_at: string
}

export interface AutomationDryRunResult {
  rule_id: string
  rule_version: number
  matched: boolean
  planned_actions: Array<{
    ordinal: number
    action_type: string
    params: Record<string, unknown>
    would_execute: boolean
    reason?: string | null
  }>
}

export type InboxItemStatus =
  | 'RECEIVING'
  | 'RECEIVED'
  | 'PROCESSING'
  | 'PENDING_REVIEW'
  | 'ARCHIVING'
  | 'ARCHIVED'
  | 'FAILED'
  | 'CANCELLED'
  | 'UNDONE'

export type InboxChannel =
  | 'feishu_file'
  | 'feishu_image'
  | 'feishu_note'
  | 'web_upload'
  | 'local_watch'

export interface UnifiedInboxItem {
  item_id: string
  channel: InboxChannel | string
  filename: string
  relative_path: string | null
  size_bytes: number
  sha256: string | null
  status: InboxItemStatus | string
  asset_id: string | null
  duplicate_of_asset_id: string | null
  ocr_status: string | null
  index_status: string | null
  suggested_folder: string | null
  suggested_tags: string[]
  suggested_summary: string | null
  confidence: number | null
  failure_reason: string | null
  created_at: string
  updated_at: string
}

export interface UnifiedInboxResponse {
  items: UnifiedInboxItem[]
  total: number
  counts: Record<string, number>
}

export interface InboxBatchPreviewItem {
  item_id: string
  filename: string
  source_path: string | null
  target_path: string | null
  conflict: string | null
  can_apply: boolean
}

export interface AuditEventItem {
  id: string
  event_type: string
  actor_type: 'user_web' | 'user_feishu' | 'automation_rule' | 'background_task' | 'system_recovery' | string
  actor_id: string | null
  asset_id: string | null
  operation_id: string | null
  rule_id: string | null
  rule_version: number | null
  summary: string
  details: Record<string, unknown>
  undo_supported: boolean
  undone: boolean
  created_at: string
}

export interface AssetOperationItem {
  operation_id: string
  asset_id: string | null
  operation_type: string
  source_path: string | null
  destination_path: string | null
  sha256_before: string | null
  sha256_after: string | null
  actor_type: string
  rule_id: string | null
  rule_version: number | null
  status:
    | 'PLANNED'
    | 'VALIDATED'
    | 'EXECUTING'
    | 'COMMITTED'
    | 'FAILED'
    | 'RECOVERY_REQUIRED'
    | 'UNDO_PENDING'
    | 'UNDONE'
    | 'UNDO_FAILED'
    | string
  undo_supported: boolean
  undo_deadline: string | null
  failure_reason: string | null
  created_at: string
  completed_at: string | null
}

export type ServiceHealthLevel = 'HEALTHY' | 'DEGRADED' | 'UNAVAILABLE' | 'UNKNOWN'

export interface HealthServiceEntry {
  name: string
  status: ServiceHealthLevel
  detail: string | null
  checked_at: string | null
}

export interface HealthIncidentItem {
  id: string
  incident_key: string
  category: string
  severity: 'INFO' | 'WARNING' | 'CRITICAL' | string
  status: 'active' | 'resolved' | string
  message: string
  first_seen_at: string
  last_seen_at: string
  resolved_at: string | null
}

export interface HealthOverviewResponse {
  overall_status: ServiceHealthLevel
  services: HealthServiceEntry[]
  storage: StorageSourceStatus[]
  tasks: {
    queued: number
    running: number
    failed: number
    stalled: number
    oldest_queued_seconds: number | null
  }
  ai_budget: {
    l2_bg_used: number
    l2_bg_limit: number
    l3_used: number
    l3_limit: number
    circuit_open: boolean
    circuit_until: string | null
  }
  last_backup: BackupRecord | null
  active_incidents: HealthIncidentItem[]
  recent_recoveries: HealthIncidentItem[]
  checked_at: string
}

export interface NotificationOutboxItem {
  id: string
  severity: 'INFO' | 'WARNING' | 'CRITICAL' | string
  category: string
  dedup_key: string
  status: 'PENDING' | 'SENDING' | 'SENT' | 'FAILED' | 'SUPPRESSED' | 'DELIVERY_UNKNOWN' | string
  title: string
  attempt_count: number
  last_error: string | null
  created_at: string
  sent_at: string | null
}

export interface DailyBriefPreview {
  date_local: string
  timezone: string
  text: string
  stats: Record<string, unknown>
}

export interface AutomationSettingsExtension {
  ai_daily_bg_l2_limit?: number
  ai_daily_l3_limit?: number
  ai_l2_timeout_s?: number
  ai_l3_timeout_s?: number
  ai_circuit_failures?: number
  ai_circuit_cooldown_s?: number
  ai_data_policy?: 'deny' | 'metadata_only' | 'snippet' | 'explicit_once'
  notify_enabled?: boolean
  notify_quiet_start?: string
  notify_quiet_end?: string
  notify_quiet_allow_critical?: boolean
  notify_cooldown_minutes?: number
  notify_timezone?: string
  daily_brief_enabled?: boolean
  daily_brief_time?: string
  disk_warn_free_pct?: number
  disk_warn_free_gb?: number
  disk_crit_free_pct?: number
  disk_crit_free_gb?: number
  audit_retention_days?: number
  inbox_max_file_mb?: number
}
