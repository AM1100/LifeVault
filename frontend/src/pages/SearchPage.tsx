import { useEffect, useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Search, X } from 'lucide-react'
import { api } from '@/lib/api'
import {
  CATEGORY_LABELS,
  formatCompactDate,
  parseHighlightedSnippet,
} from '@/lib/format'
import type { AssetCategory, SearchMode } from '@/types/api'
import {
  AssetPreviewThumb,
  Badge,
  Button,
  EmptyState,
  ErrorState,
  LoadingState,
  TagPill,
} from '@/components/ui/Primitives'

const CATEGORIES: Array<{ value: AssetCategory | ''; label: string }> = [
  { value: '', label: '全部类型' },
  { value: 'documents', label: '文档' },
  { value: 'notes', label: '笔记' },
  { value: 'code', label: '代码' },
  { value: 'images', label: '图片' },
  { value: 'other', label: '其他' },
]

export function SearchPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const urlQ = searchParams.get('q') ?? ''
  const urlMode = (searchParams.get('mode') ?? 'hybrid') as SearchMode
  const urlCat = (searchParams.get('category') ?? '') as AssetCategory | ''
  const urlTag = searchParams.get('tag_ids') ?? ''
  const urlPage = Math.max(1, Number(searchParams.get('page') ?? '1') || 1)

  const [inputVal, setInputVal] = useState(urlQ)

  useEffect(() => {
    setInputVal(urlQ)
  }, [urlQ])

  const tagsQuery = useQuery({
    queryKey: ['tags'],
    queryFn: () => api.tags.list(),
  })

  const searchQuery = useQuery({
    queryKey: ['search', urlQ, urlMode, urlCat, urlTag, urlPage],
    queryFn: () =>
      api.search({
        q: urlQ,
        mode: urlMode,
        category: urlCat || undefined,
        tag_ids: urlTag || undefined,
        page: urlPage,
        page_size: 20,
      }),
    enabled: urlQ.trim().length > 0,
  })

  const updateParams = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(searchParams)
    for (const [k, v] of Object.entries(patch)) {
      if (v === null || v === '') next.delete(k)
      else next.set(k, v)
    }
    setSearchParams(next)
  }

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    updateParams({ q: inputVal.trim(), page: '1' })
  }

  return (
    <div className="max-w-4xl mx-auto px-5 py-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-[17px] font-semibold tracking-tight">智能混合搜索</h1>
          <p className="text-[12px] text-[var(--text-muted)]">
            FTS5 + jieba 关键词检索与本地向量语义混合排序 · 模型不可用时自动无缝退回全文检索
          </p>
        </div>
        <div
          className="inline-flex rounded-md border p-0.5 text-[12px]"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-strong)' }}
        >
          {(
            [
              ['hybrid', '混合'],
              ['keyword', '关键词'],
              ['semantic', '语义'],
            ] as const
          ).map(([m, label]) => (
            <button
              key={m}
              type="button"
              onClick={() => updateParams({ mode: m, page: '1' })}
              className={`px-2.5 h-6 rounded transition-colors ${urlMode === m ? 'bg-[var(--bg-surface-active)] text-[var(--text-primary)] font-medium' : 'text-[var(--text-muted)]'}`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {/* Search Form */}
      <form
        onSubmit={onSubmit}
        className="flex items-center gap-2 px-3 h-10 rounded-lg border"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-strong)' }}
      >
        <Search className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
        <input
          data-lv-search-input="true"
          value={inputVal}
          onChange={(e) => setInputVal(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') {
              (e.target as HTMLInputElement).blur()
            }
          }}
          placeholder="输入关键词，例如：电机、极限、Python 列表、Linux…"
          className="flex-1 bg-transparent text-[13.5px] outline-none placeholder:text-[var(--text-muted)]"
        />
        {inputVal && (
          <button
            type="button"
            onClick={() => {
              setInputVal('')
              updateParams({ q: null, page: null })
            }}
            aria-label="清空搜索"
            className="text-[var(--text-muted)] hover:text-[var(--text-primary)]"
          >
            <X className="w-4 h-4" />
          </button>
        )}
        <Button type="submit" size="sm" variant="primary">
          搜索
        </Button>
      </form>

      {/* Filter Row */}
      <div className="flex flex-wrap items-center gap-1.5">
        {CATEGORIES.map((c) => (
          <button
            key={c.value || 'all'}
            type="button"
            onClick={() => updateParams({ category: c.value || null, page: '1' })}
            className="px-2.5 h-7 rounded-md text-[12px] border transition-colors"
            style={{
              background: urlCat === c.value ? 'var(--accent-subtle)' : 'var(--bg-surface)',
              borderColor: urlCat === c.value ? 'var(--accent)' : 'var(--border-subtle)',
              color: urlCat === c.value ? 'var(--accent)' : 'var(--text-secondary)',
            }}
          >
            {c.label}
          </button>
        ))}

        {(tagsQuery.data ?? []).slice(0, 8).map((tag) => {
          const active = urlTag === tag.id
          return (
            <TagPill
              key={tag.id}
              name={tag.name}
              color={tag.color}
              active={active}
              onClick={() => updateParams({ tag_ids: active ? null : tag.id, page: '1' })}
            />
          )
        })}
      </div>

      {/* Results Area */}
      {!urlQ.trim() ? (
        <EmptyState
          title="输入关键词开始检索"
          description="支持检索 PDF、Markdown、TXT、代码文件正文及文件名。按 / 快速聚焦搜索框，按 Ctrl+K 打开全局命令面板。"
        />
      ) : searchQuery.isLoading ? (
        <LoadingState label={`正在搜索 “${urlQ}”…`} />
      ) : searchQuery.isError ? (
        <ErrorState
          title="搜索请求失败"
          message={searchQuery.error instanceof Error ? searchQuery.error.message : undefined}
          onRetry={() => void searchQuery.refetch()}
        />
      ) : searchQuery.data && searchQuery.data.items.length === 0 ? (
        <EmptyState
          title={`未找到与 “${urlQ}” 匹配的资产`}
          description="尝试更换关键词、减少筛选条件，或在设置中确认数据源已完成索引。"
        />
      ) : searchQuery.data ? (
        <div className="space-y-3">
          <div className="flex items-center justify-between text-[12px] text-[var(--text-muted)]">
            <span>
              共找到 <strong className="text-[var(--text-primary)]">{searchQuery.data.total}</strong> 条结果
              （耗时 {searchQuery.data.took_ms.toFixed(1)} ms）
            </span>
            <div className="flex items-center gap-1.5">
              {searchQuery.data.fallback_used && <Badge tone="warning">回退匹配</Badge>}
              {searchQuery.data.tokens.length > 0 && (
                <span>分词：{searchQuery.data.tokens.join(' · ')}</span>
              )}
            </div>
          </div>

          <div
            className="rounded-lg border divide-y overflow-hidden"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            {searchQuery.data.items.map((hit) => {
              const snippetParts = parseHighlightedSnippet(hit.snippet)
              return (
                <Link
                  key={hit.asset.id}
                  to={`/assets/${hit.asset.id}${hit.matched_page ? `?page=${hit.matched_page}` : ''}`}
                  className="flex items-start gap-3 px-4 py-3 hover:bg-[var(--bg-surface-hover)] transition-colors"
                >
                  <AssetPreviewThumb
                    asset={hit.asset}
                    thumbnailUrl={api.assets.thumbnailUrl(hit.asset.id)}
                  />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="text-[13.5px] font-medium truncate text-[var(--text-primary)]">
                          {hit.asset.filename}
                        </span>
                        <Badge>{CATEGORY_LABELS[hit.asset.category]}</Badge>
                        {hit.explanation && (
                          <Badge tone={hit.explanation.match_type === 'hybrid' ? 'accent' : 'neutral'}>
                            {hit.explanation.match_type === 'hybrid'
                              ? '混合命中'
                              : hit.explanation.match_type === 'semantic'
                                ? '语义匹配'
                                : '关键词'}
                          </Badge>
                        )}
                        {hit.matched_page && <Badge tone="accent">第 {hit.matched_page} 页</Badge>}
                      </div>
                      <span className="text-[11.5px] text-[var(--text-muted)] shrink-0">
                        {formatCompactDate(hit.asset.modified_at)}
                      </span>
                    </div>

                    <div className="text-[11.5px] text-[var(--text-muted)] mt-0.5 truncate font-mono">
                      {hit.asset.relative_path}
                    </div>

                    {snippetParts.length > 0 ? (
                      <p className="mt-1.5 text-[12.5px] text-[var(--text-secondary)] leading-relaxed line-clamp-2">
                        {snippetParts.map((part, idx) =>
                          part.highlighted ? (
                            <mark key={idx} className="lv-mark">
                              {part.text}
                            </mark>
                          ) : (
                            <span key={idx}>{part.text}</span>
                          ),
                        )}
                      </p>
                    ) : hit.asset.summary ? (
                      <p className="mt-1.5 text-[12.5px] text-[var(--text-secondary)] leading-relaxed line-clamp-2">
                        {hit.asset.summary}
                      </p>
                    ) : null}

                    {hit.asset.tags.length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-1">
                        {hit.asset.tags.map((t) => (
                          <TagPill key={t.id} name={t.name} color={t.color} />
                        ))}
                      </div>
                    )}
                  </div>
                </Link>
              )
            })}
          </div>

          {searchQuery.data.total > searchQuery.data.page_size && (
            <div className="flex items-center justify-between pt-1">
              <Button
                size="sm"
                disabled={urlPage <= 1}
                onClick={() => updateParams({ page: String(urlPage - 1) })}
              >
                上一页
              </Button>
              <span className="text-[12px] text-[var(--text-muted)]">
                第 {urlPage} 页 / 共 {Math.ceil(searchQuery.data.total / searchQuery.data.page_size)} 页
              </span>
              <Button
                size="sm"
                disabled={urlPage * searchQuery.data.page_size >= searchQuery.data.total}
                onClick={() => updateParams({ page: String(urlPage + 1) })}
              >
                下一页
              </Button>
            </div>
          )}
        </div>
      ) : null}
    </div>
  )
}
