import type {
  AiModelInfo,
  AssetCategory,
  AssetContentResponse,
  AssetDetail,
  AssetSummary,
  AuthResponse,
  BackupRecord,
  DataSource,
  DataSourceListResponse,
  DuplicatesResponse,
  FeishuAuditLog,
  FeishuSettings,
  FeishuSettingsPatch,
  FeishuStatus,
  FolderTreeResponse,
  HealthResponse,
  IndexJob,
  OcrOverviewResponse,
  OrganizeAccept,
  OrganizeHealth,
  OrganizeLog,
  OrganizeMetrics,
  OrganizeSettings,
  OrganizeStatus,
  PaginatedResponse,
  SearchHistoryItem,
  SearchMode,
  SearchResponse,
  SettingsResponse,
  StatsResponse,
  StorageSourceStatus,
  Tag,
  UploadResponse,
} from '@/types/api'

const API_BASE = '/api/v1'

let csrfTokenMemory: string | null = null

export function setCsrfToken(token: string | null): void {
  csrfTokenMemory = token
}

function readCookie(name: string): string | null {
  const match = document.cookie
    .split('; ')
    .find((row) => row.startsWith(`${name}=`))
  return match ? decodeURIComponent(match.split('=').slice(1).join('=')) : null
}

function getCsrfToken(): string | null {
  return csrfTokenMemory ?? readCookie('lv_csrf')
}

export class ApiError extends Error {
  status: number
  code: string
  details: Record<string, unknown>

  constructor(status: number, code: string, message: string, details: Record<string, unknown> = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.details = details
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? 'GET').toUpperCase()
  const headers = new Headers(init.headers)
  if (!headers.has('Accept')) headers.set('Accept', 'application/json')
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  if (method !== 'GET' && method !== 'HEAD' && path !== '/auth/login') {
    const token = getCsrfToken()
    if (token) headers.set('X-CSRF-Token', token)
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    method,
    headers,
    credentials: 'include',
  })

  if (res.status === 204) {
    return undefined as T
  }

  const contentType = res.headers.get('content-type') ?? ''
  const data = contentType.includes('application/json') ? await res.json() : null

  if (!res.ok) {
    const errObj = data?.error
    throw new ApiError(
      res.status,
      errObj?.code ?? `HTTP_${res.status}`,
      errObj?.message ?? data?.detail ?? res.statusText ?? '请求失败',
      errObj?.details ?? {},
    )
  }

  return data as T
}

function toQuery(params: Record<string, string | number | boolean | undefined | null>): string {
  const sp = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') {
      sp.set(k, String(v))
    }
  }
  const s = sp.toString()
  return s ? `?${s}` : ''
}

export const api = {
  health: () => request<HealthResponse>('/health'),
  stats: () => request<StatsResponse>('/stats'),

  auth: {
    me: async () => {
      const res = await request<AuthResponse>('/auth/me')
      setCsrfToken(res.csrf_token)
      return res
    },
    login: async (username: string, password: string) => {
      const res = await request<AuthResponse>('/auth/login', {
        method: 'POST',
        body: JSON.stringify({ username, password }),
      })
      setCsrfToken(res.csrf_token)
      return res
    },
    logout: async () => {
      await request<void>('/auth/logout', { method: 'POST' })
      setCsrfToken(null)
    },
    changePassword: (current_password: string, new_password: string) =>
      request<void>('/auth/password', {
        method: 'POST',
        body: JSON.stringify({ current_password, new_password }),
      }),
  },

  sources: {
    list: () => request<DataSourceListResponse>('/sources'),
    create: (payload: {
      name: string
      root_path: string
      exclude_patterns?: string[]
      watch_enabled?: boolean
    }) =>
      request<DataSource>('/sources', {
        method: 'POST',
        body: JSON.stringify(payload),
      }),
    update: (
      sourceId: string,
      payload: Partial<Pick<DataSource, 'name' | 'enabled' | 'exclude_patterns' | 'watch_enabled'>>,
    ) =>
      request<DataSource>(`/sources/${sourceId}`, {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }),
    remove: (sourceId: string) => request<void>(`/sources/${sourceId}`, { method: 'DELETE' }),
    scan: (sourceId: string, mode: 'incremental' | 'full' = 'incremental') =>
      request<IndexJob>(`/sources/${sourceId}/scan`, {
        method: 'POST',
        body: JSON.stringify({ mode }),
      }),
    check: (sourceId: string) =>
      request<Record<string, unknown>>(`/sources/${sourceId}/check`, { method: 'POST' }),
  },

  folders: {
    tree: () => request<FolderTreeResponse>('/folders/tree'),
  },

  organize: {
    inbox: (params: { page?: number; page_size?: number; include_failed?: boolean } = {}) =>
      request<PaginatedResponse<AssetSummary>>(`/organize/inbox${toQuery(params)}`),
    analyze: (id: string) => request<IndexJob>(`/organize/assets/${id}/analyze`, { method: 'POST' }),
    batchAnalyze: (asset_ids?: string[]) =>
      request<IndexJob>('/organize/batch/analyze', {
        method: 'POST',
        body: asset_ids ? JSON.stringify({ asset_ids }) : undefined,
      }),
    accept: (id: string, payload?: OrganizeAccept) =>
      request<AssetSummary>(`/organize/assets/${id}/accept`, {
        method: 'POST',
        body: payload ? JSON.stringify(payload) : undefined,
      }),
    ignore: (id: string) => request<AssetSummary>(`/organize/assets/${id}/ignore`, { method: 'POST' }),
    undo: (id: string) => request<AssetSummary>(`/organize/assets/${id}/undo`, { method: 'POST' }),
    logs: (id: string) => request<{ items: OrganizeLog[] }>(`/organize/assets/${id}/logs`),
    health: () => request<OrganizeHealth>('/organize/health'),
    metrics: () => request<OrganizeMetrics>('/organize/metrics'),
  },

  assets: {
    list: (params: {
      page?: number
      page_size?: number
      category?: AssetCategory | ''
      file_type?: string
      source_id?: string
      directory?: string
      directory_prefix?: string
      organize_status?: OrganizeStatus
      tag_ids?: string
      sort_by?: 'name' | 'modified_at' | 'size_bytes' | 'created_at'
      sort_order?: 'asc' | 'desc'
    }) => request<PaginatedResponse<AssetSummary>>(`/assets${toQuery(params)}`),
    get: (assetId: string) => request<AssetDetail>(`/assets/${assetId}`),
    content: (assetId: string) => request<AssetContentResponse>(`/assets/${assetId}/content`),
    setTags: (assetId: string, tag_ids: string[]) =>
      request<AssetSummary>(`/assets/${assetId}/tags`, {
        method: 'PUT',
        body: JSON.stringify({ tag_ids }),
      }),
    batchTags: (asset_ids: string[], tag_id: string, action: 'add' | 'remove') =>
      request<void>('/assets/batch/tags', {
        method: 'POST',
        body: JSON.stringify({ asset_ids, tag_id, action }),
      }),
    remove: (assetId: string) =>
      request<void>(`/assets/${assetId}`, {
        method: 'DELETE',
      }),
    batchDelete: (asset_ids: string[]) =>
      request<{ deleted: number }>('/assets/batch/delete', {
        method: 'POST',
        body: JSON.stringify({ asset_ids }),
      }),
    upload: (files: File[], subdir?: string) => {
      const form = new FormData()
      for (const f of files) {
        form.append('files', f)
      }
      if (subdir && subdir.trim()) {
        form.append('subdir', subdir.trim())
      }
      return request<UploadResponse>('/assets/upload', {
        method: 'POST',
        body: form,
      })
    },
    previewUrl: (assetId: string) => `${API_BASE}/assets/${assetId}/preview`,
    thumbnailUrl: (assetId: string) => `${API_BASE}/assets/${assetId}/thumbnail`,
    downloadUrl: (assetId: string) => `${API_BASE}/assets/${assetId}/download`,
  },

  search: (params: {
    q: string
    mode?: SearchMode
    category?: AssetCategory | ''
    file_type?: string
    source_id?: string
    tag_ids?: string
    date_from?: string
    date_to?: string
    page?: number
    page_size?: number
  }) => request<SearchResponse>(`/search${toQuery(params)}`),

  searchHistory: {
    list: () =>
      request<{ items: SearchHistoryItem[] } | SearchHistoryItem[]>('/search/history').then((r) =>
        Array.isArray(r) ? r : r.items,
      ),
    clear: () => request<void>('/search/history', { method: 'DELETE' }),
  },

  storage: {
    status: () =>
      request<{ items: StorageSourceStatus[] } | StorageSourceStatus[]>('/storage/status').then((r) =>
        Array.isArray(r) ? r : r.items,
      ),
  },

  duplicates: {
    list: () => request<DuplicatesResponse>('/duplicates'),
    exportUrl: (format: 'json' | 'csv' = 'csv') => `${API_BASE}/duplicates/export?format=${format}`,
  },

  ocr: {
    status: () => request<OcrOverviewResponse>('/ocr/status'),
    runAsset: (assetId: string) => request<IndexJob>(`/ocr/assets/${assetId}`, { method: 'POST' }),
    runBatch: (sourceId?: string) =>
      request<IndexJob>('/ocr/batch', {
        method: 'POST',
        body: JSON.stringify(sourceId ? { source_id: sourceId } : {}),
      }),
  },

  backups: {
    list: () =>
      request<{ items: BackupRecord[] } | BackupRecord[]>('/backups').then((r) =>
        Array.isArray(r) ? r : r.items,
      ),
    create: () => request<BackupRecord>('/backups', { method: 'POST' }),
    verify: (backupId: string) =>
      request<{ id: string; integrity_status: string }>(`/backups/${backupId}/verify`, { method: 'POST' }),
    restore: (backupId: string) =>
      request<{ restored: boolean; safety_backup_id?: string }>(`/backups/${backupId}/restore`, {
        method: 'POST',
        body: JSON.stringify({ confirm: true }),
      }),
  },

  models: {
    list: () =>
      request<{ items: AiModelInfo[] } | AiModelInfo[]>('/models').then((r) =>
        Array.isArray(r) ? r : r.items,
      ),
    enable: (modelId: string) => request<AiModelInfo>(`/models/${modelId}/enable`, { method: 'POST' }),
    disable: (modelId: string) => request<AiModelInfo>(`/models/${modelId}/disable`, { method: 'POST' }),
    unload: (modelId: string) => request<AiModelInfo>(`/models/${modelId}/unload`, { method: 'POST' }),
  },

  tags: {
    list: () => request<{ items: Tag[] } | Tag[]>('/tags').then((r) => (Array.isArray(r) ? r : r.items)),
    create: (name: string, color: string) =>
      request<Tag>('/tags', { method: 'POST', body: JSON.stringify({ name, color }) }),
    update: (tagId: string, payload: { name?: string; color?: string }) =>
      request<Tag>(`/tags/${tagId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
    remove: (tagId: string) => request<void>(`/tags/${tagId}`, { method: 'DELETE' }),
  },

  jobs: {
    list: (params: { status?: string; source_id?: string; page?: number; page_size?: number } = {}) =>
      request<PaginatedResponse<IndexJob>>(`/jobs${toQuery(params)}`),
    get: (jobId: string) => request<IndexJob>(`/jobs/${jobId}`),
    cancel: (jobId: string) => request<IndexJob>(`/jobs/${jobId}/cancel`, { method: 'POST' }),
    retry: (jobId: string) => request<IndexJob>(`/jobs/${jobId}/retry`, { method: 'POST' }),
    pause: (jobId: string) => request<IndexJob>(`/jobs/${jobId}/pause`, { method: 'POST' }),
    resume: (jobId: string) => request<IndexJob>(`/jobs/${jobId}/resume`, { method: 'POST' }),
  },

  settings: {
    get: () => request<SettingsResponse>('/settings'),
    update: (payload: Partial<OrganizeSettings & Pick<SettingsResponse, 'theme' | 'default_view_mode' | 'exclude_patterns_global'>>) =>
      request<SettingsResponse>('/settings', {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }),
  },

  feishu: {
    status: () => request<FeishuStatus>('/feishu/status'),
    settings: () => request<FeishuSettings>('/feishu/settings'),
    updateSettings: (payload: FeishuSettingsPatch) =>
      request<FeishuSettings>('/feishu/settings', {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }),
    logs: (params: { page?: number; page_size?: number; direction?: string; status?: string; intent?: string } = {}) =>
      request<PaginatedResponse<FeishuAuditLog>>(`/feishu/logs${toQuery(params)}`),
  },
}
