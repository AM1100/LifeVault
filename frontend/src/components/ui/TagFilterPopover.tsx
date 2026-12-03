import { useEffect, useMemo, useRef, useState } from 'react'
import { Check, ChevronDown, Search, Tag as TagIcon, X } from 'lucide-react'
import type { Tag } from '@/types/api'

export function TagFilterPopover({
  tags,
  value,
  onChange,
}: {
  tags: Tag[]
  value: string
  onChange: (tagId: string | null) => void
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const rootRef = useRef<HTMLDivElement>(null)

  const selected = useMemo(() => tags.find((t) => t.id === value) ?? null, [tags, value])

  const visibleTags = useMemo(() => {
    const q = query.trim().toLowerCase()
    return tags
      .filter((t) => (t.asset_count ?? 1) > 0 || t.id === value)
      .filter((t) => !q || t.name.toLowerCase().includes(q))
      .sort((a, b) => (b.asset_count ?? 0) - (a.asset_count ?? 0) || a.name.localeCompare(b.name))
  }, [tags, value, query])

  useEffect(() => {
    if (!open) return
    const onPointerDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [open])

  if (tags.length === 0) return null

  return (
    <div ref={rootRef} className="relative inline-flex items-center">
      {selected ? (
        <div
          className="inline-flex items-center gap-1.5 h-7 pl-2.5 pr-1 rounded-md text-[12px] border"
          style={{
            background: 'var(--accent-subtle)',
            borderColor: 'var(--accent)',
            color: 'var(--accent)',
          }}
        >
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            className="inline-flex items-center gap-1.5"
          >
            <span className="w-1.5 h-1.5 rounded-full shrink-0" style={{ background: selected.color }} />
            <span className="max-w-[120px] truncate">{selected.name}</span>
          </button>
          <button
            type="button"
            aria-label="清除标签筛选"
            onClick={() => {
              onChange(null)
              setOpen(false)
            }}
            className="p-0.5 rounded hover:bg-black/15"
          >
            <X className="w-3 h-3" />
          </button>
        </div>
      ) : (
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="inline-flex items-center gap-1.5 px-2.5 h-7 rounded-md text-[12px] border transition-colors hover:text-[var(--text-primary)]"
          style={{
            background: open ? 'var(--bg-surface-hover)' : 'var(--bg-surface)',
            borderColor: open ? 'var(--border-strong)' : 'var(--border-subtle)',
            color: 'var(--text-secondary)',
          }}
        >
          <TagIcon className="w-3 h-3 shrink-0" />
          <span>标签筛选</span>
          <ChevronDown className="w-3 h-3 opacity-70" />
        </button>
      )}

      {open && (
        <div
          className="absolute left-0 top-full mt-1.5 z-40 w-60 rounded-lg border p-1.5 shadow-lg"
          style={{
            background: 'var(--bg-elevated)',
            borderColor: 'var(--border-strong)',
          }}
        >
          <div
            className="flex items-center gap-1.5 px-2 h-7 rounded border mb-1.5"
            style={{ background: 'var(--bg-canvas)', borderColor: 'var(--border-subtle)' }}
          >
            <Search className="w-3 h-3 text-[var(--text-muted)] shrink-0" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="筛选标签…"
              autoFocus
              className="w-full bg-transparent text-[12px] outline-none placeholder:text-[var(--text-muted)]"
            />
          </div>

          <div className="max-h-56 overflow-y-auto space-y-0.5">
            {visibleTags.length === 0 ? (
              <div className="px-2 py-3 text-center text-[11.5px] text-[var(--text-muted)]">
                暂无匹配标签
              </div>
            ) : (
              visibleTags.map((tag) => {
                const active = tag.id === value
                return (
                  <button
                    key={tag.id}
                    type="button"
                    onClick={() => {
                      onChange(active ? null : tag.id)
                      setOpen(false)
                      setQuery('')
                    }}
                    className="w-full flex items-center justify-between gap-2 px-2 py-1.5 rounded text-[12px] text-left transition-colors hover:bg-[var(--bg-surface-hover)]"
                    style={{
                      color: active ? 'var(--accent)' : 'var(--text-primary)',
                      background: active ? 'var(--accent-subtle)' : undefined,
                    }}
                  >
                    <span className="flex items-center gap-2 min-w-0">
                      <span className="w-2 h-2 rounded-full shrink-0" style={{ background: tag.color }} />
                      <span className="truncate">{tag.name}</span>
                    </span>
                    <span className="flex items-center gap-1.5 shrink-0 text-[11px] text-[var(--text-muted)]">
                      {typeof tag.asset_count === 'number' && <span>{tag.asset_count}</span>}
                      {active && <Check className="w-3 h-3 text-[var(--accent)]" />}
                    </span>
                  </button>
                )
              })
            )}
          </div>
        </div>
      )}
    </div>
  )
}
