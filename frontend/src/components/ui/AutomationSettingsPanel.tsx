import { useEffect, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Bell, Eye, Save, Send, SlidersHorizontal } from 'lucide-react'
import { api } from '@/lib/api'
import { useToast } from '@/hooks/useToast'
import type { AutomationSettingsExtension, DailyBriefPreview, SettingsResponse } from '@/types/api'
import { Button, Input } from '@/components/ui/Primitives'

interface Props {
  settings: SettingsResponse
}

export function AutomationSettingsPanel({ settings }: Props) {
  const queryClient = useQueryClient()
  const { toast } = useToast()

  const [bgL2Limit, setBgL2Limit] = useState(String(settings.ai_daily_bg_l2_limit ?? 50))
  const [l3Limit, setL3Limit] = useState(String(settings.ai_daily_l3_limit ?? 10))
  const [dataPolicy, setDataPolicy] = useState<NonNullable<AutomationSettingsExtension['ai_data_policy']>>(
    settings.ai_data_policy ?? 'snippet',
  )
  const [notifyEnabled, setNotifyEnabled] = useState(settings.notify_enabled ?? true)
  const [quietStart, setQuietStart] = useState(settings.notify_quiet_start ?? '23:00')
  const [quietEnd, setQuietEnd] = useState(settings.notify_quiet_end ?? '08:00')
  const [quietCritical, setQuietCritical] = useState(settings.notify_quiet_allow_critical ?? true)
  const [cooldownMin, setCooldownMin] = useState(String(settings.notify_cooldown_minutes ?? 60))
  const [timezone, setTimezone] = useState(settings.notify_timezone ?? 'Asia/Singapore')
  const [briefEnabled, setBriefEnabled] = useState(settings.daily_brief_enabled ?? true)
  const [briefTime, setBriefTime] = useState(settings.daily_brief_time ?? '20:30')
  const [warnPct, setWarnPct] = useState(String(settings.disk_warn_free_pct ?? 20))
  const [critPct, setCritPct] = useState(String(settings.disk_crit_free_pct ?? 10))
  const [retentionDays, setRetentionDays] = useState(String(settings.audit_retention_days ?? 180))
  const [briefPreview, setBriefPreview] = useState<DailyBriefPreview | null>(null)

  useEffect(() => {
    setBgL2Limit(String(settings.ai_daily_bg_l2_limit ?? 50))
    setL3Limit(String(settings.ai_daily_l3_limit ?? 10))
    setDataPolicy(settings.ai_data_policy ?? 'snippet')
    setNotifyEnabled(settings.notify_enabled ?? true)
    setQuietStart(settings.notify_quiet_start ?? '23:00')
    setQuietEnd(settings.notify_quiet_end ?? '08:00')
    setQuietCritical(settings.notify_quiet_allow_critical ?? true)
    setCooldownMin(String(settings.notify_cooldown_minutes ?? 60))
    setTimezone(settings.notify_timezone ?? 'Asia/Singapore')
    setBriefEnabled(settings.daily_brief_enabled ?? true)
    setBriefTime(settings.daily_brief_time ?? '20:30')
    setWarnPct(String(settings.disk_warn_free_pct ?? 20))
    setCritPct(String(settings.disk_crit_free_pct ?? 10))
    setRetentionDays(String(settings.audit_retention_days ?? 180))
  }, [settings])

  const saveMutation = useMutation({
    mutationFn: () =>
      api.settings.update({
        ai_daily_bg_l2_limit: Math.max(0, Number(bgL2Limit) || 50),
        ai_daily_l3_limit: Math.max(0, Number(l3Limit) || 10),
        ai_data_policy: dataPolicy,
        notify_enabled: notifyEnabled,
        notify_quiet_start: quietStart,
        notify_quiet_end: quietEnd,
        notify_quiet_allow_critical: quietCritical,
        notify_cooldown_minutes: Math.max(1, Number(cooldownMin) || 60),
        notify_timezone: timezone.trim() || 'Asia/Singapore',
        daily_brief_enabled: briefEnabled,
        daily_brief_time: briefTime,
        disk_warn_free_pct: Math.max(5, Math.min(80, Number(warnPct) || 20)),
        disk_crit_free_pct: Math.max(1, Math.min(50, Number(critPct) || 10)),
        audit_retention_days: Math.max(30, Number(retentionDays) || 180),
      }),
    onSuccess: () => {
      toast('已保存自动化、预算与通知配置', 'success')
      void queryClient.invalidateQueries({ queryKey: ['settings'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '保存配置失败', 'error'),
  })

  const previewBriefMutation = useMutation({
    mutationFn: () => api.notifications.briefPreview(),
    onSuccess: (res) => setBriefPreview(res),
    onError: (err) => toast(err instanceof Error ? err.message : '生成简报预览失败', 'error'),
  })

  const sendBriefMutation = useMutation({
    mutationFn: () => api.notifications.briefSend(),
    onSuccess: () => toast('已加入通知队列，稍后推送至白名单飞书会话', 'success'),
    onError: (err) => toast(err instanceof Error ? err.message : '发送简报失败', 'error'),
  })

  return (
    <section
      className="rounded-lg border p-4 space-y-4"
      style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <SlidersHorizontal className="w-4 h-4 text-[var(--accent)]" />
          <div>
            <h2 className="text-[13.5px] font-semibold">自动化预算、通知降噪与监控阈值</h2>
            <p className="text-[11.5px] text-[var(--text-muted)]">
              独立控制后台 AI 每日上限、外部数据授权级别、飞书静默时段、每日简报（L0）与磁盘告警阈值
            </p>
          </div>
        </div>
        <Button size="sm" variant="primary" disabled={saveMutation.isPending} onClick={() => saveMutation.mutate()}>
          <Save className="w-3.5 h-3.5" /> 保存策略
        </Button>
      </div>

      {/* AI Budget & Data Policy */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-[12px]">
        <div>
          <label className="block text-[11.5px] text-[var(--text-muted)] mb-1">后台 L2 每日上限</label>
          <Input type="number" min={0} value={bgL2Limit} onChange={(e) => setBgL2Limit(e.target.value)} />
        </div>
        <div>
          <label className="block text-[11.5px] text-[var(--text-muted)] mb-1">L3 复杂问答每日上限</label>
          <Input type="number" min={0} value={l3Limit} onChange={(e) => setL3Limit(e.target.value)} />
        </div>
        <div>
          <label className="block text-[11.5px] text-[var(--text-muted)] mb-1">外部 AI 数据授权策略</label>
          <select
            aria-label="外部 AI 数据授权策略"
            value={dataPolicy}
            onChange={(e) =>
              setDataPolicy(e.target.value as NonNullable<AutomationSettingsExtension['ai_data_policy']>)
            }
            className="w-full h-8 px-2.5 rounded-md border text-[12px]"
            style={{ background: 'var(--bg-base)', borderColor: 'var(--border-subtle)' }}
          >
            <option value="deny">禁止外发（仅本地 L0/L1）</option>
            <option value="metadata_only">仅允许元数据（文件名/类型）</option>
            <option value="snippet">允许必要正文片段（默认）</option>
            <option value="explicit_once">仅限用户单次明确授权</option>
          </select>
        </div>
      </div>

      {/* Notification & Daily Brief */}
      <div className="border-t pt-3 space-y-3 text-[12px]" style={{ borderColor: 'var(--border-subtle)' }}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-3">
            <label className="inline-flex items-center gap-1.5 cursor-pointer">
              <input
                type="checkbox"
                checked={notifyEnabled}
                onChange={(e) => setNotifyEnabled(e.target.checked)}
              />
              <Bell className="w-3.5 h-3.5 text-[var(--accent)]" />
              <span>启用飞书主动通知</span>
            </label>
            <label className="inline-flex items-center gap-1.5 cursor-pointer">
              <input
                type="checkbox"
                checked={briefEnabled}
                onChange={(e) => setBriefEnabled(e.target.checked)}
              />
              <span>启用每日资产简报（L0）</span>
            </label>
            <label className="inline-flex items-center gap-1.5 cursor-pointer">
              <input
                type="checkbox"
                checked={quietCritical}
                onChange={(e) => setQuietCritical(e.target.checked)}
              />
              <span>静默时段允许 CRITICAL 告警</span>
            </label>
          </div>
          <div className="flex items-center gap-1.5">
            <Button
              size="sm"
              variant="ghost"
              disabled={previewBriefMutation.isPending}
              onClick={() => previewBriefMutation.mutate()}
            >
              <Eye className="w-3.5 h-3.5" /> 预览简报
            </Button>
            <Button
              size="sm"
              variant="secondary"
              disabled={sendBriefMutation.isPending}
              onClick={() => sendBriefMutation.mutate()}
            >
              <Send className="w-3.5 h-3.5" /> 推送今日简报
            </Button>
          </div>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5">
          <div>
            <label className="block text-[11px] text-[var(--text-muted)] mb-1">静默开始</label>
            <Input value={quietStart} onChange={(e) => setQuietStart(e.target.value)} placeholder="23:00" />
          </div>
          <div>
            <label className="block text-[11px] text-[var(--text-muted)] mb-1">静默结束</label>
            <Input value={quietEnd} onChange={(e) => setQuietEnd(e.target.value)} placeholder="08:00" />
          </div>
          <div>
            <label className="block text-[11px] text-[var(--text-muted)] mb-1">简报时间</label>
            <Input value={briefTime} onChange={(e) => setBriefTime(e.target.value)} placeholder="20:30" />
          </div>
          <div>
            <label className="block text-[11px] text-[var(--text-muted)] mb-1">冷却（分钟）</label>
            <Input type="number" min={1} value={cooldownMin} onChange={(e) => setCooldownMin(e.target.value)} />
          </div>
          <div>
            <label className="block text-[11px] text-[var(--text-muted)] mb-1">时区</label>
            <Input value={timezone} onChange={(e) => setTimezone(e.target.value)} placeholder="Asia/Singapore" />
          </div>
        </div>

        {briefPreview && (
          <div
            className="rounded-md border p-3 space-y-1 text-[12px]"
            style={{ background: 'var(--bg-base)', borderColor: 'var(--border-subtle)' }}
          >
            <div className="flex items-center justify-between text-[11px] text-[var(--text-muted)]">
              <span>L0 简报预览 · {briefPreview.date_local} ({briefPreview.timezone})</span>
              <button type="button" onClick={() => setBriefPreview(null)} className="hover:underline">
                关闭
              </button>
            </div>
            <pre className="whitespace-pre-wrap font-mono text-[11.5px] leading-relaxed">
              {briefPreview.text}
            </pre>
          </div>
        )}
      </div>

      {/* Disk Thresholds & Audit Retention */}
      <div
        className="border-t pt-3 grid grid-cols-1 sm:grid-cols-3 gap-3 text-[12px]"
        style={{ borderColor: 'var(--border-subtle)' }}
      >
        <div>
          <label className="block text-[11.5px] text-[var(--text-muted)] mb-1">磁盘 WARNING 剩余阈值 (%)</label>
          <Input type="number" min={5} max={80} value={warnPct} onChange={(e) => setWarnPct(e.target.value)} />
        </div>
        <div>
          <label className="block text-[11.5px] text-[var(--text-muted)] mb-1">磁盘 CRITICAL 剩余阈值 (%)</label>
          <Input type="number" min={1} max={50} value={critPct} onChange={(e) => setCritPct(e.target.value)} />
        </div>
        <div>
          <label className="block text-[11.5px] text-[var(--text-muted)] mb-1">审计日志保留天数</label>
          <Input
            type="number"
            min={30}
            value={retentionDays}
            onChange={(e) => setRetentionDays(e.target.value)}
          />
        </div>
      </div>
    </section>
  )
}
