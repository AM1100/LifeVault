import { useQuery } from '@tanstack/react-query'
import { HardDrive, RefreshCw, ShieldAlert, CheckCircle2 } from 'lucide-react'
import { api } from '@/lib/api'
import { SOURCE_STATUS_LABELS, formatBytes, formatDateTime } from '@/lib/format'
import { Badge, Button, EmptyState, ErrorState, LoadingState } from '@/components/ui/Primitives'

export function StoragePage() {
  const storageQuery = useQuery({
    queryKey: ['storage-status'],
    queryFn: () => api.storage.status(),
    refetchInterval: 15000,
  })

  if (storageQuery.isLoading) return <LoadingState label="正在读取存储与挂载状态…" />
  if (storageQuery.isError) {
    return <ErrorState title="无法获取存储监控" onRetry={() => void storageQuery.refetch()} />
  }

  const items = storageQuery.data ?? []

  return (
    <div className="max-w-5xl mx-auto px-5 py-5 space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-[17px] font-semibold tracking-tight">存储与数据源监控</h1>
          <p className="text-[12px] text-[var(--text-muted)]">
            只读读取挂载容量 · 外接硬盘未挂载或空目录熔断保护已启用（绝不批量删库）
          </p>
        </div>
        <Button size="sm" onClick={() => void storageQuery.refetch()}>
          <RefreshCw className="w-3.5 h-3.5" /> 刷新状态
        </Button>
      </div>

      {items.length === 0 ? (
        <EmptyState title="尚未配置数据源" description="请前往「设置与数据源」添加授权目录。" />
      ) : (
        <div
          className="rounded-lg border divide-y overflow-hidden"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          {items.map((src) => {
            const pct =
              src.total_bytes && src.used_bytes
                ? Math.min(100, Math.round((src.used_bytes / src.total_bytes) * 100))
                : 0
            const healthy = src.status === 'healthy' || src.status === 'scanning'
            return (
              <div key={src.source_id} className="p-4 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <HardDrive className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
                    <span className="font-medium text-[13.5px]">{src.name}</span>
                    <Badge tone={healthy ? 'success' : 'danger'}>
                      {healthy ? (
                        <span className="inline-flex items-center gap-1">
                          <CheckCircle2 className="w-3 h-3" /> {SOURCE_STATUS_LABELS[src.status] ?? src.status}
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1">
                          <ShieldAlert className="w-3 h-3" /> {SOURCE_STATUS_LABELS[src.status] ?? src.status}
                        </span>
                      )}
                    </Badge>
                    {src.require_sentinel && <Badge tone="accent">哨兵校验</Badge>}
                  </div>
                  <span className="text-[12px] text-[var(--text-muted)]">
                    已索引 {src.asset_count} 个文件 · 上次扫描 {formatDateTime(src.last_scanned_at)}
                  </span>
                </div>

                <div className="text-[12px] font-mono text-[var(--text-muted)]">{src.root_path}</div>

                {src.total_bytes != null && src.free_bytes != null && (
                  <div className="space-y-1">
                    <div className="h-1.5 w-full rounded-full overflow-hidden" style={{ background: 'var(--bg-surface-hover)' }}>
                      <div
                        className="h-full"
                        style={{
                          width: `${pct}%`,
                          background: pct > 90 ? 'var(--danger)' : 'var(--accent)',
                        }}
                      />
                    </div>
                    <div className="flex justify-between text-[11.5px] text-[var(--text-muted)] font-mono">
                      <span>已用 {formatBytes(src.used_bytes ?? 0)} / 共 {formatBytes(src.total_bytes)} ({pct}%)</span>
                      <span>剩余 {formatBytes(src.free_bytes)}</span>
                    </div>
                  </div>
                )}

                {src.last_error && (
                  <div
                    className="text-[12px] px-2.5 py-1.5 rounded font-mono"
                    style={{ background: 'var(--danger-subtle)', color: 'var(--danger)' }}
                  >
                    {src.last_error}
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
