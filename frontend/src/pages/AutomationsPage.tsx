import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  FlaskConical,
  Play,
  RefreshCw,
  ShieldAlert,
  Workflow,
  History,
  CheckCircle2,
  XCircle,
} from 'lucide-react'
import { api } from '@/lib/api'
import { formatDateTime } from '@/lib/format'
import { useToast } from '@/hooks/useToast'
import type { AutomationDryRunResult, AutomationRule } from '@/types/api'
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  LoadingState,
} from '@/components/ui/Primitives'

const TRIGGER_LABELS: Record<string, string> = {
  'asset.received': '资产进入收件箱',
  'asset.indexed': '资产完成基础索引',
  'asset.ocr_completed': 'OCR 识别完成',
  'asset.duplicate_detected': '检测到重复文件',
  'asset.pending_review': '归档待人工确认',
  'storage.low_space': '存储空间不足',
  'storage.unavailable': '存储不可访问',
  'storage.recovered': '存储恢复访问',
  'task.failed': '后台任务失败',
  'task.stalled': '任务疑似卡死',
  'backup.failed': '数据库备份失败',
  'schedule.daily': '每日定时触发',
  'manual.trigger': '手动触发',
}

export function AutomationsPage() {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const [activeTab, setActiveTab] = useState<'rules' | 'runs'>('rules')
  const [selectedRuleId, setSelectedRuleId] = useState<string>('')
  const [dryRunResult, setDryRunResult] = useState<AutomationDryRunResult | null>(null)

  const rulesQuery = useQuery({
    queryKey: ['automation-rules'],
    queryFn: () => api.automations.rules(),
  })

  const runsQuery = useQuery({
    queryKey: ['automation-runs', selectedRuleId],
    queryFn: () =>
      api.automations.runs({
        rule_id: selectedRuleId || undefined,
        limit: 50,
      }),
    enabled: activeTab === 'runs',
  })

  const updateMutation = useMutation({
    mutationFn: ({ ruleId, payload }: { ruleId: string; payload: { enabled?: boolean; dry_run?: boolean } }) =>
      api.automations.updateRule(ruleId, payload),
    onSuccess: (updated) => {
      toast(`已更新规则「${updated.name}」(v${updated.version})`, 'success')
      void queryClient.invalidateQueries({ queryKey: ['automation-rules'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '更新规则失败', 'error'),
  })

  const dryRunMutation = useMutation({
    mutationFn: (ruleId: string) => api.automations.dryRun(ruleId),
    onSuccess: (res) => {
      setDryRunResult(res)
      toast(res.matched ? 'Dry-run 命中条件（零副作用）' : 'Dry-run 未命中当前样本（零副作用）', 'info')
    },
    onError: (err) => toast(err instanceof Error ? err.message : 'Dry-run 执行失败', 'error'),
  })

  const triggerMutation = useMutation({
    mutationFn: (ruleId: string) => api.automations.trigger(ruleId),
    onSuccess: (run) => {
      toast(`已触发规则执行 (${run.status})`, 'success')
      void queryClient.invalidateQueries({ queryKey: ['automation-rules'] })
      void queryClient.invalidateQueries({ queryKey: ['automation-runs'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '手动触发失败', 'error'),
  })

  const rules = rulesQuery.data ?? []
  const runs = runsQuery.data?.items ?? []

  return (
    <div className="max-w-5xl mx-auto px-5 py-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-[17px] font-semibold tracking-tight flex items-center gap-2">
            <Workflow className="w-4 h-4 text-[var(--accent)]" />
            自动化规则
          </h1>
          <p className="text-[12px] text-[var(--text-muted)]">
            受控白名单动作、幂等执行与版本快照；所有规则支持零副作用 Dry-run 演练
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="inline-flex rounded-md border overflow-hidden text-[12px]">
            <button
              type="button"
              onClick={() => setActiveTab('rules')}
              className={`px-3 py-1.5 transition-colors ${
                activeTab === 'rules'
                  ? 'bg-[var(--bg-selected)] text-[var(--text-primary)] font-medium'
                  : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'
              }`}
            >
              规则列表 ({rules.length})
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('runs')}
              className={`px-3 py-1.5 border-l transition-colors flex items-center gap-1.5 ${
                activeTab === 'runs'
                  ? 'bg-[var(--bg-selected)] text-[var(--text-primary)] font-medium'
                  : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'
              }`}
            >
              <History className="w-3.5 h-3.5" />
              运行历史
            </button>
          </div>
          <Button
            size="sm"
            onClick={() => {
              void rulesQuery.refetch()
              if (activeTab === 'runs') void runsQuery.refetch()
            }}
          >
            <RefreshCw className="w-3.5 h-3.5" /> 刷新
          </Button>
        </div>
      </div>

      {dryRunResult && (
        <div
          className="rounded-lg border p-3.5 space-y-2 text-[12.5px]"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 font-medium">
              <FlaskConical className="w-3.5 h-3.5 text-[var(--accent)]" />
              <span>
                Dry-run 演练结果 · 规则 <code>{dryRunResult.rule_id}</code> (v{dryRunResult.rule_version})
              </span>
              <Badge tone={dryRunResult.matched ? 'success' : 'neutral'}>
                {dryRunResult.matched ? '命中条件' : '未命中'}
              </Badge>
            </div>
            <Button size="sm" variant="ghost" onClick={() => setDryRunResult(null)}>
              关闭
            </Button>
          </div>
          {dryRunResult.planned_actions.length === 0 ? (
            <p className="text-[12px] text-[var(--text-muted)]">本次演练未规划任何动作（零副作用）。</p>
          ) : (
            <ul className="space-y-1">
              {dryRunResult.planned_actions.map((act) => (
                <li
                  key={act.ordinal}
                  className="flex items-center justify-between rounded px-2.5 py-1.5 border text-[12px]"
                  style={{ borderColor: 'var(--border-subtle)' }}
                >
                  <span className="font-mono">
                    #{act.ordinal + 1} {act.action_type}
                  </span>
                  <span className="text-[var(--text-muted)] truncate max-w-[60%]">
                    {act.reason ?? JSON.stringify(act.params)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {activeTab === 'rules' ? (
        rulesQuery.isLoading ? (
          <LoadingState label="正在加载自动化规则…" />
        ) : rulesQuery.isError ? (
          <ErrorState title="无法加载自动化规则" onRetry={() => void rulesQuery.refetch()} />
        ) : rules.length === 0 ? (
          <EmptyState
            title="暂无自动化规则"
            description="内置规则模板将在自动化引擎初始化后自动注册（默认停用或 Dry-run）。"
          />
        ) : (
          <div
            className="rounded-lg border overflow-hidden divide-y"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            {rules.map((rule: AutomationRule) => (
              <div key={rule.rule_id} className="px-4 py-3 flex flex-col gap-2">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[13.5px] font-medium">{rule.name}</span>
                      <Badge tone={rule.enabled ? 'success' : 'neutral'}>
                        {rule.enabled ? '已启用' : '已停用'}
                      </Badge>
                      {rule.dry_run && <Badge tone="warning">Dry-run 模式</Badge>}
                      <Badge tone="neutral">v{rule.version}</Badge>
                      <Badge tone="neutral">优先级 {rule.priority}</Badge>
                    </div>
                    <p className="text-[12px] text-[var(--text-muted)]">{rule.description}</p>
                    <div className="flex flex-wrap items-center gap-3 text-[11.5px] text-[var(--text-muted)] pt-0.5">
                      <span>
                        触发器：<code className="text-[var(--text-secondary)]">{TRIGGER_LABELS[rule.trigger] ?? rule.trigger}</code>
                      </span>
                      <span>执行次数：{rule.execution_count}</span>
                      <span>
                        最近执行：{rule.last_executed_at ? formatDateTime(rule.last_executed_at) : '从未执行'}
                      </span>
                      <span>冷却：{rule.cooldown_seconds}s</span>
                    </div>
                    {rule.last_error && (
                      <div className="flex items-center gap-1.5 text-[11.5px] text-[var(--danger)] pt-0.5">
                        <ShieldAlert className="w-3.5 h-3.5 shrink-0" />
                        <span className="truncate">最近失败：{rule.last_error}</span>
                      </div>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                    <Button
                      size="sm"
                      variant={rule.enabled ? 'secondary' : 'primary'}
                      disabled={updateMutation.isPending}
                      onClick={() =>
                        updateMutation.mutate({
                          ruleId: rule.rule_id,
                          payload: { enabled: !rule.enabled },
                        })
                      }
                    >
                      {rule.enabled ? '停用' : '启用'}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={updateMutation.isPending}
                      onClick={() =>
                        updateMutation.mutate({
                          ruleId: rule.rule_id,
                          payload: { dry_run: !rule.dry_run },
                        })
                      }
                    >
                      {rule.dry_run ? '切为实跑' : '切为演练'}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={dryRunMutation.isPending}
                      onClick={() => dryRunMutation.mutate(rule.rule_id)}
                    >
                      <FlaskConical className="w-3.5 h-3.5" /> Dry-run
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={triggerMutation.isPending}
                      onClick={() => triggerMutation.mutate(rule.rule_id)}
                    >
                      <Play className="w-3.5 h-3.5" /> 手动触发
                    </Button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )
      ) : (
        <div className="space-y-3">
          <div className="flex items-center gap-2 text-[12px]">
            <label htmlFor="rule-filter" className="text-[var(--text-muted)]">
              按规则筛选：
            </label>
            <select
              id="rule-filter"
              value={selectedRuleId}
              onChange={(e) => setSelectedRuleId(e.target.value)}
              className="h-7 px-2 rounded border text-[12px]"
              style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
            >
              <option value="">全部规则</option>
              {rules.map((r) => (
                <option key={r.rule_id} value={r.rule_id}>
                  {r.name}
                </option>
              ))}
            </select>
          </div>

          {runsQuery.isLoading ? (
            <LoadingState label="正在加载运行历史…" />
          ) : runsQuery.isError ? (
            <ErrorState title="无法加载运行历史" onRetry={() => void runsQuery.refetch()} />
          ) : runs.length === 0 ? (
            <EmptyState
              title="暂无执行记录"
              description="规则触发或 Dry-run 演练后将在此记录完整幂等执行历史。"
            />
          ) : (
            <div
              className="rounded-lg border overflow-hidden divide-y"
              style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
            >
              {runs.map((run) => (
                <div key={run.run_id} className="px-4 py-2.5 flex items-center justify-between gap-3 text-[12px]">
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex items-center gap-2">
                      {run.status === 'completed' ? (
                        <CheckCircle2 className="w-3.5 h-3.5 text-[var(--success)] shrink-0" />
                      ) : run.status === 'failed' ? (
                        <XCircle className="w-3.5 h-3.5 text-[var(--danger)] shrink-0" />
                      ) : null}
                      <span className="font-medium truncate">{run.rule_name ?? run.rule_id}</span>
                      <Badge tone="neutral">v{run.rule_version}</Badge>
                      {run.dry_run && <Badge tone="warning">Dry-run</Badge>}
                      <Badge
                        tone={
                          run.status === 'completed'
                            ? 'success'
                            : run.status === 'failed'
                              ? 'danger'
                              : 'neutral'
                        }
                      >
                        {run.status}
                      </Badge>
                    </div>
                    <div className="text-[11.5px] text-[var(--text-muted)] flex flex-wrap gap-3">
                      <span>动作：{run.actions_succeeded}/{run.actions_planned} 成功</span>
                      {run.actions_failed > 0 && (
                        <span className="text-[var(--danger)]">失败 {run.actions_failed}</span>
                      )}
                      <span>事件 {run.event_id.slice(0, 8)}</span>
                      {run.error_message && (
                        <span className="text-[var(--danger)] truncate max-w-[320px]">{run.error_message}</span>
                      )}
                    </div>
                  </div>
                  <span className="text-[11.5px] text-[var(--text-muted)] shrink-0">
                    {formatDateTime(run.created_at)}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
