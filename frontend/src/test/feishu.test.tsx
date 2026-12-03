import { describe, expect, it, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { FeishuSettingsPanel } from '@/components/ui/FeishuSettingsPanel'
import { ToastProvider } from '@/hooks/useToast'
import { api } from '@/lib/api'

function renderPanel() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <ToastProvider>
        <MemoryRouter>
          <FeishuSettingsPanel />
        </MemoryRouter>
      </ToastProvider>
    </QueryClientProvider>,
  )
}

describe('FeishuSettingsPanel', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('renders live status, masked credentials, logs and saves non-secret preferences', async () => {
    vi.spyOn(api.feishu, 'status').mockResolvedValue({
      effective_enabled: true,
      state: 'connected',
      deploy_enabled: true,
      app_id_configured: true,
      app_secret_configured: true,
      allowed_chat_count: 1,
      allowed_open_id_count: 1,
      last_connected_at: '2026-12-04T03:00:00Z',
      last_event_at: '2026-12-04T03:05:00Z',
      last_error_code: null,
      last_error_message: null,
      queued_events: 0,
    })
    vi.spyOn(api.feishu, 'settings').mockResolvedValue({
      feishu_enabled_override: true,
      auto_archive_reply: true,
      save_text_as_note: false,
      max_return_file_mb: 20,
      effective_enabled: true,
      deploy_enabled: true,
    })
    vi.spyOn(api.feishu, 'logs').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 10,
      items: [
        {
          id: 'log-1',
          direction: 'inbound',
          chat_id_masked: '••••5292',
          open_id_masked: '••••1234',
          message_type: 'file',
          intent: 'ingest_file',
          asset_id: 'asset-1',
          filename: 'invoice.pdf',
          status: 'ok',
          error_message: null,
          created_at: '2026-12-04T03:05:00Z',
        },
      ],
    })
    const updateSpy = vi.spyOn(api.feishu, 'updateSettings').mockResolvedValue({
      feishu_enabled_override: true,
      auto_archive_reply: true,
      save_text_as_note: true,
      max_return_file_mb: 25,
      effective_enabled: true,
      deploy_enabled: true,
    })

    renderPanel()

    expect(await screen.findByText('已连接')).toBeTruthy()
    expect(screen.getByText(/已锁定 1 个私聊会话/)).toBeTruthy()
    expect(screen.getByText('invoice.pdf')).toBeTruthy()

    const maxInput = screen.getByLabelText(/最大回传体积/)
    fireEvent.change(maxInput, { target: { value: '25' } })
    fireEvent.click(screen.getByRole('button', { name: '保存飞书设置' }))

    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledWith({
        feishu_enabled_override: true,
        auto_archive_reply: true,
        save_text_as_note: false,
        max_return_file_mb: 25,
      })
    })
  })
})
