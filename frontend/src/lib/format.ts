import type { AssetCategory, JobStatus } from '@/types/api'

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '0 B'
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let val = bytes / 1024
  let i = 0
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024
    i += 1
  }
  return `${val.toFixed(val >= 10 ? 1 : 2)} ${units[i]}`
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function formatCompactDate(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const now = Date.now()
  const diffMin = Math.floor((now - d.getTime()) / 60000)
  if (diffMin < 1) return '刚刚'
  if (diffMin < 60) return `${diffMin} 分钟前`
  const diffHr = Math.floor(diffMin / 60)
  if (diffHr < 24) return `${diffHr} 小时前`
  return d.toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' })
}

export const CATEGORY_LABELS: Record<AssetCategory, string> = {
  documents: '文档',
  images: '图片',
  notes: '笔记',
  code: '代码',
  other: '其他',
}

export const JOB_STATUS_LABELS: Record<JobStatus, string> = {
  pending: '等待中',
  scanning: '扫描中',
  parsing: '处理中',
  paused: '已暂停',
  completed: '已完成',
  failed: '已失败',
  cancelled: '已取消',
}

export const JOB_TYPE_LABELS: Record<string, string> = {
  scan: '文件扫描',
  dedup: '重复检测',
  ocr: 'OCR 识别',
  embed_text: '文本向量',
  embed_image: '图片向量',
  reindex: '索引重建',
  ai_organize: 'AI 智能整理',
}

export const SOURCE_STATUS_LABELS: Record<string, string> = {
  healthy: '正常',
  unmounted: '未挂载',
  inaccessible: '不可访问',
  permission_denied: '权限不足',
  scanning: '扫描中',
  error: '索引异常',
}

export interface SnippetPart {
  text: string
  highlighted: boolean
}

/**
 * Safely parse backend search snippets containing `<mark>...</mark>` into plain React text segments.
 * Never uses dangerouslySetInnerHTML, eliminating any snippet XSS vector.
 */
export function parseHighlightedSnippet(snippet: string): SnippetPart[] {
  if (!snippet) return []
  const parts: SnippetPart[] = []
  const regex = /<mark>(.*?)<\/mark>/gi
  let lastIndex = 0
  let match: RegExpExecArray | null
  while ((match = regex.exec(snippet)) !== null) {
    if (match.index > lastIndex) {
      parts.push({ text: unescapeBasicEntities(snippet.slice(lastIndex, match.index)), highlighted: false })
    }
    parts.push({ text: unescapeBasicEntities(match[1]), highlighted: true })
    lastIndex = regex.lastIndex
  }
  if (lastIndex < snippet.length) {
    parts.push({ text: unescapeBasicEntities(snippet.slice(lastIndex)), highlighted: false })
  }
  return parts
}

function unescapeBasicEntities(input: string): string {
  return input
    .replaceAll('&lt;', '<')
    .replaceAll('&gt;', '>')
    .replaceAll('&quot;', '"')
    .replaceAll('&#x27;', "'")
    .replaceAll('&#39;', "'")
    .replaceAll('&amp;', '&')
}
