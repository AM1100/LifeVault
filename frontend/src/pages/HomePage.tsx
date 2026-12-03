import { useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Search, ArrowRight, FolderPlus, Activity, Clock, Eye, Upload } from 'lucide-react'
import { api } from '@/lib/api'
import {
  CATEGORY_LABELS,
  JOB_STATUS_LABELS,
  formatBytes,
  formatCompactDate,
} from '@/lib/format'
import type { AssetCategory } from '@/types/api'
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  FileTypeIcon,
  LoadingState,
} from '@/components/ui/Primitives'
import { UploadDialog } from '@/components/ui/UploadDialog'

const CATEGORIES: AssetCategory[] = ['documents', 'images', 'notes', 'code', 'other']

export function HomePage() {
  const [quickQ, setQuickQ] = useState('')
  const [uploadOpen, setUploadOpen] = useState(false)
  const navigate = useNavigate()

  const statsQuery = useQuery({
    queryKey: ['stats'],
    queryFn: () => api.stats(),
    refetchInterval: 10000,
  })

  const onQuickSearch = (e: FormEvent) => {
    e.preventDefault()
    const q = quickQ.trim()
    navigate(q ? `/search?q=${encodeURIComponent(q)}` : '/search')
  }

  if (statsQuery.isLoading) {
    return <LoadingState label="正在加载工作区概览…" />
  }

  if (statsQuery.isError || !statsQuery.data) {
    return (
      <ErrorState
        title="无法加载概览数据"
        message={statsQuery.error instanceof Error ? statsQuery.error.message : '请检查后端服务状态'}
        onRetry={() => void statsQuery.refetch()}
      />
    )
  }

  const stats = statsQuery.data

  return (
    <div className="max-w-5xl mx-auto px-5 py-5 space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[17px] font-semibold tracking-tight">工作区概览</h1>
          <p className="text-[12px] text-[var(--text-muted)]">
            快速检索本地个人数字资产 · 原始文件只读保护
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button size="sm" onClick={() => setUploadOpen(true)}>
            <Upload className="w-3.5 h-3.5" />
            上传文件
          </Button>
          <Button size="sm" onClick={() => navigate('/settings')}>
            <FolderPlus className="w-3.5 h-3.5" />
            管理数据源
          </Button>
          <Button size="sm" variant="primary" onClick={() => navigate('/assets')}>
            浏览资产库
          </Button>
        </div>
      </div>

      {/* Quick Search Bar */}
      <form
        onSubmit={onQuickSearch}
        className="flex items-center gap-2 px-3 h-10 rounded-lg border"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-strong)' }}
      >
        <Search className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
        <input
          data-lv-search-input="true"
          value={quickQ}
          onChange={(e) => setQuickQ(e.target.value)}
          placeholder="输入关键词即时搜索正文或文件名（如：电机、极限、Python 列表）…"
          className="flex-1 bg-transparent text-[13.5px] outline-none placeholder:text-[var(--text-muted)]"
        />
        <kbd className="lv-kbd hidden sm:inline-flex">/</kbd>
        <Button type="submit" size="sm" variant="primary">
          搜索
        </Button>
      </form>

      {/* Compact Metric Strip */}
      <div
        className="grid grid-cols-2 md:grid-cols-4 border rounded-lg divide-y md:divide-y-0 md:divide-x overflow-hidden"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
      >
        <MetricCell label="总资产数" value={String(stats.total_assets)} />
        <MetricCell
          label="已索引资产"
          value={String(stats.indexed_assets)}
          hint={stats.failed_assets > 0 ? `${stats.failed_assets} 失败` : '全部正常'}
        />
        <MetricCell label="存储占用" value={formatBytes(stats.total_size_bytes)} />
        <MetricCell
          label="索引任务"
          value={stats.active_jobs > 0 ? `${stats.active_jobs} 进行中` : '空闲'}
          accent={stats.active_jobs > 0}
        />
      </div>

      {/* Category Distribution Bar */}
      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <h2 className="text-[12.5px] font-medium text-[var(--text-secondary)]">文件类型分布</h2>
          <Link to="/assets" className="text-[12px] text-[var(--accent)] hover:underline inline-flex items-center gap-1">
            查看全部 <ArrowRight className="w-3 h-3" />
          </Link>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
          {CATEGORIES.map((cat) => (
            <button
              key={cat}
              type="button"
              onClick={() => navigate(`/assets?category=${cat}`)}
              className="flex items-center justify-between px-3 py-2 rounded-md border text-left transition-colors hover:bg-[var(--bg-surface-hover)]"
              style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
            >
              <span className="flex items-center gap-2 text-[12.5px]">
                <FileTypeIcon category={cat} className="w-3.5 h-3.5" />
                {CATEGORY_LABELS[cat]}
              </span>
              <span className="text-[12.5px] font-mono text-[var(--text-secondary)]">
                {stats.by_category[cat] ?? 0}
              </span>
            </button>
          ))}
        </div>
      </section>

      {/* Main Two-Column Activity */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        {/* Recent Added */}
        <section
          className="rounded-lg border overflow-hidden"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          <div className="px-3.5 py-2.5 border-b flex items-center justify-between">
            <span className="text-[12.5px] font-medium flex items-center gap-1.5">
              <Clock className="w-3.5 h-3.5 text-[var(--text-muted)]" />
              最近添加
            </span>
            <Link to="/assets" className="text-[11.5px] text-[var(--text-muted)] hover:text-[var(--text-primary)]">
              全部
            </Link>
          </div>
          {stats.recent_added.length === 0 ? (
            <EmptyState
              title="尚未索引任何资产"
              description="前往「设置与数据源」添加授权目录并执行首次扫描。"
              action={
                <Button size="sm" variant="primary" onClick={() => navigate('/settings')}>
                  配置数据源
                </Button>
              }
            />
          ) : (
            <div className="divide-y">
              {stats.recent_added.map((asset) => (
                <Link
                  key={asset.id}
                  to={`/assets/${asset.id}`}
                  className="flex items-center gap-2.5 px-3.5 py-2 hover:bg-[var(--bg-surface-hover)] transition-colors"
                >
                  <FileTypeIcon category={asset.category} extension={asset.extension} />
                  <div className="min-w-0 flex-1">
                    <div className="text-[13px] truncate">{asset.filename}</div>
                    <div className="text-[11.5px] text-[var(--text-muted)] truncate">{asset.relative_path}</div>
                  </div>
                  <span className="text-[11.5px] text-[var(--text-muted)] shrink-0">
                    {formatCompactDate(asset.modified_at)}
                  </span>
                </Link>
              ))}
            </div>
          )}
        </section>

        {/* Recent Accessed & Jobs */}
        <div className="space-y-5">
          <section
            className="rounded-lg border overflow-hidden"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            <div className="px-3.5 py-2.5 border-b flex items-center justify-between">
              <span className="text-[12.5px] font-medium flex items-center gap-1.5">
                <Eye className="w-3.5 h-3.5 text-[var(--text-muted)]" />
                最近访问
              </span>
            </div>
            {stats.recent_accessed.length === 0 ? (
              <div className="px-3.5 py-6 text-[12px] text-[var(--text-muted)] text-center">
                暂无访问记录
              </div>
            ) : (
              <div className="divide-y">
                {stats.recent_accessed.map((asset) => (
                  <Link
                    key={asset.id}
                    to={`/assets/${asset.id}`}
                    className="flex items-center gap-2.5 px-3.5 py-2 hover:bg-[var(--bg-surface-hover)] transition-colors"
                  >
                    <FileTypeIcon category={asset.category} extension={asset.extension} />
                    <span className="text-[13px] truncate flex-1">{asset.filename}</span>
                    <span className="text-[11.5px] text-[var(--text-muted)]">{formatBytes(asset.size_bytes)}</span>
                  </Link>
                ))}
              </div>
            )}
          </section>

          <section
            className="rounded-lg border overflow-hidden"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            <div className="px-3.5 py-2.5 border-b flex items-center justify-between">
              <span className="text-[12.5px] font-medium flex items-center gap-1.5">
                <Activity className="w-3.5 h-3.5 text-[var(--text-muted)]" />
                最近索引活动
              </span>
              <Link to="/jobs" className="text-[11.5px] text-[var(--text-muted)] hover:text-[var(--text-primary)]">
                任务列表
              </Link>
            </div>
            {stats.recent_jobs.length === 0 ? (
              <div className="px-3.5 py-6 text-[12px] text-[var(--text-muted)] text-center">
                暂无索引任务记录
              </div>
            ) : (
              <div className="divide-y">
                {stats.recent_jobs.slice(0, 5).map((job) => (
                  <div key={job.id} className="flex items-center justify-between px-3.5 py-2 text-[12.5px]">
                    <div className="min-w-0">
                      <div className="truncate font-medium">{job.source_name || job.source_id}</div>
                      <div className="text-[11.5px] text-[var(--text-muted)]">
                        已处理 {job.processed_files}/{job.total_files} · {formatCompactDate(job.created_at)}
                      </div>
                    </div>
                    <Badge
                      tone={
                        job.status === 'completed'
                          ? 'success'
                          : job.status === 'failed'
                            ? 'danger'
                            : job.status === 'cancelled'
                              ? 'neutral'
                              : 'accent'
                      }
                    >
                      {JOB_STATUS_LABELS[job.status]}
                    </Badge>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>
      <UploadDialog open={uploadOpen} onClose={() => setUploadOpen(false)} />
    </div>
  )
}

function MetricCell({ label, value, hint, accent }: { label: string; value: string; hint?: string; accent?: boolean }) {
  return (
    <div className="px-4 py-3">
      <div className="text-[11.5px] text-[var(--text-muted)]">{label}</div>
      <div
        className="text-[18px] font-semibold mt-0.5 tracking-tight"
        style={{ color: accent ? 'var(--accent)' : 'var(--text-primary)' }}
      >
        {value}
      </div>
      {hint && <div className="text-[11px] text-[var(--text-muted)] mt-0.5">{hint}</div>}
    </div>
  )
}
