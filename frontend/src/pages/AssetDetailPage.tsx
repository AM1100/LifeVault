import { useMemo, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { ArrowLeft, Download, Plus, FileWarning, ExternalLink, Trash2 } from 'lucide-react'
import { api } from '@/lib/api'
import { CATEGORY_LABELS, formatBytes, formatDateTime } from '@/lib/format'
import { AssetOrganizePanel } from '@/components/ui/AssetOrganizePanel'
import { useToast } from '@/hooks/useToast'
import {
  Badge,
  Button,
  Dialog,
  ErrorState,
  FileTypeIcon,
  LoadingState,
  TagPill,
} from '@/components/ui/Primitives'

export function AssetDetailPage() {
  const { assetId = '' } = useParams()
  const [searchParams] = useSearchParams()
  const matchedPage = searchParams.get('page')
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const [selectedTagToAdd, setSelectedTagToAdd] = useState('')
  const [deleteOpen, setDeleteOpen] = useState(false)

  const assetQuery = useQuery({
    queryKey: ['asset', assetId],
    queryFn: () => api.assets.get(assetId),
    enabled: Boolean(assetId),
  })

  const contentQuery = useQuery({
    queryKey: ['asset-content', assetId],
    queryFn: () => api.assets.content(assetId),
    enabled: Boolean(assetId) && assetQuery.data?.category !== 'images',
  })

  const tagsQuery = useQuery({
    queryKey: ['tags'],
    queryFn: () => api.tags.list(),
  })

  const setTagsMutation = useMutation({
    mutationFn: (tagIds: string[]) => api.assets.setTags(assetId, tagIds),
    onSuccess: () => {
      toast('标签已更新', 'success')
      void queryClient.invalidateQueries({ queryKey: ['asset', assetId] })
      void queryClient.invalidateQueries({ queryKey: ['assets'] })
      void queryClient.invalidateQueries({ queryKey: ['tags'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '更新标签失败', 'error'),
  })

  const deleteMutation = useMutation({
    mutationFn: () => api.assets.remove(assetId),
    onSuccess: () => {
      toast('文件已删除并同步清理索引', 'success')
      setDeleteOpen(false)
      void queryClient.invalidateQueries({ queryKey: ['assets'] })
      void queryClient.invalidateQueries({ queryKey: ['stats'] })
      void queryClient.invalidateQueries({ queryKey: ['tags'] })
      void queryClient.invalidateQueries({ queryKey: ['folders-tree'] })
      void queryClient.invalidateQueries({ queryKey: ['organize-inbox'] })
      navigate('/assets', { replace: true })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '删除失败', 'error'),
  })

  const asset = assetQuery.data
  const ext = (asset?.extension ?? '').toLowerCase()

  const availableTags = useMemo(() => {
    const existing = new Set((asset?.tags ?? []).map((t) => t.id))
    return (tagsQuery.data ?? []).filter((t) => !existing.has(t.id))
  }, [asset?.tags, tagsQuery.data])

  if (assetQuery.isLoading) return <LoadingState label="正在加载资产详情…" />
  if (assetQuery.isError || !asset) {
    return (
      <ErrorState
        title="无法加载资产"
        message={assetQuery.error instanceof Error ? assetQuery.error.message : '资产不存在或无访问权限'}
        onRetry={() => void assetQuery.refetch()}
      />
    )
  }

  const isImage = asset.category === 'images' || ['.jpg', '.jpeg', '.png', '.webp'].includes(ext)
  const isPdf = ext === '.pdf' || asset.mime_type === 'application/pdf'
  const isMarkdown = ext === '.md' || ext === '.markdown'
  const isCode = ['.py', '.c', '.cpp', '.h', '.hpp', '.js', '.ts', '.tsx', '.jsx', '.json'].includes(ext)

  const pdfSrc = matchedPage
    ? `${api.assets.previewUrl(asset.id)}#page=${encodeURIComponent(matchedPage)}`
    : api.assets.previewUrl(asset.id)

  const handleAddTag = () => {
    if (!selectedTagToAdd) return
    const nextIds = [...asset.tags.map((t) => t.id), selectedTagToAdd]
    setTagsMutation.mutate(nextIds)
    setSelectedTagToAdd('')
  }

  const handleRemoveTag = (tagId: string) => {
    setTagsMutation.mutate(asset.tags.filter((t) => t.id !== tagId).map((t) => t.id))
  }

  return (
    <div className="max-w-6xl mx-auto px-5 py-5 space-y-4">
      {/* Breadcrumb + Actions */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 min-w-0">
          <Button size="sm" variant="ghost" onClick={() => navigate(-1)}>
            <ArrowLeft className="w-3.5 h-3.5" /> 返回
          </Button>
          <span className="text-[var(--text-muted)]">/</span>
          <FileTypeIcon category={asset.category} extension={asset.extension} />
          <h1 className="text-[15.5px] font-semibold truncate">{asset.filename}</h1>
          <Badge>{CATEGORY_LABELS[asset.category]}</Badge>
        </div>

        <div className="flex items-center gap-2">
          {(isPdf || isImage) && (
            <a
              href={api.assets.previewUrl(asset.id)}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 h-7 px-2.5 rounded-md border text-[12px] font-medium hover:opacity-90"
              style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
            >
              <ExternalLink className="w-3.5 h-3.5" /> 新窗口打开
            </a>
          )}
          <a
            href={api.assets.downloadUrl(asset.id)}
            className="inline-flex items-center gap-1.5 h-7 px-2.5 rounded-md text-[12px] font-medium hover:opacity-90"
            style={{ background: 'var(--accent)', color: 'var(--accent-foreground)' }}
          >
            <Download className="w-3.5 h-3.5" /> 下载原文件
          </a>
          {asset.deletable ? (
            <Button size="sm" variant="danger" onClick={() => setDeleteOpen(true)}>
              <Trash2 className="w-3.5 h-3.5" /> 删除文件
            </Button>
          ) : (
            <Badge tone="neutral">只读源保护</Badge>
          )}
        </div>
      </div>

      {/* Main Split Layout */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        {/* Preview Pane */}
        <div
          className="lg:col-span-2 rounded-lg border overflow-hidden min-h-[420px]"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          {isImage ? (
            <div className="p-4 flex items-center justify-center min-h-[420px]" style={{ background: 'var(--bg-sidebar)' }}>
              <img
                src={api.assets.previewUrl(asset.id)}
                alt={asset.filename}
                className="max-w-full max-h-[68vh] object-contain rounded"
              />
            </div>
          ) : isPdf ? (
            <div className="flex flex-col h-[72vh]">
              {asset.extraction_status === 'no_text_extracted' && (
                <div
                  className="px-3.5 py-2 text-[12px] flex items-center gap-2 border-b"
                  style={{ background: 'var(--warning-subtle)', color: 'var(--warning)' }}
                >
                  <FileWarning className="w-4 h-4 shrink-0" />
                  该 PDF 未提取到可选中文本（可能为扫描版 PDF，v0.1.0 暂不含 OCR）。
                </div>
              )}
              <iframe
                src={pdfSrc}
                title={asset.filename}
                className="w-full flex-1 border-0 bg-white"
              />
            </div>
          ) : contentQuery.isLoading ? (
            <LoadingState label="正在加载文件内容…" />
          ) : contentQuery.isError ? (
            <ErrorState
              title="无法加载预览内容"
              message={contentQuery.error instanceof Error ? contentQuery.error.message : undefined}
              onRetry={() => void contentQuery.refetch()}
            />
          ) : isMarkdown ? (
            <div className="p-5 lv-markdown overflow-x-auto">
              {/* react-markdown does NOT execute raw HTML or scripts by default (no rehype-raw) */}
              <ReactMarkdown remarkPlugins={[remarkGfm]}>
                {contentQuery.data?.content ?? ''}
              </ReactMarkdown>
            </div>
          ) : isCode ? (
            <div className="overflow-x-auto">
              <pre className="p-4 text-[12.5px] leading-relaxed font-mono m-0">
                {(contentQuery.data?.content ?? '').split('\n').map((line, i) => (
                  <div key={i} className="table-row">
                    <span className="table-cell pr-4 text-right select-none text-[var(--text-muted)] w-10">
                      {i + 1}
                    </span>
                    <span className="table-cell whitespace-pre">{line}</span>
                  </div>
                ))}
              </pre>
            </div>
          ) : (
            <pre className="p-5 text-[13px] leading-relaxed whitespace-pre-wrap break-words font-sans m-0">
              {contentQuery.data?.content || '（无可显示的文本内容）'}
            </pre>
          )}
        </div>

        {/* Metadata & Tags Sidebar */}
        <aside className="space-y-4">
          <div
            className="rounded-lg border p-4 space-y-2.5"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            <h2 className="text-[12.5px] font-semibold">文件元数据</h2>
            <MetaRow label="相对路径" value={asset.relative_path} mono />
            <MetaRow label="文件大小" value={formatBytes(asset.size_bytes)} mono />
            <MetaRow label="MIME 类型" value={asset.mime_type} mono />
            <MetaRow label="修改时间" value={formatDateTime(asset.modified_at)} />
            <MetaRow label="提取状态" value={asset.extraction_status} mono />
            <MetaRow label="SHA-256" value={`${asset.sha256.slice(0, 16)}…`} mono />
          </div>

          <AssetOrganizePanel key={asset.id} asset={asset} />

          {/* Tags Box */}
          <div
            className="rounded-lg border p-4 space-y-3"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            <div className="flex items-center justify-between">
              <h2 className="text-[12.5px] font-semibold">标签</h2>
              <Link to="/tags" className="text-[11.5px] text-[var(--accent)] hover:underline">
                管理标签
              </Link>
            </div>

            <div className="flex flex-wrap gap-1.5">
              {asset.tags.length === 0 ? (
                <span className="text-[12px] text-[var(--text-muted)]">尚未添加标签</span>
              ) : (
                asset.tags.map((t) => (
                  <TagPill
                    key={t.id}
                    name={t.name}
                    color={t.color}
                    source={t.source}
                    onRemove={() => handleRemoveTag(t.id)}
                  />
                ))
              )}
            </div>

            {availableTags.length > 0 && (
              <div className="flex items-center gap-1.5 pt-1">
                <select
                  aria-label="选择要添加的标签"
                  value={selectedTagToAdd}
                  onChange={(e) => setSelectedTagToAdd(e.target.value)}
                  className="flex-1 h-7 rounded border px-2 text-[12px]"
                  style={{ background: 'var(--bg-canvas)', borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
                >
                  <option value="">添加标签…</option>
                  {availableTags.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name}
                    </option>
                  ))}
                </select>
                <Button size="sm" onClick={handleAddTag} disabled={!selectedTagToAdd || setTagsMutation.isPending}>
                  <Plus className="w-3.5 h-3.5" />
                </Button>
              </div>
            )}
          </div>

          {/* Extra EXIF / PDF metadata */}
          {asset.metadata && Object.keys(asset.metadata).length > 0 && (
            <div
              className="rounded-lg border p-4 space-y-2"
              style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
            >
              <h2 className="text-[12.5px] font-semibold">扩展属性 / EXIF</h2>
              {Object.entries(asset.metadata).map(([k, v]) => (
                <MetaRow key={k} label={k} value={String(v)} mono />
              ))}
            </div>
          )}
        </aside>
      </div>

      <Dialog open={deleteOpen} title="确认删除上传文件" onClose={() => setDeleteOpen(false)}>
        <div className="space-y-4">
          <p className="text-[13px] text-[var(--text-secondary)] leading-relaxed">
            即将永久删除上传收件箱中的文件 <strong className="text-[var(--text-primary)]">{asset.filename}</strong>，并同步清理数据库记录、全文索引与缩略图缓存。此操作不可撤销。
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setDeleteOpen(false)} disabled={deleteMutation.isPending}>
              取消
            </Button>
            <Button variant="danger" onClick={() => deleteMutation.mutate()} disabled={deleteMutation.isPending}>
              <Trash2 className="w-3.5 h-3.5" />
              {deleteMutation.isPending ? '正在删除…' : '确认删除'}
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  )
}

function MetaRow({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex flex-col gap-0.5 text-[12px]">
      <span className="text-[var(--text-muted)]">{label}</span>
      <span className={`text-[var(--text-primary)] break-all ${mono ? 'font-mono text-[11.5px]' : ''}`}>
        {value}
      </span>
    </div>
  )
}
