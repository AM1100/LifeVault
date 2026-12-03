import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Copy, Download, RefreshCw } from 'lucide-react'
import { api } from '@/lib/api'
import { formatBytes, formatCompactDate } from '@/lib/format'
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  FileTypeIcon,
  LoadingState,
} from '@/components/ui/Primitives'

export function DuplicatesPage() {
  const dupQuery = useQuery({
    queryKey: ['duplicates'],
    queryFn: () => api.duplicates.list(),
  })

  if (dupQuery.isLoading) return <LoadingState label="正在按 SHA-256 聚合重复文件…" />
  if (dupQuery.isError || !dupQuery.data) {
    return <ErrorState title="无法加载重复文件报告" onRetry={() => void dupQuery.refetch()} />
  }

  const data = dupQuery.data

  return (
    <div className="max-w-5xl mx-auto px-5 py-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[17px] font-semibold tracking-tight">重复文件检测</h1>
          <p className="text-[12px] text-[var(--text-muted)]">
            基于精确 SHA-256 哈希识别（仅提供检测与保留建议，绝不自动删除原文件）
          </p>
        </div>
        <div className="flex items-center gap-2">
          <a
            href={api.duplicates.exportUrl('csv')}
            className="inline-flex items-center gap-1.5 h-7 px-2.5 rounded-md border text-[12px] font-medium hover:opacity-90"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
          >
            <Download className="w-3.5 h-3.5" /> 导出 CSV
          </a>
          <a
            href={api.duplicates.exportUrl('json')}
            className="inline-flex items-center gap-1.5 h-7 px-2.5 rounded-md border text-[12px] font-medium hover:opacity-90"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
          >
            <Download className="w-3.5 h-3.5" /> 导出 JSON
          </a>
          <Button size="sm" onClick={() => void dupQuery.refetch()}>
            <RefreshCw className="w-3.5 h-3.5" /> 刷新
          </Button>
        </div>
      </div>

      {/* Summary Strip */}
      <div
        className="grid grid-cols-3 border rounded-lg divide-x overflow-hidden"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
      >
        <div className="px-4 py-3">
          <div className="text-[11.5px] text-[var(--text-muted)]">重复组数</div>
          <div className="text-[18px] font-semibold mt-0.5">{data.total_groups}</div>
        </div>
        <div className="px-4 py-3">
          <div className="text-[11.5px] text-[var(--text-muted)]">重复文件总数</div>
          <div className="text-[18px] font-semibold mt-0.5">{data.total_duplicate_files}</div>
        </div>
        <div className="px-4 py-3">
          <div className="text-[11.5px] text-[var(--text-muted)]">理论可节省空间</div>
          <div className="text-[18px] font-semibold mt-0.5" style={{ color: 'var(--accent)' }}>
            {formatBytes(data.reclaimable_bytes)}
          </div>
        </div>
      </div>

      {data.groups.length === 0 ? (
        <EmptyState
          title="未发现内容重复的文件"
          description="所有已索引资产的 SHA-256 哈希均唯一。"
        />
      ) : (
        <div className="space-y-3">
          {data.groups.map((grp) => (
            <div
              key={grp.sha256}
              className="rounded-lg border overflow-hidden"
              style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
            >
              <div className="px-4 py-2.5 border-b flex flex-wrap items-center justify-between gap-2 text-[12px]">
                <span className="inline-flex items-center gap-2 font-mono text-[var(--text-secondary)]">
                  <Copy className="w-3.5 h-3.5 text-[var(--text-muted)]" />
                  SHA-256: {grp.sha256.slice(0, 16)}…
                </span>
                <span className="text-[var(--text-muted)]">
                  {grp.count} 个副本 · 单文件 {formatBytes(grp.size_bytes)} · 可省 {formatBytes(grp.reclaimable_bytes)}
                </span>
              </div>
              <div className="divide-y">
                {grp.assets.map((a) => (
                  <Link
                    key={a.id}
                    to={`/assets/${a.id}`}
                    className="flex items-center justify-between gap-3 px-4 py-2 hover:bg-[var(--bg-surface-hover)]"
                  >
                    <div className="flex items-center gap-2.5 min-w-0">
                      <FileTypeIcon category={a.category} extension={a.extension} />
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="text-[13px] font-medium truncate">{a.filename}</span>
                          {a.id === grp.recommended_keep_id && <Badge tone="success">建议保留</Badge>}
                        </div>
                        <div className="text-[11.5px] font-mono text-[var(--text-muted)] truncate">
                          {a.relative_path}
                        </div>
                      </div>
                    </div>
                    <span className="text-[11.5px] text-[var(--text-muted)] shrink-0">
                      {formatCompactDate(a.modified_at)}
                    </span>
                  </Link>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
