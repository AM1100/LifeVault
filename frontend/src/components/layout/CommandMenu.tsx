import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import {
  Search,
  Home,
  Inbox,
  FolderOpen,
  Tag as TagIcon,
  Activity,
  Settings,
  Sun,
  Moon,
  CornerDownLeft,
} from 'lucide-react'
import { api } from '@/lib/api'
import { useTheme } from '@/hooks/useTheme'
import { FileTypeIcon } from '@/components/ui/Primitives'

interface CommandMenuProps {
  open: boolean
  onClose: () => void
}

interface NavAction {
  id: string
  label: string
  hint: string
  icon: React.ReactNode
  run: () => void
}

export function CommandMenu({ open, onClose }: CommandMenuProps) {
  const [query, setQuery] = useState('')
  const [debounced, setDebounced] = useState('')
  const [activeIdx, setActiveIdx] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)
  const navigate = useNavigate()
  const { theme, toggleTheme } = useTheme()

  useEffect(() => {
    if (!open) {
      setQuery('')
      setDebounced('')
      setActiveIdx(0)
      return
    }
    window.setTimeout(() => inputRef.current?.focus(), 10)
  }, [open])

  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(query.trim()), 180)
    return () => window.clearTimeout(t)
  }, [query])

  const searchQuery = useQuery({
    queryKey: ['cmd-search', debounced],
    queryFn: () => api.search({ q: debounced, page: 1, page_size: 6 }),
    enabled: open && debounced.length > 0,
  })

  const quickActions: NavAction[] = [
    { id: 'home', label: '前往首页概览', hint: 'Home', icon: <Home className="w-3.5 h-3.5" />, run: () => navigate('/') },
    { id: 'search', label: '打开全文搜索', hint: 'Search', icon: <Search className="w-3.5 h-3.5" />, run: () => navigate('/search') },
    { id: 'inbox', label: '打开智能收件箱', hint: 'Inbox', icon: <Inbox className="w-3.5 h-3.5" />, run: () => navigate('/inbox') },
    { id: 'assets', label: '浏览全部资产', hint: 'Assets', icon: <FolderOpen className="w-3.5 h-3.5" />, run: () => navigate('/assets') },
    { id: 'tags', label: '管理标签与分类', hint: 'Tags', icon: <TagIcon className="w-3.5 h-3.5" />, run: () => navigate('/tags') },
    { id: 'jobs', label: '查看索引任务', hint: 'Jobs', icon: <Activity className="w-3.5 h-3.5" />, run: () => navigate('/jobs') },
    { id: 'settings', label: '数据源与系统设置', hint: 'Settings', icon: <Settings className="w-3.5 h-3.5" />, run: () => navigate('/settings') },
    {
      id: 'theme',
      label: theme === 'dark' ? '切换为浅色主题' : '切换为深色主题',
      hint: 'Theme',
      icon: theme === 'dark' ? <Sun className="w-3.5 h-3.5" /> : <Moon className="w-3.5 h-3.5" />,
      run: () => toggleTheme(),
    },
  ]

  const hits = debounced ? (searchQuery.data?.items ?? []) : []
  const totalItems = debounced ? hits.length + 1 : quickActions.length

  useEffect(() => {
    setActiveIdx(0)
  }, [debounced, hits.length])

  if (!open) return null

  const executeIndex = (idx: number) => {
    if (debounced) {
      if (idx === 0) {
        navigate(`/search?q=${encodeURIComponent(debounced)}`)
        onClose()
        return
      }
      const hit = hits[idx - 1]
      if (hit) {
        navigate(`/assets/${hit.asset.id}`)
        onClose()
      }
    } else {
      const act = quickActions[idx]
      if (act) {
        act.run()
        onClose()
      }
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center pt-[14vh] bg-black/55 px-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="全局命令与搜索"
    >
      <div
        className="w-full max-w-[580px] rounded-lg border overflow-hidden"
        style={{
          background: 'var(--bg-elevated)',
          borderColor: 'var(--border-strong)',
          boxShadow: 'var(--shadow-palette)',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2.5 px-3.5 h-11 border-b">
          <Search className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                e.preventDefault()
                onClose()
              } else if (e.key === 'ArrowDown') {
                e.preventDefault()
                setActiveIdx((i) => (totalItems > 0 ? (i + 1) % totalItems : 0))
              } else if (e.key === 'ArrowUp') {
                e.preventDefault()
                setActiveIdx((i) => (totalItems > 0 ? (i - 1 + totalItems) % totalItems : 0))
              } else if (e.key === 'Enter') {
                e.preventDefault()
                executeIndex(activeIdx)
              }
            }}
            placeholder="搜索文件名、正文关键词（如：电机、Python 列表）或跳转页面…"
            className="flex-1 bg-transparent text-[13.5px] outline-none text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
          />
          <kbd className="lv-kbd">Esc</kbd>
        </div>

        <div className="max-h-[360px] overflow-y-auto py-1.5">
          {debounced ? (
            <>
              <button
                type="button"
                onClick={() => executeIndex(0)}
                onMouseEnter={() => setActiveIdx(0)}
                className="w-full flex items-center justify-between px-3.5 py-2 text-left text-[12.5px]"
                style={{
                  background: activeIdx === 0 ? 'var(--bg-surface-active)' : 'transparent',
                }}
              >
                <span className="flex items-center gap-2">
                  <Search className="w-3.5 h-3.5" style={{ color: 'var(--accent)' }} />
                  <span>
                    在全文搜索中查找 <strong>“{debounced}”</strong>
                  </span>
                </span>
                <CornerDownLeft className="w-3.5 h-3.5 text-[var(--text-muted)]" />
              </button>

              {searchQuery.isFetching && (
                <div className="px-3.5 py-2 text-[12px] text-[var(--text-muted)]">正在检索…</div>
              )}

              {hits.map((hit, i) => {
                const idx = i + 1
                return (
                  <button
                    key={hit.asset.id}
                    type="button"
                    onClick={() => executeIndex(idx)}
                    onMouseEnter={() => setActiveIdx(idx)}
                    className="w-full flex items-center gap-2.5 px-3.5 py-2 text-left"
                    style={{
                      background: activeIdx === idx ? 'var(--bg-surface-active)' : 'transparent',
                    }}
                  >
                    <FileTypeIcon category={hit.asset.category} extension={hit.asset.extension} />
                    <div className="min-w-0 flex-1">
                      <div className="text-[13px] truncate text-[var(--text-primary)]">{hit.asset.filename}</div>
                      <div className="text-[11.5px] truncate text-[var(--text-muted)]">{hit.asset.relative_path}</div>
                    </div>
                  </button>
                )
              })}
            </>
          ) : (
            <>
              <div className="px-3.5 py-1 text-[11px] font-medium text-[var(--text-muted)]">快捷导航</div>
              {quickActions.map((act, idx) => (
                <button
                  key={act.id}
                  type="button"
                  onClick={() => executeIndex(idx)}
                  onMouseEnter={() => setActiveIdx(idx)}
                  className="w-full flex items-center justify-between px-3.5 py-2 text-left text-[13px]"
                  style={{
                    background: activeIdx === idx ? 'var(--bg-surface-active)' : 'transparent',
                  }}
                >
                  <span className="flex items-center gap-2.5 text-[var(--text-primary)]">
                    <span className="text-[var(--text-secondary)]">{act.icon}</span>
                    {act.label}
                  </span>
                  <span className="text-[11px] text-[var(--text-muted)]">{act.hint}</span>
                </button>
              ))}
            </>
          )}
        </div>
      </div>
    </div>
  )
}
