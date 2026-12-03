import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { RotateCcw, Square, RefreshCw, Pause, Play } from 'lucide-react'
import { api } from '@/lib/api'
import { JOB_STATUS_LABELS, JOB_TYPE_LABELS, formatDateTime } from '@/lib/format'
import { useToast } from '@/hooks/useToast'
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  LoadingState,
} from '@/components/ui/Primitives'

export function JobsPage() {
  const queryClient = useQueryClient()
  const { toast } = useToast()

  const jobsQuery = useQuery({
    queryKey: ['jobs'],
    queryFn: () => api.jobs.list({ page: 1, page_size: 50 }),
    refetchInterval: 4000,
  })

  const cancelMutation = useMutation({
    mutationFn: (id: string) => api.jobs.cancel(id),
    onSuccess: () => {
      toast('已请求取消任务', 'info')
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '取消失败', 'error'),
  })

  const retryMutation = useMutation({
    mutationFn: (id: string) => api.jobs.retry(id),
    onSuccess: () => {
      toast('已重新触发索引任务', 'success')
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '重试失败', 'error'),
  })

  const pauseMutation = useMutation({
    mutationFn: (id: string) => api.jobs.pause(id),
    onSuccess: () => {
      toast('任务已暂停', 'info')
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '暂停失败', 'error'),
  })

  const resumeMutation = useMutation({
    mutationFn: (id: string) => api.jobs.resume(id),
    onSuccess: () => {
      toast('任务已恢复排队', 'success')
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '恢复失败', 'error'),
  })

  const jobs = jobsQuery.data?.items ?? []

  return (
    <div className="max-w-5xl mx-auto px-5 py-5 space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-[17px] font-semibold tracking-tight">索引任务</h1>
          <p className="text-[12px] text-[var(--text-muted)]">
            单并发后台增量扫描与正文解析，不阻塞日常浏览与检索
          </p>
        </div>
        <Button size="sm" onClick={() => void jobsQuery.refetch()}>
          <RefreshCw className="w-3.5 h-3.5" /> 刷新
        </Button>
      </div>

      {jobsQuery.isLoading ? (
        <LoadingState label="正在加载索引任务…" />
      ) : jobsQuery.isError ? (
        <ErrorState title="无法加载索引任务" onRetry={() => void jobsQuery.refetch()} />
      ) : jobs.length === 0 ? (
        <EmptyState title="暂无索引任务" description="在「设置与数据源」中触发扫描后，任务进度会在此实时展示。" />
      ) : (
        <div
          className="rounded-lg border divide-y overflow-hidden"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          {jobs.map((job) => {
            const pct = job.total_files > 0 ? Math.min(100, Math.round((job.processed_files / job.total_files) * 100)) : job.status === 'completed' ? 100 : 0
            const isActive = ['pending', 'scanning', 'parsing'].includes(job.status)
            const isPaused = job.status === 'paused'
            const canRetry = ['failed', 'cancelled'].includes(job.status)

            return (
              <div key={job.id} className="p-4 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="font-medium text-[13.5px]">{job.source_name || job.source_id}</span>
                    {job.job_type && (
                      <Badge tone="accent">{JOB_TYPE_LABELS[job.job_type] ?? job.job_type}</Badge>
                    )}
                    <Badge tone={job.mode === 'full' ? 'warning' : 'neutral'}>
                      {job.mode === 'full' ? '全量' : '增量'}
                    </Badge>
                    <Badge
                      tone={
                        job.status === 'completed'
                          ? 'success'
                          : job.status === 'failed'
                            ? 'danger'
                            : job.status === 'paused'
                              ? 'warning'
                              : job.status === 'cancelled'
                                ? 'neutral'
                                : 'accent'
                      }
                    >
                      {JOB_STATUS_LABELS[job.status]}
                    </Badge>
                  </div>

                  <div className="flex items-center gap-1.5">
                    {isActive && (
                      <Button size="sm" onClick={() => pauseMutation.mutate(job.id)}>
                        <Pause className="w-3 h-3" /> 暂停
                      </Button>
                    )}
                    {isPaused && (
                      <Button size="sm" variant="primary" onClick={() => resumeMutation.mutate(job.id)}>
                        <Play className="w-3 h-3" /> 恢复
                      </Button>
                    )}
                    {(isActive || isPaused) && (
                      <Button size="sm" variant="danger" onClick={() => cancelMutation.mutate(job.id)}>
                        <Square className="w-3 h-3" /> 取消
                      </Button>
                    )}
                    {canRetry && (
                      <Button size="sm" onClick={() => retryMutation.mutate(job.id)}>
                        <RotateCcw className="w-3 h-3" /> 重试
                      </Button>
                    )}
                  </div>
                </div>

                {/* Progress bar */}
                <div className="h-1.5 w-full rounded-full overflow-hidden" style={{ background: 'var(--bg-surface-hover)' }}>
                  <div
                    className="h-full transition-all duration-200"
                    style={{
                      width: `${pct}%`,
                      background: job.status === 'failed' ? 'var(--danger)' : 'var(--accent)',
                    }}
                  />
                </div>

                <div className="flex flex-wrap items-center justify-between text-[11.5px] text-[var(--text-muted)] gap-2">
                  <span>
                    进度：{job.processed_files}/{job.total_files}（成功 {job.succeeded_files} · 失败 {job.failed_files}）
                  </span>
                  <span>
                    开始：{formatDateTime(job.started_at)} · 完成：{formatDateTime(job.finished_at)}
                  </span>
                </div>

                {job.error_message && (
                  <div
                    className="text-[12px] px-2.5 py-1.5 rounded font-mono"
                    style={{ background: 'var(--danger-subtle)', color: 'var(--danger)' }}
                  >
                    {job.error_message}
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
