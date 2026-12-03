import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Download, History, RefreshCw, RotateCcw } from 'lucide-react'
import { api } from '@/lib/api'
import { formatDateTime } from '@/lib/format'
import { useToast } from '@/hooks/useToast'
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  LoadingState,
} from '@/components/ui/Primitives'

const ACTOR_LABELS: Record<string, string> = {
  user_web: 'Web 用户',
  user_feishu: '飞书用户',
  automation_rule: '自动化规则',
  background_task: '后台任务',
  system_recovery: '系统恢复',
}

export function ActivityPage() {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const [actorFilter, setActorFilter] = useState('')
  const [typeFilter, setTypeFilter] = useState('')

  const activityQuery = useQuery({
    queryKey: ['activity', actorFilter, typeFilter],
    queryFn: () =>
      api.activity.list({
        actor_type: actorFilter || undefined,
        event_type: typeFilter || undefined,
        limit: 80,
      }),
  })

  const undoMutation = useMutation({
    mutationFn: (operationId: string) => api.operations.undo(operationId),
    onSuccess: () => {
      toast('已安全撤销该操作并追加审计记录', 'success')
      void queryClient.invalidateQueries({ queryKey: ['activity'] })
      void queryClient.invalidateQueries({ queryKey: ['operations'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '撤销失败（可能存在冲突）', 'error'),
  })

  const items = activityQuery.data?.items ?? []

  return (
    <div className="max-w-5xl mx-auto px-5 py-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-[17px] font-semibold tracking-tight flex items-center gap-2">
            <History className="w-4 h-4 text-[var(--accent)]" />
            动态与审计日志
          </h1>
          <p className="text-[12px] text-[var(--text-muted)]">
            应用层仅追加持久化审计流：接收、归档、标签、自动化、撤销、通知与存储恢复（不随资产级联删除）
          </p>
        </div>
        <div className="flex items-center gap-2">
          <a
            href={api.activity.exportUrl('json')}
            download
            className="inline-flex items-center gap-1.5 h-7 px-2.5 rounded-md border text-[12px] hover:bg-[var(--bg-hover)] transition-colors"
            style={{ borderColor: 'var(--border-subtle)' }}
          >
            <Download className="w-3.5 h-3.5" /> 导出脱敏报告
          </a>
          <Button size="sm" onClick={() => void activityQuery.refetch()}>
            <RefreshCw className="w-3.5 h-3.5" /> 刷新
          </Button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 text-[12px]">
        <select
          aria-label="按来源筛选"
          value={actorFilter}
          onChange={(e) => setActorFilter(e.target.value)}
          className="h-7 px-2 rounded border text-[12px]"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          <option value="">全部执行来源</option>
          <option value="user_web">Web 用户</option>
          <option value="user_feishu">飞书用户</option>
          <option value="automation_rule">自动化规则</option>
          <option value="background_task">后台任务</option>
          <option value="system_recovery">系统恢复</option>
        </select>
        <input
          type="text"
          value={typeFilter}
          onChange={(e) => setTypeFilter(e.target.value)}
          placeholder="按事件类型筛选（如 asset.archived）"
          className="h-7 px-2.5 rounded border text-[12px] w-56"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        />
      </div>

      {activityQuery.isLoading ? (
        <LoadingState label="正在加载审计日志…" />
      ) : activityQuery.isError ? (
        <ErrorState title="无法加载审计日志" onRetry={() => void activityQuery.refetch()} />
      ) : items.length === 0 ? (
        <EmptyState
          title="暂无审计记录"
          description="系统产生文件接收、归档、撤销、通知或健康恢复事件后将实时记录于此。"
        />
      ) : (
        <div
          className="rounded-lg border overflow-hidden divide-y"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          {items.map((ev) => (
            <div key={ev.id} className="px-4 py-2.5 flex items-start justify-between gap-3 text-[12px]">
              <div className="min-w-0 space-y-0.5">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone="neutral">{ACTOR_LABELS[ev.actor_type] ?? ev.actor_type}</Badge>
                  <code className="text-[11.5px] text-[var(--text-secondary)]">{ev.event_type}</code>
                  {ev.rule_id && (
                    <Badge tone="neutral">
                      规则 {ev.rule_id.slice(0, 8)}{ev.rule_version ? ` v${ev.rule_version}` : ''}
                    </Badge>
                  )}
                  {ev.undone && <Badge tone="warning">已撤销</Badge>}
                </div>
                <p className="text-[12.5px] text-[var(--text-primary)]">{ev.summary}</p>
              </div>
              <div className="flex items-center gap-2 shrink-0">
                {ev.undo_supported && !ev.undone && ev.operation_id && (
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={undoMutation.isPending}
                    onClick={() => undoMutation.mutate(ev.operation_id!)}
                  >
                    <RotateCcw className="w-3.5 h-3.5" /> 撤销
                  </Button>
                )}
                <span className="text-[11.5px] text-[var(--text-muted)]">
                  {formatDateTime(ev.created_at)}
                </span>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
