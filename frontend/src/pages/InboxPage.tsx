import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, Folder, RefreshCw } from 'lucide-react'
import { Badge, Button, Dialog, EmptyState, ErrorState, FileTypeIcon, Input, LoadingState } from '@/components/ui/Primitives'
import { useOrganizeJob } from '@/hooks/useOrganizeJob'
import { useToast } from '@/hooks/useToast'
import { api } from '@/lib/api'
import { confidencePercent, invalidateOrganizeQueries, ORGANIZE_STATUS_LABELS, parseLabelList, PENDING_INBOX_PARAMS } from '@/lib/organize'
import type { AssetSummary, InboxBatchPreviewItem, OrganizeAccept } from '@/types/api'
import { formatBytes, formatDateTime } from '@/lib/format'

type InboxAction =
  | { kind: 'batch' }
  | { kind: 'analyze' | 'ignore'; id: string }
  | { kind: 'accept'; id: string; payload?: OrganizeAccept }

export function InboxPage() {
  const [viewMode, setViewMode] = useState<'review' | 'unified'>('review')
  const [includeFailed, setIncludeFailed] = useState(false)
  const [page, setPage] = useState(1)
  const [editing, setEditing] = useState<AssetSummary | null>(null)
  const [jobId, setJobId] = useState<string | null>(null)
  const [channelFilter, setChannelFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [batchPreview, setBatchPreview] = useState<{
    action: 'confirm' | 'reject'
    items: InboxBatchPreviewItem[]
  } | null>(null)
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const params = { ...PENDING_INBOX_PARAMS, page, include_failed: includeFailed }
  const inboxQuery = useQuery({
    queryKey: ['organize-inbox', params],
    queryFn: () => api.organize.inbox(params),
    refetchInterval: 5_000,
    enabled: viewMode === 'review',
  })
  const unifiedQuery = useQuery({
    queryKey: ['unified-inbox', channelFilter, statusFilter],
    queryFn: () =>
      api.unifiedInbox.list({
        channel: channelFilter || undefined,
        status: statusFilter || undefined,
        limit: 50,
      }),
    refetchInterval: 5_000,
    enabled: viewMode === 'unified',
  })
  const retryUnified = useMutation({
    mutationFn: (itemId: string) => api.unifiedInbox.retry(itemId),
    onSuccess: () => {
      toast('已重试该收件项', 'success')
      void queryClient.invalidateQueries({ queryKey: ['unified-inbox'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '重试失败', 'error'),
  })
  const previewBatch = useMutation({
    mutationFn: ({ ids, action: act }: { ids: string[]; action: 'confirm' | 'reject' }) =>
      api.unifiedInbox.batchPreview(ids, act).then((res) => ({ action: act, items: res.items })),
    onSuccess: (res) => setBatchPreview(res),
    onError: (err) => toast(err instanceof Error ? err.message : '获取批量预览失败', 'error'),
  })
  const applyBatch = useMutation({
    mutationFn: ({ ids, action: act }: { ids: string[]; action: 'confirm' | 'reject' }) =>
      api.unifiedInbox.batchApply(ids, act),
    onSuccess: (res) => {
      setBatchPreview(null)
      setSelectedIds([])
      toast(`批量处理完成：成功 ${res.applied} 项${res.failed ? `，失败 ${res.failed} 项` : ''}`, 'success')
      void queryClient.invalidateQueries({ queryKey: ['unified-inbox'] })
      invalidateOrganizeQueries(queryClient)
    },
    onError: (err) => toast(err instanceof Error ? err.message : '批量执行失败', 'error'),
  })
  const action = useMutation({
    mutationFn: async (request: InboxAction) => {
      switch (request.kind) {
        case 'batch': return (await api.organize.batchAnalyze()).id
        case 'analyze': return (await api.organize.analyze(request.id)).id
        case 'accept':
          await api.organize.accept(request.id, request.payload)
          break
        case 'ignore':
          await api.organize.ignore(request.id)
          break
      }
      return null
    },
    onSuccess: (queuedJob, request) => {
      if (queuedJob) setJobId(queuedJob)
      if (request.kind === 'accept') setEditing(null)
      if ((request.kind === 'accept' || request.kind === 'ignore') && inboxQuery.data?.items.length === 1 && page > 1) {
        setPage(page - 1)
      }
      invalidateOrganizeQueries(queryClient, 'id' in request ? request.id : undefined)
      toast(queuedJob ? '已提交分析任务' : request.kind === 'accept' ? '已归档' : '已留在收件箱', 'success')
    },
    onError: (error) => toast(error instanceof Error ? error.message : '操作失败', 'error'),
  })
  const analyzing = useOrganizeJob(jobId)
  const data = inboxQuery.data
  const totalPages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1

  return (
    <div className="max-w-5xl mx-auto px-5 py-5 space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <h1 className="text-[17px] font-semibold tracking-tight">智能收件箱</h1>
          <div className="inline-flex rounded-md border overflow-hidden text-[12px]">
            <button
              type="button"
              onClick={() => setViewMode('review')}
              className={`px-2.5 py-1 transition-colors ${
                viewMode === 'review'
                  ? 'bg-[var(--bg-selected)] text-[var(--text-primary)] font-medium'
                  : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'
              }`}
            >
              待审核整理
            </button>
            <button
              type="button"
              onClick={() => setViewMode('unified')}
              className={`px-2.5 py-1 border-l transition-colors ${
                viewMode === 'unified'
                  ? 'bg-[var(--bg-selected)] text-[var(--text-primary)] font-medium'
                  : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'
              }`}
            >
              全渠道台账
            </button>
          </div>
        </div>
        {viewMode === 'review' ? (
          <div className="flex flex-wrap items-center gap-3">
            <label className="inline-flex items-center gap-1.5 text-[12px] text-[var(--text-secondary)]">
              <input
                type="checkbox"
                checked={includeFailed}
                onChange={(event) => {
                  setIncludeFailed(event.target.checked)
                  setPage(1)
                }}
                className="accent-[var(--accent)]"
              />
              包含分析失败
            </label>
            <Button size="sm" variant="primary" disabled={action.isPending} onClick={() => action.mutate({ kind: 'batch' })}>
              <RefreshCw size={13} />
              批量分析收件箱
            </Button>
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-2 text-[12px]">
            <select
              aria-label="来源渠道"
              value={channelFilter}
              onChange={(e) => setChannelFilter(e.target.value)}
              className="h-7 px-2 rounded border text-[12px]"
              style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
            >
              <option value="">全部渠道</option>
              <option value="feishu_file">飞书文件</option>
              <option value="feishu_image">飞书图片</option>
              <option value="feishu_note">飞书备忘</option>
              <option value="web_upload">Web 上传</option>
              <option value="local_watch">本地监听</option>
            </select>
            <select
              aria-label="处理状态"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="h-7 px-2 rounded border text-[12px]"
              style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
            >
              <option value="">全部状态</option>
              <option value="RECEIVED">已接收</option>
              <option value="PROCESSING">处理中</option>
              <option value="PENDING_REVIEW">待确认</option>
              <option value="ARCHIVED">已归档</option>
              <option value="FAILED">失败</option>
            </select>
            {selectedIds.length > 0 && (
              <Button
                size="sm"
                variant="primary"
                disabled={previewBatch.isPending}
                onClick={() => previewBatch.mutate({ ids: selectedIds, action: 'confirm' })}
              >
                预览批量确认 ({selectedIds.length})
              </Button>
            )}
          </div>
        )}
      </header>

      {viewMode === 'unified' ? (
        unifiedQuery.isPending ? (
          <LoadingState label="正在读取统一收件台账…" />
        ) : unifiedQuery.isError ? (
          <ErrorState title="无法加载统一收件台账" message={unifiedQuery.error.message} onRetry={() => void unifiedQuery.refetch()} />
        ) : unifiedQuery.data?.items.length ? (
          <ul className="divide-y rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)]">
            {unifiedQuery.data.items.map((item) => (
              <li key={item.item_id} className="px-4 py-2.5 flex items-center justify-between gap-3 text-[12px]">
                <div className="flex items-start gap-2.5 min-w-0">
                  <input
                    type="checkbox"
                    checked={selectedIds.includes(item.item_id)}
                    onChange={(e) =>
                      setSelectedIds((prev) =>
                        e.target.checked ? [...prev, item.item_id] : prev.filter((id) => id !== item.item_id),
                      )
                    }
                    className="mt-1 accent-[var(--accent)]"
                  />
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-medium truncate">{item.filename}</span>
                      <Badge tone="neutral">{item.channel}</Badge>
                      <Badge
                        tone={
                          item.status === 'ARCHIVED'
                            ? 'success'
                            : item.status === 'FAILED'
                              ? 'danger'
                              : item.status === 'PENDING_REVIEW'
                                ? 'warning'
                                : 'neutral'
                        }
                      >
                        {item.status}
                      </Badge>
                      {item.duplicate_of_asset_id && <Badge tone="warning">内容重复</Badge>}
                    </div>
                    <div className="text-[11px] text-[var(--text-muted)] flex flex-wrap gap-2.5">
                      <span>{formatBytes(item.size_bytes)}</span>
                      <span>{formatDateTime(item.created_at)}</span>
                      {item.ocr_status && <span>OCR: {item.ocr_status}</span>}
                      {item.suggested_folder && <span>建议目录: {item.suggested_folder}</span>}
                      {item.failure_reason && <span className="text-[var(--danger)]">{item.failure_reason}</span>}
                    </div>
                  </div>
                </div>
                {item.status === 'FAILED' && (
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={retryUnified.isPending}
                    onClick={() => retryUnified.mutate(item.item_id)}
                  >
                    重试
                  </Button>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <EmptyState title="暂无符合条件的收件记录" />
        )
      ) : (
        <>

      {analyzing && <p role="status" className="text-[12px] text-[var(--text-muted)]">正在处理分析任务…</p>}
      {inboxQuery.isPending ? (
        <LoadingState label="正在读取待审核文件…" />
      ) : inboxQuery.isError ? (
        <ErrorState title="无法加载智能收件箱" message={inboxQuery.error.message} onRetry={() => void inboxQuery.refetch()} />
      ) : data?.items.length ? (
        <ul className="divide-y rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)]">
          {data.items.map((asset) => (
            <InboxRow
              key={asset.id}
              asset={asset}
              disabled={action.isPending}
              onEdit={() => setEditing(asset)}
              onAction={(kind) => action.mutate({ kind, id: asset.id })}
            />
          ))}
        </ul>
      ) : (
        <EmptyState title={includeFailed ? '暂无待审核或分析失败的文件' : '暂无待审核文件'} />
      )}

      {data && (page > 1 || totalPages > 1) && (
        <div className="flex items-center justify-between gap-2">
          <Button size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>上一页</Button>
          <span className="text-[12px] text-[var(--text-muted)]">第 {page} 页 · 共 {data.total} 个文件</span>
          <Button size="sm" disabled={page >= totalPages} onClick={() => setPage(page + 1)}>下一页</Button>
        </div>
      )}

      {editing && (
        <ArchiveDialog
          key={editing.id}
          asset={editing}
          pending={action.isPending}
          onClose={() => setEditing(null)}
          onSubmit={(payload) => action.mutate({ kind: 'accept', id: editing.id, payload })}
        />
      )}
        </>
      )}

      {batchPreview && (
        <Dialog open title="批量操作影响预览" onClose={() => setBatchPreview(null)}>
          <div className="space-y-3 text-[12px]">
            <p className="text-[var(--text-muted)]">
              请核对以下 {batchPreview.items.length} 个文件的目标位置与冲突检查后再确认执行：
            </p>
            <ul className="max-h-60 overflow-y-auto divide-y border rounded-md" style={{ borderColor: 'var(--border-subtle)' }}>
              {batchPreview.items.map((row) => (
                <li key={row.item_id} className="px-3 py-2 space-y-0.5">
                  <div className="font-medium truncate">{row.filename}</div>
                  <div className="text-[11px] text-[var(--text-muted)] font-mono truncate">
                    {row.source_path ?? '—'} → {row.target_path ?? '—'}
                  </div>
                  {row.conflict && <div className="text-[11px] text-[var(--danger)]">冲突：{row.conflict}</div>}
                </li>
              ))}
            </ul>
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={() => setBatchPreview(null)}>
                取消
              </Button>
              <Button
                variant="primary"
                disabled={applyBatch.isPending}
                onClick={() => applyBatch.mutate({ ids: selectedIds, action: batchPreview.action })}
              >
                确认执行
              </Button>
            </div>
          </div>
        </Dialog>
      )}
    </div>
  )
}

function InboxRow({ asset, disabled, onEdit, onAction }: {
  asset: AssetSummary
  disabled: boolean
  onEdit: () => void
  onAction: (action: 'accept' | 'analyze' | 'ignore') => void
}) {
  return (
    <li className="flex flex-col gap-3 px-3 py-3 sm:px-4 lg:flex-row lg:items-center lg:justify-between">
      <div className="min-w-0 flex-1 space-y-1.5">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <FileTypeIcon category={asset.category} extension={asset.extension} className="h-4 w-4 shrink-0" />
          <Link to={`/assets/${asset.id}`} className="min-w-0 truncate text-[13px] font-medium hover:text-[var(--accent)]">
            {asset.filename}
          </Link>
          {asset.organize_confidence !== null && (
            <Badge tone="accent">置信度 {confidencePercent(asset.organize_confidence)}</Badge>
          )}
          {asset.organize_status === 'failed' && <Badge tone="danger">{ORGANIZE_STATUS_LABELS.failed}</Badge>}
        </div>
        {asset.suggested_folder && (
          <div className="flex min-w-0 items-center gap-1.5 text-[12px] text-[var(--text-secondary)]">
            <Folder size={13} className="shrink-0" />
            <span className="truncate" title={asset.suggested_folder}>{asset.suggested_folder}</span>
          </div>
        )}
        {asset.suggested_summary && (
          <p title={asset.suggested_summary} className="truncate text-[12px] text-[var(--text-secondary)]">{asset.suggested_summary}</p>
        )}
        {!!asset.suggested_tags.length && (
          <div className="flex shrink-0 flex-wrap items-center gap-1.5">
            {asset.suggested_tags.map((tag) => <Badge key={tag}>AI · {tag}</Badge>)}
          </div>
        )}
        {asset.organize_reason && <p className="whitespace-pre-wrap break-words text-[11.5px] text-[var(--text-muted)]">{asset.organize_reason}</p>}
        {asset.organize_error && <p className="break-words text-[11.5px] text-[var(--danger)]">{asset.organize_error}</p>}
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-1.5">
        <Button size="sm" variant="ghost" disabled={disabled} onClick={() => onAction('analyze')}>重新分析</Button>
        <Button size="sm" variant="ghost" disabled={disabled} onClick={() => onAction('ignore')}>留在收件箱</Button>
        <Button size="sm" disabled={disabled} onClick={onEdit}>修改后归档</Button>
        <Button size="sm" variant="primary" disabled={disabled || !asset.suggested_folder} onClick={() => onAction('accept')}>
          <Check size={13} /> 一键采纳
        </Button>
      </div>
    </li>
  )
}

function ArchiveDialog({ asset, pending, onClose, onSubmit }: {
  asset: AssetSummary
  pending: boolean
  onClose: () => void
  onSubmit: (payload: OrganizeAccept) => void
}) {
  const [folder, setFolder] = useState(asset.suggested_folder ?? '')
  const [tags, setTags] = useState(asset.suggested_tags.join('，'))
  const [summary, setSummary] = useState(asset.suggested_summary ?? '')
  const parsedTags = parseLabelList(tags)
  const validTags = parsedTags.length <= 50 && parsedTags.every((tag) => tag.length <= 24)

  return (
    <Dialog open title="修改后归档" onClose={() => !pending && onClose()}>
      <form
        className="space-y-3 text-[12px]"
        onKeyDown={(event) => {
          if (event.key === 'Escape' && !pending) onClose()
        }}
        onSubmit={(event) => {
          event.preventDefault()
          if (folder.trim() && validTags) onSubmit({ target_folder: folder.trim(), tags: parsedTags, summary: summary.trim() })
        }}
      >
        <p className="truncate text-[var(--text-muted)]" title={asset.filename}>{asset.filename}</p>
        <label className="block space-y-1">
          <span>目标目录</span>
          <Input autoFocus required maxLength={240} placeholder="例如 Documents/项目" value={folder} onChange={(event) => setFolder(event.target.value)} />
        </label>
        <label className="block space-y-1">
          <span>标签（用逗号分隔）</span>
          <Input value={tags} aria-invalid={!validTags} onChange={(event) => setTags(event.target.value)} />
        </label>
        {!validTags && <p role="alert" className="text-[var(--danger)]">最多 50 个标签，每个标签最多 24 字。</p>}
        <label className="block space-y-1">
          <span>摘要</span>
          <Input maxLength={120} value={summary} onChange={(event) => setSummary(event.target.value)} />
        </label>
        <div className="flex justify-end gap-2 pt-1">
          <Button variant="ghost" disabled={pending} onClick={onClose}>取消</Button>
          <Button type="submit" variant="primary" disabled={pending || !folder.trim() || !validTags}>
            {pending ? '正在归档…' : '确认归档'}
          </Button>
        </div>
      </form>
    </Dialog>
  )
}
