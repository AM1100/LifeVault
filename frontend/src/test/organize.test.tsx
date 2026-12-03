import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router-dom'
import type { ReactNode } from 'react'
import { AppShell } from '@/components/layout/AppShell'
import { AssetOrganizePanel } from '@/components/ui/AssetOrganizePanel'
import { OrganizeSettingsPanel } from '@/components/ui/OrganizeSettingsPanel'
import { AuthProvider } from '@/hooks/useAuth'
import { ThemeProvider } from '@/hooks/useTheme'
import { ToastProvider } from '@/hooks/useToast'
import { setCsrfToken } from '@/lib/api'
import { AssetsPage } from '@/pages/AssetsPage'
import { InboxPage } from '@/pages/InboxPage'
import type { AssetSummary, OrganizeLog, SettingsResponse } from '@/types/api'

const asset: AssetSummary = {
  id: 'asset-1',
  source_id: 'managed',
  filename: '课程整理.md',
  relative_path: '_inbox/课程整理.md',
  directory: '_inbox',
  extension: '.md',
  mime_type: 'text/markdown',
  category: 'notes',
  size_bytes: 135,
  sha256: 'abc',
  modified_at: '2026-12-04T12:00:00Z',
  index_status: 'indexed',
  extraction_status: 'ok',
  has_thumbnail: false,
  deletable: true,
  tags: [],
  summary: null,
  summary_source: 'none',
  organize_status: 'pending_review',
  suggested_folder: 'Study/课程',
  suggested_tags: ['课程'],
  suggested_summary: '课程计划和读书笔记',
  organize_confidence: 0.87,
  organize_reason: '内容属于学习笔记',
  organize_error: null,
  organized_at: null,
}

const tree = {
  items: [
    {
      path: '', name: 'Uploads', count: 1, source_id: 'managed', source_name: 'Uploads', root_path: '/vault-uploads', managed: true,
      children: [{
        path: 'Study', name: 'Study', count: 1,
        children: [{ path: 'Study/课程', name: '课程', count: 1, children: [] }],
      }],
    },
    { path: '', name: '原始文件', count: 2, source_id: 'read-only', source_name: '原始文件', root_path: '/vault', managed: false, children: [] },
  ],
}

const paginated = (items: AssetSummary[]) => ({ items, total: items.length, page: 1, page_size: 25 })

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
}

function stubApi(handler: (url: URL, request: RequestInit) => Response | undefined) {
  const fetchMock = vi.fn(async (input: string, request: RequestInit) => {
    const url = new URL(input, 'http://lifevault.test')
    const routed = handler(url, request)
    if (routed) return routed
    if (url.pathname === '/api/v1/auth/me') return json({ user: { username: 'admin' }, csrf_token: 'organize-test-token' })
    if (url.pathname === '/api/v1/folders/tree') return json(tree)
    if (url.pathname === '/api/v1/tags') return json({ items: [] })
    return json({ error: { message: `Unexpected ${request.method} ${url.pathname}` } }, 500)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function renderPage(children: ReactNode, path = '/') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 10_000 } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <ThemeProvider>
          <AuthProvider>
            <ToastProvider>{children}</ToastProvider>
          </AuthProvider>
        </ThemeProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function CurrentLocation() {
  const location = useLocation()
  return <output aria-label="当前地址">{location.pathname}{location.search}</output>
}

beforeEach(() => setCsrfToken('organize-test-token'))
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  setCsrfToken(null)
})

describe('智能收件箱', () => {
  it('loads pending items, toggles failed items, and archives with edited suggestions using CSRF', async () => {
    let archived = false
    const failure = { ...asset, id: 'asset-2', filename: '扫描件.pdf', organize_status: 'failed' as const, organize_error: 'Bridge timed out' }
    const calls = stubApi((url, request) => {
      if (url.pathname.endsWith('/organize/inbox')) {
        const items = archived ? [] : [asset]
        return json(paginated(url.searchParams.get('include_failed') === 'true' ? [...items, failure] : items))
      }
      if (url.pathname.endsWith('/organize/assets/asset-1/accept') && request.method === 'POST') {
        archived = true
        return json(asset)
      }
    })

    renderPage(<InboxPage />, '/inbox')
    expect(await screen.findByText('87%', { exact: false })).toBeInTheDocument()
    expect(screen.getByText('Study/课程')).toBeInTheDocument()
    expect(screen.getByText('AI · 课程')).toBeInTheDocument()
    expect(screen.getByText('课程计划和读书笔记')).toBeInTheDocument()
    expect(screen.getByText('内容属于学习笔记')).toBeInTheDocument()
    expect(screen.queryByText(failure.filename)).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('checkbox', { name: '包含分析失败' }))
    expect(await screen.findByText('Bridge timed out')).toBeInTheDocument()
    const row = screen.getByRole('link', { name: asset.filename }).closest('li')!
    fireEvent.click(within(row).getByRole('button', { name: '修改后归档' }))
    const dialog = screen.getByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText('目标目录'), { target: { value: 'Notes/课程' } })
    fireEvent.change(within(dialog).getByLabelText('标签（用逗号分隔）'), { target: { value: '学习,课程，学习' } })
    fireEvent.change(within(dialog).getByLabelText('摘要'), { target: { value: '手动更新摘要' } })
    fireEvent.click(within(dialog).getByRole('button', { name: '确认归档' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() => expect(screen.queryByText(asset.filename)).not.toBeInTheDocument())
    const request = calls.mock.calls.find(([url]) => url.endsWith('/asset-1/accept'))?.[1]
    expect(request?.method).toBe('POST')
    expect(new Headers(request?.headers).get('X-CSRF-Token')).toBe('organize-test-token')
    expect(JSON.parse(String(request?.body))).toEqual({ target_folder: 'Notes/课程', tags: ['学习', '课程'], summary: '手动更新摘要' })
  })

  it('submits one-click acceptance, reanalysis, ignore, and batch analysis to their routes', async () => {
    const paths: string[] = []
    const calls = stubApi((url, request) => {
      if (url.pathname.endsWith('/organize/inbox')) return json(paginated([asset]))
      if (url.pathname.includes('/organize/') && request.method === 'POST') {
        paths.push(url.pathname)
        return json(url.pathname.endsWith('/analyze') ? { id: 'job-1' } : asset, url.pathname.endsWith('/analyze') ? 202 : 200)
      }
      if (url.pathname.endsWith('/jobs/job-1')) return json({ id: 'job-1', status: 'completed' })
    })
    renderPage(<InboxPage />, '/inbox')
    const actionNames = ['一键采纳', '重新分析', '留在收件箱', '批量分析收件箱']

    for (const [index, name] of actionNames.entries()) {
      await waitFor(() => expect(screen.getByRole('button', { name })).toBeEnabled())
      fireEvent.click(screen.getByRole('button', { name }))
      await waitFor(() => expect(paths).toHaveLength(index + 1))
    }

    expect(paths).toEqual([
      '/api/v1/organize/assets/asset-1/accept',
      '/api/v1/organize/assets/asset-1/analyze',
      '/api/v1/organize/assets/asset-1/ignore',
      '/api/v1/organize/batch/analyze',
    ])
    expect(calls.mock.calls.find(([url]) => url.endsWith('/asset-1/accept'))?.[1].body).toBeUndefined()
  })
})

describe('目录和资产', () => {
  it('shows a live pending count and expands managed folders with encoded asset links', async () => {
    const calls = stubApi((url) => {
      if (url.pathname.endsWith('/organize/inbox')) return json(paginated([asset]))
    })
    renderPage(<AppShell><CurrentLocation /></AppShell>)
    expect(await screen.findByRole('link', { name: '智能收件箱，1 项待审核' })).toBeInTheDocument()
    expect(calls.mock.calls.some(([url]) => url.includes('include_failed=false'))).toBe(true)
    expect(await screen.findByTitle('只读 · /vault')).toHaveAttribute('href', '/assets?source_id=read-only')
    fireEvent.click(screen.getByRole('button', { name: '展开 Uploads' }))
    fireEvent.click(screen.getByRole('button', { name: '展开 Study' }))
    const folder = screen.getByRole('link', { name: '课程 1' })
    fireEvent.click(folder)
    const location = new URL(screen.getByLabelText('当前地址').textContent!, 'http://lifevault.test')
    expect(location.pathname).toBe('/assets')
    expect(location.searchParams.get('source_id')).toBe('managed')
    expect(location.searchParams.get('directory_prefix')).toBe('Study/课程')
    expect(folder).toHaveAttribute('aria-current', 'page')
  })

  it('forwards URL filters and renders summaries and AI tag provenance', async () => {
    const calls = stubApi((url) => {
      if (url.pathname === '/api/v1/assets') {
        return json(paginated([{
          ...asset,
          summary: '正式归档摘要',
          tags: [
            { id: '1', name: 'AI 分类', source: 'ai', color: '#333333' },
            { id: '2', name: '手动分类', source: 'manual', color: '#333333' },
          ],
        }]))
      }
    })
    renderPage(<><AssetsPage /><CurrentLocation /></>, '/assets?source_id=managed&directory_prefix=Study%2F%E8%AF%BE%E7%A8%8B&organize_status=pending_review')
    expect(await screen.findByText('正式归档摘要')).toBeInTheDocument()
    expect(screen.getByTitle('AI 标签')).toBeInTheDocument()
    expect(screen.getByText('手动分类')).toBeInTheDocument()
    const url = calls.mock.calls.find(([path]) => path.startsWith('/api/v1/assets?'))?.[0]
    const filters = new URL(url!, 'http://lifevault.test').searchParams
    expect(filters.get('source_id')).toBe('managed')
    expect(filters.get('directory_prefix')).toBe('Study/课程')
    expect(filters.get('organize_status')).toBe('pending_review')
    fireEvent.click(screen.getByRole('button', { name: '清除目录筛选' }))
    expect(screen.getByLabelText('当前地址')).toHaveTextContent('/assets?organize_status=pending_review')
  })

  it('loads the move timeline and undoes a managed move, while protecting read-only assets', async () => {
    const archivedPath = 'Study/课程/课程整理.md'
    const move: OrganizeLog = {
      id: 'log-1', asset_id: asset.id, action: 'auto_move', from_path: asset.relative_path, to_path: archivedPath,
      created_at: '2026-12-04T12:00:00Z', operator: 'ai', confidence: 0.87, reason: '内容属于学习笔记',
    }
    let undone = false
    const calls = stubApi((url, request) => {
      if (url.pathname.endsWith('/logs')) {
        return json({ items: undone ? [{ ...move, id: 'log-2', action: 'undo', from_path: archivedPath, to_path: asset.relative_path }, move] : [move] })
      }
      if (url.pathname.endsWith('/undo') && request.method === 'POST') {
        undone = true
        return json(asset)
      }
    })

    renderPage(
      <>
        <AssetOrganizePanel asset={{ ...asset, relative_path: archivedPath, organize_status: 'auto_organized', summary: '归档摘要', summary_source: 'ai' }} />
        <AssetOrganizePanel asset={{ ...asset, id: 'read-only-asset', deletable: false }} />
      </>,
    )
    expect(await screen.findByText('自动归档')).toBeInTheDocument()
    expect(screen.getByText('归档摘要')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: '重新 AI 分析' })).toHaveLength(1)
    expect(calls.mock.calls.some(([url]) => url.includes('read-only-asset'))).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: '一键撤销归档' }))
    expect(await screen.findByText('撤销归档')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '一键撤销归档' })).not.toBeInTheDocument()
  })
})

describe('整理设置', () => {
  it('checks actual bridge responses and patches all organize preferences', async () => {
    const settings: SettingsResponse = {
      theme: 'dark', default_view_mode: 'list', exclude_patterns_global: [], allowed_roots: [],
      max_file_size_mb: 50, index_max_workers: 1, version: '0.2.1', ai_organize_enabled: true,
      ai_auto_archive_enabled: true, ai_confidence_threshold: 0.8, ai_allow_new_subfolders: true,
      ai_max_folder_depth: 2, managed_top_folders: ['Documents', 'Study'], agy_model: 'gemini-4-hydrogen-medium',
    }
    let healthChecks = 0
    const calls = stubApi((url, request) => {
      if (url.pathname.endsWith('/organize/health')) {
        healthChecks += 1
        return json(healthChecks === 1
          ? { configured: true, reachable: true, ok: true, agy_version: '1.2.3', default_model: 'bridge-model' }
          : { configured: true, reachable: false, ok: false, agy_version: null, default_model: null, error: 'Bridge timed out' })
      }
      if (url.pathname.endsWith('/settings') && request.method === 'PATCH') {
        return json({ ...settings, ...JSON.parse(String(request.body)) })
      }
    })
    renderPage(<OrganizeSettingsPanel settings={settings} />, '/settings')
    const check = screen.getByRole('button', { name: '检测 agy 连接' })
    expect(healthChecks).toBe(0)
    fireEvent.click(check)
    expect(await screen.findByText('连接正常')).toBeInTheDocument()
    expect(screen.getByText('agy 版本 1.2.3')).toBeInTheDocument()
    expect(screen.getByText('桥接默认模型 bridge-model')).toBeInTheDocument()
    fireEvent.click(check)
    expect(await screen.findByText('Bridge timed out')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('checkbox', { name: '自动归档高置信度文件' }))
    fireEvent.change(screen.getByLabelText('自动归档置信度阈值（%）'), { target: { value: '91' } })
    fireEvent.change(screen.getByLabelText('最大目录深度'), { target: { value: '3' } })
    fireEvent.change(screen.getByLabelText('托管顶级目录（用逗号分隔）'), { target: { value: 'Documents,Notes' } })
    fireEvent.change(screen.getByLabelText('L2 默认模型（分类 / 意图 / 摘要 / 标签）'), {
      target: { value: 'gemini-4-hydrogen-low' },
    })
    fireEvent.change(screen.getByLabelText('L3 复杂任务模型（多文档问答 / 跨文档分析）'), {
      target: { value: 'gemini-4-hydrogen-medium' },
    })
    fireEvent.click(screen.getByRole('button', { name: '保存整理设置' }))

    expect(await screen.findByText('智能整理设置已保存')).toBeInTheDocument()
    const request = calls.mock.calls.find(([path]) => path.endsWith('/settings'))?.[1]
    expect(JSON.parse(String(request?.body))).toEqual({
      ai_organize_enabled: true,
      ai_auto_archive_enabled: false,
      ai_confidence_threshold: 0.91,
      ai_allow_new_subfolders: true,
      ai_max_folder_depth: 3,
      managed_top_folders: ['Documents', 'Notes'],
      agy_model: 'gemini-4-hydrogen-low',
      agy_l2_model: 'gemini-4-hydrogen-low',
      agy_l3_model: 'gemini-4-hydrogen-medium',
    })
  })
})
