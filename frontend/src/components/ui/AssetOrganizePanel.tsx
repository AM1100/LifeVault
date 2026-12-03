import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { RefreshCw, Undo2 } from 'lucide-react'
import { Badge, Button } from '@/components/ui/Primitives'
import { useOrganizeJob } from '@/hooks/useOrganizeJob'
import { useToast } from '@/hooks/useToast'
import { api } from '@/lib/api'
import { formatDateTime } from '@/lib/format'
import { confidencePercent, invalidateOrganizeQueries, ORGANIZE_ACTION_LABELS, ORGANIZE_STATUS_LABELS } from '@/lib/organize'
import type { AssetSummary } from '@/types/api'

export function AssetOrganizePanel({ asset }: { asset: AssetSummary }) {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const [jobId, setJobId] = useState<string | null>(null)
  const logs = useQuery({
    queryKey: ['organize-logs', asset.id],
    queryFn: () => api.organize.logs(asset.id),
    enabled: asset.deletable === true,
  })
  const analyze = useMutation({
    mutationFn: () => api.organize.analyze(asset.id),
    onSuccess: (job) => {
      setJobId(job.id)
      invalidateOrganizeQueries(queryClient, asset.id)
      toast('已提交分析任务', 'success')
    },
    onError: (error) => toast(error.message, 'error'),
  })
  const undo = useMutation({
    mutationFn: () => api.organize.undo(asset.id),
    onSuccess: () => {
      invalidateOrganizeQueries(queryClient, asset.id)
      toast('已撤销归档', 'success')
    },
    onError: (error) => toast(error.message, 'error'),
  })
  const analyzing = useOrganizeJob(jobId, asset.id)
  const latestMove = logs.data?.items.find((log) => log.action !== 'ignore' && log.from_path !== log.to_path)
  const canUndo = latestMove && latestMove.action !== 'undo' && latestMove.to_path === asset.relative_path
  const status = asset.organize_status

  if (!asset.deletable && !asset.summary) return null

  return (
    <section className="space-y-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4">
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <h2 className="text-[12.5px] font-semibold">智能整理</h2>
        {asset.deletable && status && (
          <Badge tone={status === 'failed' ? 'danger' : status === 'pending_review' ? 'warning' : 'neutral'}>
            {ORGANIZE_STATUS_LABELS[status]}
          </Badge>
        )}
      </div>

      {asset.summary && (
        <div>
          <div className="text-[11px] text-[var(--text-muted)]">{asset.summary_source === 'ai' ? 'AI 摘要' : '摘要'}</div>
          <p className="mt-0.5 whitespace-pre-wrap break-words text-[12.5px]">{asset.summary}</p>
        </div>
      )}
      {asset.organize_confidence !== null && (
        <p className="text-[12px] text-[var(--text-secondary)]">置信度 {confidencePercent(asset.organize_confidence)}</p>
      )}
      {asset.organize_reason && <p className="whitespace-pre-wrap break-words text-[12px] text-[var(--text-secondary)]">{asset.organize_reason}</p>}
      {asset.organize_error && <p className="break-words text-[12px] text-[var(--danger)]">{asset.organize_error}</p>}
      {asset.organized_at && <p className="text-[11.5px] text-[var(--text-muted)]">归档于 {formatDateTime(asset.organized_at)}</p>}

      {asset.deletable && (
        <>
          <div className="flex flex-wrap gap-1.5">
            <Button size="sm" onClick={() => analyze.mutate()} disabled={analyzing || analyze.isPending || undo.isPending}>
              <RefreshCw size={13} /> {analyzing ? '正在分析…' : '重新 AI 分析'}
            </Button>
            {canUndo && (
              <Button size="sm" onClick={() => undo.mutate()} disabled={analyzing || analyze.isPending || undo.isPending}>
                <Undo2 size={13} /> {undo.isPending ? '正在撤销…' : '一键撤销归档'}
              </Button>
            )}
          </div>
          <div className="border-t pt-2.5">
            <h3 className="mb-2 text-[12px] font-medium">整理记录</h3>
            {logs.isPending && <p className="text-[11.5px] text-[var(--text-muted)]">正在加载整理记录…</p>}
            {logs.isError && (
              <button type="button" className="text-left text-[11.5px] text-[var(--danger)]" onClick={() => void logs.refetch()}>
                整理记录加载失败，点击重试
              </button>
            )}
            {logs.data?.items.length === 0 && <p className="text-[11.5px] text-[var(--text-muted)]">暂无整理记录</p>}
            {!!logs.data?.items.length && (
              <ol className="ml-1 space-y-3 border-l border-[var(--border-strong)]">
                {logs.data.items.map((log) => (
                  <li key={log.id} className="relative space-y-0.5 pl-3 text-[11.5px]">
                    <span className="absolute -left-[3px] top-1.5 h-[5px] w-[5px] rounded-full bg-[var(--text-muted)]" />
                    <p className="font-medium">{ORGANIZE_ACTION_LABELS[log.action]}</p>
                    <time dateTime={log.created_at} className="block text-[var(--text-muted)]">{formatDateTime(log.created_at)}</time>
                    <p className="whitespace-normal break-words font-mono text-[var(--text-secondary)]">
                      {log.from_path}{log.from_path !== log.to_path && <> → {log.to_path}</>}
                    </p>
                    {log.reason && <p className="break-words text-[var(--text-muted)]">{log.reason}</p>}
                  </li>
                ))}
              </ol>
            )}
          </div>
        </>
      )}
    </section>
  )
}
