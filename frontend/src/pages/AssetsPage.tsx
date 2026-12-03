import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { LayoutList, LayoutGrid, Download, Tag as TagIcon, ArrowUpDown, Upload, Trash2, Folder, X } from 'lucide-react'
import { api } from '@/lib/api'
import { CATEGORY_LABELS, formatBytes, formatCompactDate } from '@/lib/format'
import { ORGANIZE_STATUS_LABELS } from '@/lib/organize'
import type { AssetCategory, OrganizeStatus } from '@/types/api'
import { useToast } from '@/hooks/useToast'
import {
  Button,
  Dialog,
  EmptyState,
  ErrorState,
  FileTypeIcon,
  IconButton,
  LoadingState,
  TagPill,
} from '@/components/ui/Primitives'
import { UploadDialog } from '@/components/ui/UploadDialog'

const CATEGORIES: Array<{ value: AssetCategory | ''; label: string }> = [
  { value: '', label: '全部' },
  { value: 'documents', label: '文档' },
  { value: 'images', label: '图片' },
  { value: 'notes', label: '笔记' },
  { value: 'code', label: '代码' },
  { value: 'other', label: '其他' },
]

export function AssetsPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [viewMode, setViewMode] = useState<'list' | 'grid'>('list')
  const [uploadOpen, setUploadOpen] = useState(false)
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [batchTagId, setBatchTagId] = useState('')
  const [pendingDeleteIds, setPendingDeleteIds] = useState<string[] | null>(null)
  const queryClient = useQueryClient()
  const { toast } = useToast()

  const category = (searchParams.get('category') ?? '') as AssetCategory | ''
  const tagIds = searchParams.get('tag_ids') ?? ''
  const sourceId = searchParams.get('source_id') ?? undefined
  const directory = searchParams.get('directory') ?? undefined
  const directoryPrefix = searchParams.get('directory_prefix') ?? undefined
  const statusFilter = searchParams.get('organize_status')
  const organizeStatus = statusFilter && Object.hasOwn(ORGANIZE_STATUS_LABELS, statusFilter)
    ? statusFilter as OrganizeStatus
    : undefined
  const activeFolder = directoryPrefix || directory
  const sortBy = (searchParams.get('sort_by') ?? 'modified_at') as 'name' | 'modified_at' | 'size_bytes'
  const sortOrder = (searchParams.get('sort_order') ?? 'desc') as 'asc' | 'desc'
  const page = Math.max(1, Number(searchParams.get('page') ?? '1') || 1)

  const assetsQuery = useQuery({
    queryKey: ['assets', category, tagIds, sortBy, sortOrder, page, sourceId, directory, directoryPrefix, organizeStatus],
    queryFn: () =>
      api.assets.list({
        category: category || undefined,
        tag_ids: tagIds || undefined,
        source_id: sourceId,
        directory,
        directory_prefix: directoryPrefix,
        organize_status: organizeStatus,
        sort_by: sortBy,
        sort_order: sortOrder,
        page,
        page_size: 30,
      }),
  })

  const foldersQuery = useQuery({
    queryKey: ['folders-tree'],
    queryFn: api.folders.tree,
    enabled: Boolean(sourceId),
  })
  const source = foldersQuery.data?.items.find((item) => item.source_id === sourceId)

  useEffect(() => {
    setSelectedIds([])
    setPendingDeleteIds(null)
  }, [searchParams])

  const tagsQuery = useQuery({
    queryKey: ['tags'],
    queryFn: () => api.tags.list(),
  })

  const batchTagMutation = useMutation({
    mutationFn: ({ action }: { action: 'add' | 'remove' }) =>
      api.assets.batchTags(selectedIds, batchTagId, action),
    onSuccess: () => {
      toast('批量标签操作已完成', 'success')
      setSelectedIds([])
      void queryClient.invalidateQueries({ queryKey: ['assets'] })
      void queryClient.invalidateQueries({ queryKey: ['tags'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '操作失败', 'error'),
  })

  const deleteMutation = useMutation({
    mutationFn: async (ids: string[]) => {
      if (ids.length === 1) {
        await api.assets.remove(ids[0])
      } else {
        await api.assets.batchDelete(ids)
      }
    },
    onSuccess: () => {
      toast('已删除选中的上传文件并清理索引', 'success')
      setPendingDeleteIds(null)
      setSelectedIds([])
      void queryClient.invalidateQueries({ queryKey: ['assets'] })
      void queryClient.invalidateQueries({ queryKey: ['stats'] })
      void queryClient.invalidateQueries({ queryKey: ['tags'] })
      void queryClient.invalidateQueries({ queryKey: ['folders-tree'] })
      void queryClient.invalidateQueries({ queryKey: ['organize-inbox'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '删除失败', 'error'),
  })

  const updateParam = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(searchParams)
    for (const [k, v] of Object.entries(patch)) {
      if (!v) next.delete(k)
      else next.set(k, v)
    }
    setSearchParams(next)
  }

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))
  }

  const items = assetsQuery.data?.items ?? []
  const allSelectedDeletable =
    selectedIds.length > 0 &&
    selectedIds.every((id) => items.find((item) => item.id === id)?.deletable === true)

  return (
    <div className="max-w-6xl mx-auto px-5 py-5 space-y-4">
      {/* Header + Controls */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[17px] font-semibold tracking-tight">资产库</h1>
          <p className="text-[12px] text-[var(--text-muted)]">
            共 {assetsQuery.data?.total ?? 0} 个已索引文件
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button size="sm" variant="primary" onClick={() => setUploadOpen(true)}>
            <Upload className="w-3.5 h-3.5" />
            上传文件
          </Button>
          <select
            aria-label="排序字段"
            value={sortBy}
            onChange={(e) => updateParam({ sort_by: e.target.value, page: '1' })}
            className="h-8 rounded-md border px-2 text-[12px] outline-none"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
          >
            <option value="modified_at">修改时间</option>
            <option value="name">文件名</option>
            <option value="size_bytes">文件大小</option>
          </select>

          <IconButton
            onClick={() => updateParam({ sort_order: sortOrder === 'asc' ? 'desc' : 'asc' })}
            title={sortOrder === 'asc' ? '升序' : '降序'}
            aria-label="切换排序方向"
          >
            <ArrowUpDown className="w-3.5 h-3.5" />
          </IconButton>

          <div
            className="inline-flex rounded-md border p-0.5"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-strong)' }}
          >
            <button
              type="button"
              onClick={() => setViewMode('list')}
              aria-label="列表视图"
              className={`px-2 h-6 rounded text-[12px] inline-flex items-center ${viewMode === 'list' ? 'bg-[var(--bg-surface-active)] text-[var(--text-primary)]' : 'text-[var(--text-muted)]'}`}
            >
              <LayoutList className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setViewMode('grid')}
              aria-label="网格视图"
              className={`px-2 h-6 rounded text-[12px] inline-flex items-center ${viewMode === 'grid' ? 'bg-[var(--bg-surface-active)] text-[var(--text-primary)]' : 'text-[var(--text-muted)]'}`}
            >
              <LayoutGrid className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>

      {(sourceId || activeFolder || organizeStatus) && (
        <div className="flex flex-wrap items-center gap-1.5">
          {(sourceId || activeFolder) && (
            <div className="inline-flex max-w-full items-center gap-1.5 rounded border px-2 text-[12px] text-[var(--text-secondary)]">
              <Folder size={13} className="shrink-0" />
              {source && <span className="shrink-0">{source.name}</span>}
              {activeFolder && <span title={activeFolder} className="min-w-0 truncate">{source ? ' / ' : ''}{activeFolder.split('/').join(' / ')}</span>}
              {!source && !activeFolder && <span>数据源筛选</span>}
              <IconButton
                aria-label="清除目录筛选"
                className="shrink-0"
                onClick={() => updateParam({ source_id: null, directory: null, directory_prefix: null, page: null })}
              >
                <X size={13} />
              </IconButton>
            </div>
          )}
          {organizeStatus && (
            <Button size="sm" onClick={() => updateParam({ organize_status: null, page: null })} aria-label="清除整理状态筛选">
              {ORGANIZE_STATUS_LABELS[organizeStatus]} <X size={13} />
            </Button>
          )}
        </div>
      )}

      {/* Category & Tag Filters */}
      <div className="flex flex-wrap items-center gap-1.5">
        {CATEGORIES.map((c) => (
          <button
            key={c.value || 'all'}
            type="button"
            onClick={() => updateParam({ category: c.value || null, page: '1' })}
            className="px-2.5 h-7 rounded-md text-[12px] border transition-colors"
            style={{
              background: category === c.value ? 'var(--accent-subtle)' : 'var(--bg-surface)',
              borderColor: category === c.value ? 'var(--accent)' : 'var(--border-subtle)',
              color: category === c.value ? 'var(--accent)' : 'var(--text-secondary)',
            }}
          >
            {c.label}
          </button>
        ))}
        {(tagsQuery.data ?? []).map((t) => {
          const active = tagIds === t.id
          return (
            <TagPill
              key={t.id}
              name={t.name}
              color={t.color}
              active={active}
              onClick={() => updateParam({ tag_ids: active ? null : t.id, page: '1' })}
            />
          )
        })}
      </div>

      {/* Batch Toolbar */}
      {selectedIds.length > 0 && (
        <div
          className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-md border text-[12.5px]"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--accent)' }}
        >
          <span>已选择 {selectedIds.length} 项</span>
          <div className="flex items-center gap-2">
            <select
              aria-label="选择批量标签"
              value={batchTagId}
              onChange={(e) => setBatchTagId(e.target.value)}
              className="h-7 rounded border px-2 text-[12px]"
              style={{ background: 'var(--bg-canvas)', borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
            >
              <option value="">选择标签…</option>
              {(tagsQuery.data ?? []).map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
            <Button
              size="sm"
              variant="primary"
              disabled={!batchTagId || batchTagMutation.isPending}
              onClick={() => batchTagMutation.mutate({ action: 'add' })}
            >
              <TagIcon className="w-3 h-3" /> 添加标签
            </Button>
            <Button
              size="sm"
              disabled={!batchTagId || batchTagMutation.isPending}
              onClick={() => batchTagMutation.mutate({ action: 'remove' })}
            >
              移除标签
            </Button>
            {allSelectedDeletable && (
              <Button
                size="sm"
                variant="danger"
                onClick={() => setPendingDeleteIds(selectedIds)}
              >
                <Trash2 className="w-3 h-3" /> 批量删除
              </Button>
            )}
            <Button size="sm" variant="ghost" onClick={() => setSelectedIds([])}>
              取消选择
            </Button>
          </div>
        </div>
      )}

      {/* Asset List or Grid */}
      {assetsQuery.isLoading ? (
        <LoadingState label="正在加载资产列表…" />
      ) : assetsQuery.isError ? (
        <ErrorState
          title="无法加载资产列表"
          message={assetsQuery.error instanceof Error ? assetsQuery.error.message : undefined}
          onRetry={() => void assetsQuery.refetch()}
        />
      ) : items.length === 0 ? (
        <EmptyState
          title="当前筛选条件下没有资产"
          description="请尝试清除筛选条件，或在设置中添加数据源并执行扫描。"
        />
      ) : viewMode === 'list' ? (
        <div
          className="rounded-lg border overflow-x-auto"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b text-[11.5px] text-[var(--text-muted)]">
                <th className="w-9 px-3 py-2">
                  <input
                    type="checkbox"
                    aria-label="全选当前页"
                    checked={items.length > 0 && selectedIds.length === items.length}
                    onChange={(e) => setSelectedIds(e.target.checked ? items.map((i) => i.id) : [])}
                  />
                </th>
                <th className="py-2 pr-3 font-medium">文件名</th>
                <th className="py-2 pr-3 font-medium hidden sm:table-cell">目录</th>
                <th className="py-2 pr-3 font-medium hidden md:table-cell">标签</th>
                <th className="py-2 pr-3 font-medium w-24">大小</th>
                <th className="py-2 pr-3 font-medium w-28 hidden sm:table-cell">修改时间</th>
                <th className="py-2 pr-3 font-medium w-14 text-right">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {items.map((asset) => (
                <tr key={asset.id} className="hover:bg-[var(--bg-surface-hover)] transition-colors">
                  <td className="px-3 py-2">
                    <input
                      type="checkbox"
                      aria-label={`选择 ${asset.filename}`}
                      checked={selectedIds.includes(asset.id)}
                      onChange={() => toggleSelect(asset.id)}
                    />
                  </td>
                  <td className="py-2 pr-3 max-w-[260px]">
                    <Link to={`/assets/${asset.id}`} className="flex items-center gap-2 min-w-0">
                      <FileTypeIcon category={asset.category} extension={asset.extension} className="w-4 h-4 shrink-0" />
                      <span className="min-w-0">
                        <span className="block truncate font-medium text-[13px] hover:text-[var(--accent)]">{asset.filename}</span>
                        {asset.summary && <span className="block truncate text-[11.5px] text-[var(--text-muted)]" title={asset.summary}>{asset.summary}</span>}
                      </span>
                    </Link>
                  </td>
                  <td className="py-2 pr-3 text-[12px] text-[var(--text-muted)] font-mono truncate max-w-[180px] hidden sm:table-cell">
                    {asset.directory || '/'}
                  </td>
                  <td className="py-2 pr-3 hidden md:table-cell">
                    <div className="flex flex-wrap gap-1">
                      {asset.tags.map((t) => (
                        <TagPill key={t.id} name={t.name} color={t.color} source={t.source} />
                      ))}
                    </div>
                  </td>
                  <td className="py-2 pr-3 text-[12px] text-[var(--text-secondary)] font-mono">
                    {formatBytes(asset.size_bytes)}
                  </td>
                  <td className="py-2 pr-3 text-[12px] text-[var(--text-muted)] hidden sm:table-cell">
                    {formatCompactDate(asset.modified_at)}
                  </td>
                  <td className="py-2 pr-3 text-right">
                    <div className="inline-flex items-center justify-end gap-0.5">
                      <a
                        href={api.assets.downloadUrl(asset.id)}
                        title="下载原文件"
                        className="inline-flex items-center justify-center w-7 h-7 rounded-md text-[var(--text-secondary)] hover:bg-[var(--bg-surface-active)] hover:text-[var(--text-primary)]"
                      >
                        <Download className="w-3.5 h-3.5" />
                      </a>
                      {asset.deletable && (
                        <IconButton
                          title="删除上传文件"
                          aria-label={`删除 ${asset.filename}`}
                          onClick={() => setPendingDeleteIds([asset.id])}
                        >
                          <Trash2 className="w-3.5 h-3.5" style={{ color: 'var(--danger)' }} />
                        </IconButton>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-3">
          {items.map((asset) => (
            <Link
              key={asset.id}
              to={`/assets/${asset.id}`}
              className="rounded-lg border overflow-hidden hover:border-[var(--border-strong)] transition-colors flex flex-col"
              style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
            >
              <div
                className="h-32 flex items-center justify-center overflow-hidden"
                style={{ background: 'var(--bg-sidebar)' }}
              >
                {asset.has_thumbnail ? (
                  <img
                    src={api.assets.thumbnailUrl(asset.id)}
                    alt={asset.filename}
                    loading="lazy"
                    className="w-full h-full object-cover"
                  />
                ) : (
                  <FileTypeIcon category={asset.category} extension={asset.extension} className="w-8 h-8" />
                )}
              </div>
              <div className="p-2.5">
                <div className="text-[12.5px] font-medium truncate">{asset.filename}</div>
                {asset.summary && <div className="truncate text-[11.5px] text-[var(--text-muted)]" title={asset.summary}>{asset.summary}</div>}
                {asset.tags.length > 0 && (
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    {asset.tags.map((tag) => <TagPill key={tag.id} name={tag.name} color={tag.color} source={tag.source} />)}
                  </div>
                )}
                <div className="text-[11px] text-[var(--text-muted)] mt-0.5 flex justify-between">
                  <span>{CATEGORY_LABELS[asset.category]}</span>
                  <span>{formatBytes(asset.size_bytes)}</span>
                </div>
              </div>
            </Link>
          ))}
        </div>
      )}

      {/* Pagination */}
      {assetsQuery.data && assetsQuery.data.total > assetsQuery.data.page_size && (
        <div className="flex items-center justify-between pt-1">
          <Button size="sm" disabled={page <= 1} onClick={() => updateParam({ page: String(page - 1) })}>
            上一页
          </Button>
          <span className="text-[12px] text-[var(--text-muted)]">
            第 {page} 页 / 共 {Math.ceil(assetsQuery.data.total / assetsQuery.data.page_size)} 页
          </span>
          <Button
            size="sm"
            disabled={page * assetsQuery.data.page_size >= assetsQuery.data.total}
            onClick={() => updateParam({ page: String(page + 1) })}
          >
            下一页
          </Button>
        </div>
      )}
      <UploadDialog open={uploadOpen} onClose={() => setUploadOpen(false)} />
      <Dialog
        open={Boolean(pendingDeleteIds && pendingDeleteIds.length > 0)}
        title="确认删除上传文件"
        onClose={() => setPendingDeleteIds(null)}
      >
        <div className="space-y-4">
          <p className="text-[13px] text-[var(--text-secondary)] leading-relaxed">
            即将永久删除 <strong className="text-[var(--text-primary)]">{pendingDeleteIds?.length ?? 0}</strong> 个上传收件箱文件，并同步清除数据库记录、全文索引与缩略图缓存。只读源老文件不受影响，此操作不可撤销。
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setPendingDeleteIds(null)} disabled={deleteMutation.isPending}>
              取消
            </Button>
            <Button
              variant="danger"
              disabled={deleteMutation.isPending}
              onClick={() => pendingDeleteIds && deleteMutation.mutate(pendingDeleteIds)}
            >
              <Trash2 className="w-3.5 h-3.5" />
              {deleteMutation.isPending ? '正在删除…' : '确认删除'}
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  )
}
