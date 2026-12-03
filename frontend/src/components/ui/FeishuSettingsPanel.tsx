import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDownLeft, ArrowUpRight, MessageSquare, RefreshCw, ShieldCheck } from 'lucide-react'
import { Badge, Button, Input } from '@/components/ui/Primitives'
import { useToast } from '@/hooks/useToast'
import { api } from '@/lib/api'
import { formatCompactDate, formatDateTime } from '@/lib/format'
import type { FeishuConnectionState, FeishuSettings, FeishuSettingsPatch } from '@/types/api'

const STATE_META: Record<
  FeishuConnectionState,
  { label: string; tone: 'success' | 'warning' | 'danger' | 'accent' | 'neutral' }
> = {
  connected: { label: '已连接', tone: 'success' },
  connecting: { label: '连接中', tone: 'accent' },
  reconnecting: { label: '重连中', tone: 'warning' },
  disabled: { label: '未启用', tone: 'neutral' },
  misconfigured: { label: '配置不完整', tone: 'danger' },
  stopping: { label: '正在停止', tone: 'neutral' },
}

const INTENT_LABELS: Record<string, string> = {
  search_and_send: '找文件回传',
  select_candidate: '序号选文件',
  qa_with_citations: '库内问答',
  undo_last: '撤销归档',
  confirm_pending: '确认归档',
  system_status: '系统状态',
  recent_files: '最近文件',
  save_note: '保存备忘',
  ingest_file: '文件入库',
  receive_attachment: '文件入库',
  clear_session: '清空会话',
  reset_session: '清空会话',
}

export function FeishuSettingsPanel() {
  const queryClient = useQueryClient()
  const { toast } = useToast()

  const statusQuery = useQuery({
    queryKey: ['feishu-status'],
    queryFn: () => api.feishu.status(),
    refetchInterval: 10_000,
    retry: false,
  })

  const settingsQuery = useQuery({
    queryKey: ['feishu-settings'],
    queryFn: () => api.feishu.settings(),
    retry: false,
  })

  const logsQuery = useQuery({
    queryKey: ['feishu-logs'],
    queryFn: () => api.feishu.logs({ page: 1, page_size: 10 }),
    refetchInterval: 15_000,
    retry: false,
  })

  const [draft, setDraft] = useState<{
    enabled: boolean
    autoArchiveReply: boolean
    saveTextAsNote: boolean
    maxReturnMb: string
  } | null>(null)

  useEffect(() => {
    if (!settingsQuery.data) return
    const s = settingsQuery.data
    setDraft({
      enabled: s.feishu_enabled_override ?? s.deploy_enabled,
      autoArchiveReply: s.auto_archive_reply,
      saveTextAsNote: s.save_text_as_note,
      maxReturnMb: String(s.max_return_file_mb),
    })
  }, [settingsQuery.data])

  const saveMutation = useMutation({
    mutationFn: (patch: FeishuSettingsPatch) => api.feishu.updateSettings(patch),
    onSuccess: (updated: FeishuSettings) => {
      queryClient.setQueryData(['feishu-settings'], updated)
      void queryClient.invalidateQueries({ queryKey: ['feishu-status'] })
      toast('飞书助手设置已保存', 'success')
    },
    onError: (err) => toast(err instanceof Error ? err.message : '保存失败', 'error'),
  })

  const onSave = () => {
    if (!draft) return
    const parsedMb = Math.round(Number(draft.maxReturnMb))
    if (!Number.isFinite(parsedMb) || parsedMb < 1 || parsedMb > 30) {
      toast('最大回传文件体积须在 1 到 30 MiB 之间', 'error')
      return
    }
    saveMutation.mutate({
      feishu_enabled_override: draft.enabled,
      auto_archive_reply: draft.autoArchiveReply,
      save_text_as_note: draft.saveTextAsNote,
      max_return_file_mb: parsedMb,
    })
  }

  const status = statusQuery.data
  const stateInfo = status ? STATE_META[status.state] ?? STATE_META.disabled : STATE_META.disabled
  const logs = logsQuery.data?.items ?? []

  return (
    <section
      className="rounded-lg border p-4 space-y-4"
      style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
    >
      {/* Header + Live Status */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <MessageSquare className="w-4 h-4 text-[var(--accent)]" />
          <div>
            <h2 className="text-[13.5px] font-semibold">飞书文件助手</h2>
            <p className="text-[11.5px] text-[var(--text-muted)]">
              官方 WebSocket 长连接 · 零公网暴露 · 单用户白名单
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Badge tone={stateInfo.tone}>{stateInfo.label}</Badge>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              void statusQuery.refetch()
              void logsQuery.refetch()
            }}
          >
            <RefreshCw className="w-3.5 h-3.5" />
            刷新
          </Button>
        </div>
      </div>

      {/* Masked Credential & Connection Metadata */}
      {status && (
        <div
          className="rounded-md border px-3 py-2.5 text-[12px] space-y-1.5"
          style={{ background: 'var(--bg-canvas)', borderColor: 'var(--border-subtle)' }}
        >
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[var(--text-secondary)]">
            <span className="inline-flex items-center gap-1">
              <ShieldCheck className="w-3.5 h-3.5 text-[var(--text-muted)]" />
              App ID：{status.app_id_configured ? '已配置（环境变量）' : '未配置'}
            </span>
            <span>
              App Secret：{status.app_secret_configured ? '已配置（仅服务端环境变量，不回显）' : '未配置'}
            </span>
            <span>
              白名单：已锁定 {status.allowed_chat_count} 个私聊会话
              {status.allowed_open_id_count > 0 ? ` · ${status.allowed_open_id_count} 个用户` : ''}
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11.5px] text-[var(--text-muted)]">
            <span>环境变量总开关：{status.deploy_enabled ? '开启' : '关闭'}</span>
            {status.last_connected_at && <span>最近连接：{formatDateTime(status.last_connected_at)}</span>}
            {status.last_event_at && <span>最近消息：{formatCompactDate(status.last_event_at)}</span>}
          </div>
          {status.last_error_message && (
            <div className="text-[11.5px] text-[var(--danger)]">
              最近异常：{status.last_error_message}
            </div>
          )}
        </div>
      )}

      {/* Non-Secret Preferences */}
      {draft && (
        <div className="space-y-3">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-[12.5px]">
            <label className="flex items-center justify-between gap-2 px-3 py-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-canvas)]">
              <span>启用飞书助手</span>
              <input
                type="checkbox"
                checked={draft.enabled}
                onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })}
                className="accent-[var(--accent)]"
              />
            </label>
            <label className="flex items-center justify-between gap-2 px-3 py-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-canvas)]">
              <span>自动归档完成后回推结果</span>
              <input
                type="checkbox"
                checked={draft.autoArchiveReply}
                onChange={(e) => setDraft({ ...draft, autoArchiveReply: e.target.checked })}
                className="accent-[var(--accent)]"
              />
            </label>
            <label className="flex items-center justify-between gap-2 px-3 py-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-canvas)]">
              <span>显式备忘文本存为笔记</span>
              <input
                type="checkbox"
                checked={draft.saveTextAsNote}
                onChange={(e) => setDraft({ ...draft, saveTextAsNote: e.target.checked })}
                className="accent-[var(--accent)]"
              />
            </label>
            <div className="flex items-center justify-between gap-2 px-3 py-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-canvas)]">
              <label htmlFor="feishu-max-return-mb" className="text-[12.5px] shrink-0">
                最大回传体积（MiB）
              </label>
              <Input
                id="feishu-max-return-mb"
                type="number"
                min={1}
                max={30}
                value={draft.maxReturnMb}
                onChange={(e) => setDraft({ ...draft, maxReturnMb: e.target.value })}
                className="w-20 h-7 text-right font-mono text-[12px]"
              />
            </div>
          </div>

          <div className="flex justify-end">
            <Button size="sm" variant="primary" disabled={saveMutation.isPending} onClick={onSave}>
              保存飞书设置
            </Button>
          </div>
        </div>
      )}

      {/* Recent Interaction & File Logs */}
      <div className="space-y-2 pt-1 border-t border-[var(--border-subtle)]">
        <div className="flex items-center justify-between">
          <h3 className="text-[12px] font-medium text-[var(--text-secondary)]">最近飞书交互记录</h3>
          <span className="text-[11px] text-[var(--text-muted)]">
            共 {logsQuery.data?.total ?? 0} 条
          </span>
        </div>
        {logs.length === 0 ? (
          <div className="py-4 text-center text-[12px] text-[var(--text-muted)]">
            暂无飞书交互记录
          </div>
        ) : (
          <div className="rounded-md border border-[var(--border-subtle)] divide-y overflow-hidden">
            {logs.map((item) => (
              <div
                key={item.id}
                className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-[12px]"
                style={{ background: 'var(--bg-canvas)' }}
              >
                <div className="flex items-center gap-2 min-w-0 flex-1">
                  {item.direction === 'inbound' ? (
                    <ArrowDownLeft className="w-3.5 h-3.5 text-[var(--accent)] shrink-0" />
                  ) : (
                    <ArrowUpRight className="w-3.5 h-3.5 text-[var(--text-muted)] shrink-0" />
                  )}
                  <span className="font-medium shrink-0">
                    {item.intent ? (INTENT_LABELS[item.intent] ?? item.intent) : item.message_type}
                  </span>
                  {item.filename && item.asset_id ? (
                    <Link
                      to={`/assets/${item.asset_id}`}
                      className="truncate text-[var(--text-secondary)] hover:text-[var(--accent)]"
                    >
                      {item.filename}
                    </Link>
                  ) : item.filename ? (
                    <span className="truncate text-[var(--text-secondary)]">{item.filename}</span>
                  ) : null}
                  {item.error_message && (
                    <span className="truncate text-[11px] text-[var(--danger)]">{item.error_message}</span>
                  )}
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <Badge
                    tone={
                      item.status === 'ok' || item.status === 'succeeded'
                        ? 'success'
                        : item.status === 'failed' || item.status === 'error'
                          ? 'danger'
                          : 'neutral'
                    }
                  >
                    {item.status}
                  </Badge>
                  <span className="text-[11px] text-[var(--text-muted)]">
                    {formatCompactDate(item.created_at)}
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  )
}
