import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ScanText, Play, RefreshCw } from 'lucide-react'
import { api } from '@/lib/api'
import { formatBytes } from '@/lib/format'
import { useToast } from '@/hooks/useToast'
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  FileTypeIcon,
  LoadingState,
} from '@/components/ui/Primitives'

export function OcrPage() {
  const queryClient = useQueryClient()
  const { toast } = useToast()

  const ocrQuery = useQuery({
    queryKey: ['ocr-status'],
    queryFn: () => api.ocr.status(),
    refetchInterval: 8000,
  })

  const batchMutation = useMutation({
    mutationFn: () => api.ocr.runBatch(),
    onSuccess: () => {
      toast('已将批量 OCR 任务加入后台队列', 'success')
      void queryClient.invalidateQueries({ queryKey: ['ocr-status'] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '触发 OCR 失败', 'error'),
  })

  const singleMutation = useMutation({
    mutationFn: (assetId: string) => api.ocr.runAsset(assetId),
    onSuccess: () => {
      toast('已触发单文件 OCR 识别', 'success')
      void queryClient.invalidateQueries({ queryKey: ['ocr-status'] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '触发 OCR 失败', 'error'),
  })

  if (ocrQuery.isLoading) return <LoadingState label="正在加载 OCR 状态…" />
  if (ocrQuery.isError || !ocrQuery.data) {
    return <ErrorState title="无法获取 OCR 状态" onRetry={() => void ocrQuery.refetch()} />
  }

  const data = ocrQuery.data

  return (
    <div className="max-w-5xl mx-auto px-5 py-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[17px] font-semibold tracking-tight">OCR 文档识别</h1>
          <p className="text-[12px] text-[var(--text-muted)]">
            本地 CPU 引擎：{data.engine} · 状态：{data.available ? '可用' : '未就绪'} · 识别结果自动进入全文搜索
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant="primary"
            disabled={!data.available || batchMutation.isPending}
            onClick={() => batchMutation.mutate()}
          >
            <Play className="w-3.5 h-3.5" /> 批量识别待处理文件
          </Button>
          <Button size="sm" onClick={() => void ocrQuery.refetch()}>
            <RefreshCw className="w-3.5 h-3.5" /> 刷新
          </Button>
        </div>
      </div>

      {/* Status Counts */}
      <div
        className="grid grid-cols-2 sm:grid-cols-5 border rounded-lg divide-x overflow-hidden"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
      >
        {[
          ['none', '未识别'],
          ['pending', '等待中'],
          ['running', '识别中'],
          ['completed', '已完成'],
          ['failed', '已失败'],
        ].map(([k, label]) => (
          <div key={k} className="px-4 py-3">
            <div className="text-[11.5px] text-[var(--text-muted)]">{label}</div>
            <div className="text-[17px] font-semibold mt-0.5">{data.counts[k] ?? 0}</div>
          </div>
        ))}
      </div>

      {data.candidates.length === 0 ? (
        <EmptyState
          title="暂无待 OCR 识别的扫描 PDF 或图片"
          description="上传或扫描图片（PNG/JPG/WebP）或扫描版 PDF 后会出现在此处。"
        />
      ) : (
        <div
          className="rounded-lg border divide-y overflow-hidden"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          {data.candidates.map((asset) => (
            <div key={asset.id} className="flex items-center justify-between gap-3 px-4 py-2.5 hover:bg-[var(--bg-surface-hover)]">
              <Link to={`/assets/${asset.id}`} className="flex items-center gap-2.5 min-w-0 flex-1">
                <FileTypeIcon category={asset.category} extension={asset.extension} />
                <div className="min-w-0">
                  <div className="text-[13px] font-medium truncate">{asset.filename}</div>
                  <div className="text-[11.5px] font-mono text-[var(--text-muted)] truncate">
                    {asset.relative_path} · {formatBytes(asset.size_bytes)}
                  </div>
                </div>
              </Link>
              <div className="flex items-center gap-2 shrink-0">
                <Badge>{asset.extraction_status}</Badge>
                <Button
                  size="sm"
                  disabled={!data.available || singleMutation.isPending}
                  onClick={() => singleMutation.mutate(asset.id)}
                >
                  <ScanText className="w-3.5 h-3.5" /> 识别
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
