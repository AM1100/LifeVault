import { useEffect, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { NavLink, useLocation, useNavigate } from 'react-router-dom'
import {
  Home,
  Search,
  FolderOpen,
  Tag,
  Activity,
  Settings,
  PanelLeftClose,
  PanelLeftOpen,
  Sun,
  Moon,
  LogOut,
  Menu,
  X,
  ShieldCheck,
  Copy,
  ScanText,
  Inbox,
  Workflow,
  History,
  HeartPulse,
} from 'lucide-react'
import { useTheme } from '@/hooks/useTheme'
import { useAuth } from '@/hooks/useAuth'
import { CommandMenu } from '@/components/layout/CommandMenu'
import { FolderTree } from '@/components/layout/FolderTree'
import { api } from '@/lib/api'
import { PENDING_INBOX_PARAMS } from '@/lib/organize'
import { IconButton } from '@/components/ui/Primitives'

const NAV_ITEMS = [
  { to: '/', label: '概览', icon: Home, end: true },
  { to: '/search', label: '智能搜索', icon: Search, end: false },
  { to: '/inbox', label: '智能收件箱', icon: Inbox, end: true },
  { to: '/automations', label: '自动化', icon: Workflow, end: false },
  { to: '/activity', label: '动态审计', icon: History, end: false },
  { to: '/health', label: '系统健康', icon: HeartPulse, end: false },
  { to: '/assets', label: '资产库', icon: FolderOpen, end: false },
  { to: '/tags', label: '标签分类', icon: Tag, end: false },
  { to: '/duplicates', label: '重复文件', icon: Copy, end: false },
  { to: '/ocr', label: 'OCR 识别', icon: ScanText, end: false },
  { to: '/jobs', label: '任务中心', icon: Activity, end: false },
]

export function AppShell({ children }: { children: ReactNode }) {
  const [collapsed, setCollapsed] = useState(false)
  const [mobileOpen, setMobileOpen] = useState(false)
  const [cmdOpen, setCmdOpen] = useState(false)
  const { theme, toggleTheme } = useTheme()
  const { user, logout } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const pendingInbox = useQuery({
    queryKey: ['organize-inbox', PENDING_INBOX_PARAMS],
    queryFn: () => api.organize.inbox(PENDING_INBOX_PARAMS),
    refetchInterval: 5_000,
  })
  const pendingCount = pendingInbox.data?.total ?? 0

  useEffect(() => {
    setMobileOpen(false)
  }, [location.pathname, location.search])

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setCmdOpen((v) => !v)
        return
      }
      if (e.key === '/' && !cmdOpen) {
        const tag = (e.target as HTMLElement | null)?.tagName?.toLowerCase()
        const isEditable = tag === 'input' || tag === 'textarea' || (e.target as HTMLElement | null)?.isContentEditable
        if (!isEditable) {
          e.preventDefault()
          const pageSearch = document.querySelector<HTMLInputElement>('[data-lv-search-input="true"]')
          if (pageSearch) {
            pageSearch.focus()
          } else {
            navigate('/search')
          }
        }
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [cmdOpen, navigate])

  const sidebarContent = (
    <div className="flex flex-col h-full select-none">
      {/* Brand header */}
      <div className="h-11 px-3 flex items-center justify-between border-b shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          <div
            className="w-6 h-6 rounded-md flex items-center justify-center shrink-0"
            style={{ background: 'var(--accent-subtle)', color: 'var(--accent)' }}
          >
            <ShieldCheck className="w-3.5 h-3.5" />
          </div>
          {!collapsed && (
            <span className="font-semibold text-[13.5px] tracking-tight truncate">LifeVault</span>
          )}
        </div>
        <IconButton
          onClick={() => setCollapsed((c) => !c)}
          aria-label={collapsed ? '展开侧边栏' : '折叠侧边栏'}
          className="hidden md:inline-flex"
        >
          {collapsed ? <PanelLeftOpen className="w-3.5 h-3.5" /> : <PanelLeftClose className="w-3.5 h-3.5" />}
        </IconButton>
        <IconButton
          onClick={() => setMobileOpen(false)}
          aria-label="关闭导航"
          className="md:hidden"
        >
          <X className="w-4 h-4" />
        </IconButton>
      </div>

      {/* Quick search button */}
      <div className="p-2 shrink-0">
        <button
          type="button"
          onClick={() => setCmdOpen(true)}
          className="w-full h-8 px-2.5 rounded-md border flex items-center justify-between text-[12px] text-[var(--text-muted)] hover:text-[var(--text-primary)] transition-colors"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          <span className="flex items-center gap-2 min-w-0">
            <Search className="w-3.5 h-3.5 shrink-0" />
            {!collapsed && <span className="truncate">搜索资产…</span>}
          </span>
          {!collapsed && <kbd className="lv-kbd">Ctrl K</kbd>}
        </button>
      </div>

      {/* Navigation */}
      <nav className="flex-1 px-2 py-1 space-y-0.5 overflow-y-auto" aria-label="主导航">
        {!collapsed && (
          <div className="px-2 py-1 text-[10.5px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
            Workspace
          </div>
        )}
        {NAV_ITEMS.map(({ to, label, icon: Icon, end }) => (
          <NavLink
            key={to}
            to={to}
            end={end}
            aria-label={to === '/inbox' && pendingCount > 0 ? `${label}，${pendingCount} 项待审核` : label}
            title={collapsed ? label : undefined}
            className={({ isActive }) =>
              `relative flex items-center gap-2.5 px-2.5 h-8 rounded-md text-[13px] transition-colors ${
                isActive
                  ? 'bg-[var(--bg-surface-active)] text-[var(--text-primary)] font-medium'
                  : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-hover)] hover:text-[var(--text-primary)]'
              }`
            }
          >
            <Icon className="w-4 h-4 shrink-0" />
            {!collapsed && <span className="min-w-0 flex-1 truncate">{label}</span>}
            {to === '/inbox' && pendingCount > 0 && (
              <span aria-hidden="true" className={`rounded tabular-nums text-[var(--accent)] bg-[var(--accent-subtle)] ${collapsed ? 'absolute right-0 top-0 px-0.5 text-[9px]' : 'px-1.5 text-[10.5px]'}`}>
                {collapsed && pendingCount > 99 ? '99+' : pendingCount}
              </span>
            )}
          </NavLink>
        ))}
        {!collapsed && <FolderTree />}
      </nav>

      {/* Footer: Settings + Theme + User */}
      <div className="p-2 border-t space-y-0.5 shrink-0">
        <NavLink
          to="/settings"
          title={collapsed ? '设置' : undefined}
          className={({ isActive }) =>
            `flex items-center gap-2.5 px-2.5 h-8 rounded-md text-[13px] transition-colors ${
              isActive
                ? 'bg-[var(--bg-surface-active)] text-[var(--text-primary)] font-medium'
                : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-hover)] hover:text-[var(--text-primary)]'
            }`
          }
        >
          <Settings className="w-4 h-4 shrink-0" />
          {!collapsed && <span>设置与数据源</span>}
        </NavLink>

        <div className="flex items-center justify-between px-1.5 pt-1">
          {!collapsed && (
            <span className="text-[11.5px] text-[var(--text-muted)] truncate pl-1">
              {user?.username ?? 'admin'} · v0.4.1-rc.1
            </span>
          )}
          <div className="flex items-center gap-0.5">
            <IconButton
              onClick={toggleTheme}
              title={theme === 'dark' ? '切换浅色主题' : '切换深色主题'}
              aria-label="切换主题"
            >
              {theme === 'dark' ? <Sun className="w-3.5 h-3.5" /> : <Moon className="w-3.5 h-3.5" />}
            </IconButton>
            <IconButton
              onClick={() => void logout()}
              title="退出登录"
              aria-label="退出登录"
            >
              <LogOut className="w-3.5 h-3.5" />
            </IconButton>
          </div>
        </div>
      </div>
    </div>
  )

  return (
    <div className="flex h-full w-full overflow-hidden" style={{ background: 'var(--bg-canvas)' }}>
      {/* Desktop sidebar */}
      <aside
        className="hidden md:block h-full border-r shrink-0 transition-[width] duration-150"
        style={{
          width: collapsed ? 'var(--sidebar-collapsed)' : 'var(--sidebar-width)',
          background: 'var(--bg-sidebar)',
        }}
      >
        {sidebarContent}
      </aside>

      {/* Mobile sidebar drawer */}
      {mobileOpen && (
        <div
          className="fixed inset-0 z-40 md:hidden bg-black/50 flex"
          onClick={() => setMobileOpen(false)}
        >
          <aside
            className="w-[240px] h-full border-r"
            style={{ background: 'var(--bg-sidebar)' }}
            onClick={(e) => e.stopPropagation()}
          >
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main area */}
      <div className="flex-1 flex flex-col min-w-0 h-full overflow-hidden">
        {/* Mobile topbar */}
        <header
          className="md:hidden h-11 px-3 border-b flex items-center justify-between shrink-0"
          style={{ background: 'var(--bg-sidebar)' }}
        >
          <IconButton onClick={() => setMobileOpen(true)} aria-label="打开菜单">
            <Menu className="w-4 h-4" />
          </IconButton>
          <span className="font-semibold text-[13.5px]">LifeVault</span>
          <IconButton onClick={() => setCmdOpen(true)} aria-label="打开搜索">
            <Search className="w-4 h-4" />
          </IconButton>
        </header>

        <main className="flex-1 overflow-y-auto">{children}</main>
      </div>

      <CommandMenu open={cmdOpen} onClose={() => setCmdOpen(false)} />
    </div>
  )
}
