import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Cpu,
  HardDrive,
  RefreshCw,
  ShieldCheck,
  Database,
} from 'lucide-react'
import { api } from '@/lib/api'
import { formatBytes, formatDateTime } from '@/lib/format'
import { useToast } from '@/hooks/useToast'
import type { ServiceHealthLevel } from '@/types/api'
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  LoadingState,
} from '@/components/ui/Primitives'

function levelTone(level: ServiceHealthLevel | string): 'success' | 'warning' | 'danger' | 'neutral' {
  if (level === 'HEALTHY') return 'success'
  if (level === 'DEGRADED') return 'warning'
  if (level === 'UNAVAILABLE') return 'danger'
  return 'neutral'
}

export function HealthPage() {
  const queryClient = useQueryClient()
  const { toast } = useToast()

  const overviewQuery = useQuery({
    queryKey: ['health-overview'],
    queryFn: () => api.healthOverview.get(),
    refetchInterval: 30_000,
  })

  const checkMutation = useMutation({
    mutationFn: () => api.healthOverview.check(),
    onSuccess: (data) => {
      queryClient.setQueryData(['health-overview'], data)
      toast('已完成轻量 L0 健康巡检', 'success')
    },
    onError: (err) => toast(err instanceof Error ? err.message : '健康检查失败', 'error'),
  })

  const data = overviewQuery.data

  return (
    <div className="max-w-5xl mx-auto px-5 py-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-[17px] font-semibold tracking-tight flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 text-[var(--accent)]" />
            系统健康监控
            {data && <Badge tone={levelTone(data.overall_status)}>{data.overall_status}</Badge>}
          </h1>
          <p className="text-[12px] text-[var(--text-muted)]">
            纯 L0 本地监控（0 次 AI 调用）；核心存活与飞书/agy 可选依赖严格分离
          </p>
        </div>
        <Button
          size="sm"
          disabled={checkMutation.isPending}
          onClick={() => checkMutation.mutate()}
        >
          <RefreshCw className="w-3.5 h-3.5" /> 立即检查
        </Button>
      </div>

      {overviewQuery.isLoading ? (
        <LoadingState label="正在读取系统健康状态…" />
      ) : overviewQuery.isError ? (
        <ErrorState title="无法加载系统健康状态" onRetry={() => void overviewQuery.refetch()} />
      ) : !data ? (
        <EmptyState
          title="暂无健康快照"
          description="点击「立即检查」生成当前系统健康状态。"
        />
      ) : (
        <div className="space-y-4">
          {/* Active Incidents */}
          {data.active_incidents.length > 0 && (
            <section
              className="rounded-lg border p-3.5 space-y-2"
              style={{ background: 'var(--bg-surface)', borderColor: 'var(--danger)' }}
            >
              <div className="text-[12.5px] font-semibold flex items-center gap-1.5 text-[var(--danger)]">
                <AlertTriangle className="w-4 h-4" />
                当前活跃异常 ({data.active_incidents.length})
              </div>
              <div className="divide-y" style={{ borderColor: 'var(--border-subtle)' }}>
                {data.active_incidents.map((inc) => (
                  <div key={inc.id} className="py-1.5 flex items-center justify-between gap-3 text-[12px]">
                    <div className="min-w-0 flex items-center gap-2">
                      <Badge tone={inc.severity === 'CRITICAL' ? 'danger' : 'warning'}>{inc.severity}</Badge>
                      <span className="truncate">{inc.message}</span>
                    </div>
                    <span className="text-[11px] text-[var(--text-muted)] shrink-0">
                      首次 {formatDateTime(inc.first_seen_at)}
                    </span>
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* Services Grid */}
          <section
            className="rounded-lg border overflow-hidden"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            <div className="px-4 py-2.5 border-b text-[12.5px] font-medium flex items-center gap-1.5">
              <Activity className="w-3.5 h-3.5 text-[var(--accent)]" />
              服务组件状态
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 divide-y sm:divide-y-0 sm:gap-px bg-[var(--border-subtle)]">
              {data.services.map((svc) => (
                <div
                  key={svc.name}
                  className="px-3.5 py-2.5 flex items-center justify-between gap-2 text-[12px]"
                  style={{ background: 'var(--bg-surface)' }}
                >
                  <div className="min-w-0">
                    <div className="font-medium truncate">{svc.name}</div>
                    {svc.detail && (
                      <div className="text-[11px] text-[var(--text-muted)] truncate">{svc.detail}</div>
                    )}
                  </div>
                  <Badge tone={levelTone(svc.status)}>{svc.status}</Badge>
                </div>
              ))}
            </div>
          </section>

          {/* Storage Health */}
          <section
            className="rounded-lg border overflow-hidden"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            <div className="px-4 py-2.5 border-b text-[12.5px] font-medium flex items-center gap-1.5">
              <HardDrive className="w-3.5 h-3.5 text-[var(--accent)]" />
              存储与数据源挂载
            </div>
            {data.storage.length === 0 ? (
              <div className="px-4 py-4 text-[12px] text-[var(--text-muted)]">尚未配置数据源。</div>
            ) : (
              <div className="divide-y">
                {data.storage.map((src) => {
                  const total = src.total_bytes ?? 0
                  const used = src.used_bytes ?? 0
                  const free = src.free_bytes ?? 0
                  const pct = total > 0 ? Math.round((used / total) * 100) : 0
                  const healthyMount = src.status === 'healthy'
                  return (
                    <div key={src.source_id} className="px-4 py-2.5 space-y-1 text-[12px]">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2 min-w-0">
                          <span className="font-medium truncate">{src.name}</span>
                          <Badge tone={healthyMount ? 'success' : 'danger'}>
                            {healthyMount ? '正常挂载' : src.status}
                          </Badge>
                        </div>
                        <span className="text-[11.5px] text-[var(--text-muted)] shrink-0">
                          {total > 0
                            ? `剩余 ${formatBytes(free)} / 总计 ${formatBytes(total)} (${pct}% 已用)`
                            : '容量未知'}
                        </span>
                      </div>
                      <div className="h-1.5 rounded-full overflow-hidden bg-[var(--bg-hover)]">
                        <div
                          className="h-full rounded-full transition-all"
                          style={{
                            width: `${Math.min(100, pct)}%`,
                            background:
                              pct >= 90 ? 'var(--danger)' : pct >= 80 ? 'var(--warning)' : 'var(--accent)',
                          }}
                        />
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </section>

          {/* Tasks, AI Budget & Backup */}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div
              className="rounded-lg border p-3.5 space-y-1.5 text-[12px]"
              style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
            >
              <div className="font-medium flex items-center gap-1.5">
                <Cpu className="w-3.5 h-3.5 text-[var(--accent)]" /> 后台任务健康
              </div>
              <div className="grid grid-cols-2 gap-1 text-[11.5px] text-[var(--text-muted)]">
                <span>等待中：{data.tasks.queued}</span>
                <span>运行中：{data.tasks.running}</span>
                <span className={data.tasks.failed > 0 ? 'text-[var(--danger)]' : ''}>
                  失败：{data.tasks.failed}
                </span>
                <span className={data.tasks.stalled > 0 ? 'text-[var(--warning)]' : ''}>
                  卡死：{data.tasks.stalled}
                </span>
              </div>
            </div>

            <div
              className="rounded-lg border p-3.5 space-y-1.5 text-[12px]"
              style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
            >
              <div className="font-medium flex items-center justify-between">
                <span>AI 今日预算</span>
                <Badge tone={data.ai_budget.circuit_open ? 'danger' : 'success'}>
                  {data.ai_budget.circuit_open ? '熔断冷却中' : '正常'}
                </Badge>
              </div>
              <div className="text-[11.5px] text-[var(--text-muted)] space-y-0.5">
                <div>后台 L2：{data.ai_budget.l2_bg_used} / {data.ai_budget.l2_bg_limit}</div>
                <div>L3 复杂问答：{data.ai_budget.l3_used} / {data.ai_budget.l3_limit}</div>
              </div>
            </div>

            <div
              className="rounded-lg border p-3.5 space-y-1.5 text-[12px]"
              style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
            >
              <div className="font-medium flex items-center gap-1.5">
                <Database className="w-3.5 h-3.5 text-[var(--accent)]" /> 最近数据库备份
              </div>
              {data.last_backup ? (
                <div className="text-[11.5px] text-[var(--text-muted)] space-y-0.5">
                  <div className="flex items-center gap-1.5">
                    <CheckCircle2 className="w-3 h-3 text-[var(--success)]" />
                    <span>{data.last_backup.integrity_status}</span>
                    <span>({formatBytes(data.last_backup.size_bytes)})</span>
                  </div>
                  <div>{formatDateTime(data.last_backup.created_at)}</div>
                </div>
              ) : (
                <div className="text-[11.5px] text-[var(--text-muted)]">尚无备份记录</div>
              )}
            </div>
          </div>

          <p className="text-[11px] text-[var(--text-muted)]">
            边界说明：当前监控运行于 LifeVault 进程内部；若 LifeVault 自身完全宕机，内部监控无法发出飞书告警。最近巡检：{formatDateTime(data.checked_at)}。
          </p>
        </div>
      )}
    </div>
  )
}
