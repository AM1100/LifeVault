import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ToastProvider } from '@/hooks/useToast'
import { api } from '@/lib/api'
import { AutomationsPage } from '@/pages/AutomationsPage'
import { ActivityPage } from '@/pages/ActivityPage'
import { HealthPage } from '@/pages/HealthPage'
import { AutomationSettingsPanel } from '@/components/ui/AutomationSettingsPanel'
import type { SettingsResponse } from '@/types/api'

function renderWithProviders(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <ToastProvider>
        <MemoryRouter>{ui}</MemoryRouter>
      </ToastProvider>
    </QueryClientProvider>,
  )
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('v0.4 Frontend Pages', () => {
  it('AutomationsPage renders rules and runs zero-side-effect dry-run', async () => {
    vi.spyOn(api.automations, 'rules').mockResolvedValue([
      {
        rule_id: 'tpl_pdf_ocr',
        name: 'PDF 自动索引与按需 OCR',
        description: '新入库 PDF 完成索引并在扫描版时自动 OCR',
        enabled: false,
        dry_run: true,
        priority: 10,
        trigger: 'asset.received',
        conditions: {},
        actions: [],
        version: 1,
        cooldown_seconds: 60,
        max_executions: null,
        execution_count: 2,
        last_executed_at: null,
        last_error: null,
        created_at: '2026-12-04T00:00:00Z',
        updated_at: '2026-12-04T00:00:00Z',
      },
    ])
    const dryRunSpy = vi.spyOn(api.automations, 'dryRun').mockResolvedValue({
      rule_id: 'tpl_pdf_ocr',
      rule_version: 1,
      matched: true,
      planned_actions: [
        { ordinal: 0, action_type: 'create_ocr_job', params: {}, would_execute: true, reason: '扫描版 PDF' },
      ],
    })

    renderWithProviders(<AutomationsPage />)

    expect(await screen.findByText('PDF 自动索引与按需 OCR')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Dry-run/i }))
    await waitFor(() => expect(dryRunSpy).toHaveBeenCalledWith('tpl_pdf_ocr'))
    expect(await screen.findByText(/create_ocr_job/)).toBeInTheDocument()
  })

  it('ActivityPage renders audit events and invokes undo', async () => {
    vi.spyOn(api.activity, 'list').mockResolvedValue({
      items: [
        {
          id: 'evt-1',
          event_type: 'asset.archived',
          actor_type: 'automation_rule',
          actor_id: 'tpl_archive',
          asset_id: 'asset-1',
          operation_id: 'op-1',
          rule_id: 'tpl_archive',
          rule_version: 2,
          summary: '已将 invoice.pdf 归档至 Documents/Finance',
          details: {},
          undo_supported: true,
          undone: false,
          created_at: '2026-12-04T01:00:00Z',
        },
      ],
      total: 1,
    })
    const undoSpy = vi.spyOn(api.operations, 'undo').mockResolvedValue({
      operation_id: 'op-1',
      asset_id: 'asset-1',
      operation_type: 'archive',
      source_path: '_inbox/invoice.pdf',
      destination_path: 'Documents/Finance/invoice.pdf',
      sha256_before: 'abc',
      sha256_after: 'abc',
      actor_type: 'automation_rule',
      rule_id: 'tpl_archive',
      rule_version: 2,
      status: 'UNDONE',
      undo_supported: false,
      undo_deadline: null,
      failure_reason: null,
      created_at: '2026-12-04T01:00:00Z',
      completed_at: '2026-12-04T01:05:00Z',
    })

    renderWithProviders(<ActivityPage />)

    expect(await screen.findByText(/invoice\.pdf 归档至 Documents\/Finance/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /撤销/ }))
    await waitFor(() => expect(undoSpy).toHaveBeenCalledWith('op-1'))
  })

  it('HealthPage renders separated service states, AI budget, and active incidents', async () => {
    vi.spyOn(api.healthOverview, 'get').mockResolvedValue({
      overall_status: 'DEGRADED',
      services: [
        { name: 'SQLite WAL', status: 'HEALTHY', detail: 'ok', checked_at: '2026-12-04T01:00:00Z' },
        { name: 'agy Bridge', status: 'DEGRADED', detail: 'timeout', checked_at: '2026-12-04T01:00:00Z' },
      ],
      storage: [],
      tasks: { queued: 1, running: 0, failed: 0, stalled: 0, oldest_queued_seconds: 5 },
      ai_budget: { l2_bg_used: 4, l2_bg_limit: 50, l3_used: 1, l3_limit: 10, circuit_open: false, circuit_until: null },
      last_backup: null,
      active_incidents: [
        {
          id: 'inc-1',
          incident_key: 'agy_bridge_down',
          category: 'service',
          severity: 'WARNING',
          status: 'active',
          message: 'agy Bridge 连续超时，已降级本地检索',
          first_seen_at: '2026-12-04T01:00:00Z',
          last_seen_at: '2026-12-04T01:00:00Z',
          resolved_at: null,
        },
      ],
      recent_recoveries: [],
      checked_at: '2026-12-04T01:00:00Z',
    })

    renderWithProviders(<HealthPage />)

    expect(await screen.findByText('agy Bridge 连续超时，已降级本地检索')).toBeInTheDocument()
    expect(screen.getByText('后台 L2：4 / 50')).toBeInTheDocument()
    expect(screen.getByText('SQLite WAL')).toBeInTheDocument()
  })

  it('AutomationSettingsPanel previews L0 daily brief and saves settings', async () => {
    const baseSettings: SettingsResponse = {
      theme: 'dark',
      default_view_mode: 'list',
      exclude_patterns_global: [],
      allowed_roots: ['/vault'],
      max_file_size_mb: 50,
      index_max_workers: 1,
      version: '0.4.1',
      ai_organize_enabled: true,
      ai_auto_archive_enabled: false,
      ai_confidence_threshold: 0.8,
      ai_allow_new_subfolders: true,
      ai_max_folder_depth: 2,
      managed_top_folders: ['Documents'],
      agy_model: 'gemini-4-hydrogen-low',
      agy_l2_model: 'gemini-4-hydrogen-low',
      agy_l3_model: 'gemini-4-hydrogen-medium',
      ai_daily_bg_l2_limit: 50,
      ai_daily_l3_limit: 10,
      ai_data_policy: 'snippet',
    }
    vi.spyOn(api.notifications, 'briefPreview').mockResolvedValue({
      date_local: '2026-12-04',
      timezone: 'Asia/Singapore',
      text: '【LifeVault 每日资产简报】\n今日新增：3 份',
      stats: {},
    })
    const updateSpy = vi.spyOn(api.settings, 'update').mockResolvedValue(baseSettings)

    renderWithProviders(<AutomationSettingsPanel settings={baseSettings} />)

    fireEvent.click(screen.getByRole('button', { name: /预览简报/ }))
    expect(await screen.findByText(/今日新增：3 份/)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /保存策略/ }))
    await waitFor(() => expect(updateSpy).toHaveBeenCalled())
  })
})
