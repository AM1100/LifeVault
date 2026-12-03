import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, Folder, RefreshCw } from 'lucide-react'
import { Badge, Button, Dialog, EmptyState, ErrorState, FileTypeIcon, Input, LoadingState } from '@/components/ui/Primitives'
import { useOrganizeJob } from '@/hooks/useOrganizeJob'
import { useToast } from '@/hooks/useToast'
import { api } from '@/lib/api'
import { confidencePercent, invalidateOrganizeQueries, ORGANIZE_STATUS_LABELS, parseLabelList, PENDING_INBOX_PARAMS } from '@/lib/organize'
import type { AssetSummary, OrganizeAccept } from '@/types/api'

type InboxAction =
  | { kind: 'batch' }
  | { kind: 'analyze' | 'ignore'; id: string }
  | { kind: 'accept'; id: string; payload?: OrganizeAccept }

export function InboxPage() {
  const [includeFailed, setIncludeFailed] = useState(false)
  const [page, setPage] = useState(1)
  const [editing, setEditing] = useState<AssetSummary | null>(null)
  const [jobId, setJobId] = useState<string | null>(null)
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const params = { ...PENDING_INBOX_PARAMS, page, include_failed: includeFailed }
  const inboxQuery = useQuery({
    queryKey: ['organize-inbox', params],
    queryFn: () => api.organize.inbox(params),
    refetchInterval: 5_000,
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
        <h1 className="text-[17px] font-semibold tracking-tight">智能收件箱</h1>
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
      </header>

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
