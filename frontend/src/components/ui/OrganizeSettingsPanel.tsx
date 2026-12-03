import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plug } from 'lucide-react'
import { Badge, Button, Input } from '@/components/ui/Primitives'
import { useToast } from '@/hooks/useToast'
import { api } from '@/lib/api'
import { parseLabelList } from '@/lib/organize'
import type { OrganizeHealth, OrganizeSettings } from '@/types/api'

const TOGGLES = [
  ['ai_organize_enabled', '启用 AI 整理'],
  ['ai_auto_archive_enabled', '自动归档高置信度文件'],
  ['ai_allow_new_subfolders', '允许创建子目录'],
] as const

const ALLOWED_TIER_MODELS = [
  { value: 'gemini-4-hydrogen-low', label: 'Gemini 4 Hydrogen Low（L2 默认，低延迟/低消耗）' },
  { value: 'gemini-4-hydrogen-medium', label: 'Gemini 4 Hydrogen Medium（L3 复杂任务备选）' },
]

export function OrganizeSettingsPanel({ settings }: { settings: OrganizeSettings }) {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const [toggles, setToggles] = useState<Partial<OrganizeSettings>>({})
  const [threshold, setThreshold] = useState<string>()
  const [depth, setDepth] = useState<string>()
  const [folders, setFolders] = useState<string>()
  const [l2Model, setL2Model] = useState<string>()
  const [l3Model, setL3Model] = useState<string>()
  const health = useMutation({ mutationFn: api.organize.health })
  const metricsQuery = useQuery({
    queryKey: ['organize-metrics'],
    queryFn: () => api.organize.metrics(),
    retry: false,
    refetchInterval: 30_000,
  })
  const save = useMutation({
    mutationFn: (payload: OrganizeSettings) => api.settings.update(payload),
    onSuccess: (updated) => {
      queryClient.setQueryData(['settings'], updated)
      setToggles({})
      setThreshold(undefined)
      setDepth(undefined)
      setFolders(undefined)
      setL2Model(undefined)
      setL3Model(undefined)
      toast('智能整理设置已保存', 'success')
    },
    onError: (error) => toast(error.message, 'error'),
  })

  const thresholdValue = threshold ?? String(Number((settings.ai_confidence_threshold * 100).toFixed(6)))
  const depthValue = depth ?? String(settings.ai_max_folder_depth)
  const foldersValue = folders ?? settings.managed_top_folders.join('，')
  const l2Value = l2Model ?? settings.agy_l2_model ?? settings.agy_model ?? 'gemini-4-hydrogen-low'
  const l3Value = l3Model ?? settings.agy_l3_model ?? 'gemini-4-hydrogen-medium'
  const managedFolders = parseLabelList(foldersValue)
  const valid = Boolean(
    thresholdValue &&
      Number(thresholdValue) >= 0 &&
      Number(thresholdValue) <= 100 &&
      managedFolders.length > 0 &&
      managedFolders.length <= 30 &&
      managedFolders.every((folder) => folder.length <= 80),
  )
  const changed =
    threshold !== undefined ||
    depth !== undefined ||
    folders !== undefined ||
    l2Model !== undefined ||
    l3Model !== undefined ||
    Object.keys(toggles).length > 0

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!valid || !changed || save.isPending) return
    save.mutate({
      ai_organize_enabled: toggles.ai_organize_enabled ?? settings.ai_organize_enabled,
      ai_auto_archive_enabled: toggles.ai_auto_archive_enabled ?? settings.ai_auto_archive_enabled,
      ai_allow_new_subfolders: toggles.ai_allow_new_subfolders ?? settings.ai_allow_new_subfolders,
      ai_confidence_threshold: Number(thresholdValue) / 100,
      ai_max_folder_depth: Number(depthValue),
      managed_top_folders: managedFolders,
      agy_model: l2Value,
      agy_l2_model: l2Value,
      agy_l3_model: l3Value,
    })
  }

  const metrics = metricsQuery.data

  return (
    <section className="space-y-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-[13px] font-semibold">AI 智能整理与分级路由（Antigravity CLI）</h2>
          <p className="text-[11.5px] text-[var(--text-muted)]">
            L0 零模型快捷指令 · L1 本地 OCR/向量 · L2 默认 Low · L3 按需 Medium（High/XHigh 默认禁用）
          </p>
        </div>
        <Button size="sm" disabled={health.isPending} onClick={() => health.mutate()}>
          <Plug size={13} /> {health.isPending ? '正在检测…' : '检测 agy 连接'}
        </Button>
      </div>
      {health.data && <HealthResult result={health.data} />}
      {health.isError && <p role="alert" className="text-[12px] text-[var(--danger)]">{health.error.message}</p>}

      {metrics && metrics.total_calls > 0 && (
        <div
          className="grid grid-cols-2 sm:grid-cols-3 gap-2 rounded-md border px-3 py-2 text-[11.5px]"
          style={{ background: 'var(--bg-canvas)', borderColor: 'var(--border-subtle)' }}
        >
          <div>
            <span className="text-[var(--text-muted)]">累计 AI 调用</span>
            <div className="font-mono font-medium text-[var(--text-primary)]">{metrics.total_calls} 次</div>
          </div>
          {(['L2', 'L3'] as const).map((tier) => {
            const t = metrics.by_tier[tier]
            return (
              <div key={tier}>
                <span className="text-[var(--text-muted)]">{tier} 推理调用</span>
                <div className="font-mono font-medium text-[var(--text-primary)]">
                  {t ? `${t.calls} 次 · 均耗时 ${Math.round(t.avg_duration_ms)} ms` : '0 次'}
                </div>
              </div>
            )
          })}
        </div>
      )}

      <form onSubmit={submit} className="space-y-3 border-t pt-3 text-[12px]">
        <fieldset disabled={save.isPending} className="space-y-3">
          <div className="flex flex-wrap gap-x-5 gap-y-2">
            {TOGGLES.map(([key, label]) => (
              <label key={key} className="inline-flex items-center gap-1.5 text-[var(--text-secondary)]">
                <input
                  type="checkbox"
                  className="accent-[var(--accent)]"
                  checked={toggles[key] ?? settings[key]}
                  onChange={(event) => setToggles((value) => ({ ...value, [key]: event.target.checked }))}
                />
                {label}
              </label>
            ))}
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="space-y-1">
              <span>自动归档置信度阈值（%）</span>
              <Input type="number" required min={0} max={100} step="any" value={thresholdValue} onChange={(event) => setThreshold(event.target.value)} />
            </label>
            <label className="space-y-1">
              <span>最大目录深度</span>
              <select
                className="h-8 w-full rounded-md border border-[var(--border-strong)] bg-[var(--bg-surface)] px-2.5 text-[13px]"
                value={depthValue}
                onChange={(event) => setDepth(event.target.value)}
              >
                {[1, 2, 3].map((value) => <option key={value} value={value}>{value} 层</option>)}
              </select>
            </label>
            <label className="space-y-1 sm:col-span-2">
              <span>托管顶级目录（用逗号分隔）</span>
              <Input required aria-invalid={folders !== undefined && (managedFolders.length === 0 || managedFolders.length > 30 || managedFolders.some((folder) => folder.length > 80))} value={foldersValue} onChange={(event) => setFolders(event.target.value)} />
            </label>
            <label className="space-y-1">
              <span>L2 默认模型（分类 / 意图 / 摘要 / 标签）</span>
              <select
                className="h-8 w-full rounded-md border border-[var(--border-strong)] bg-[var(--bg-surface)] px-2.5 text-[12.5px]"
                value={l2Value}
                onChange={(event) => setL2Model(event.target.value)}
              >
                {ALLOWED_TIER_MODELS.map((m) => (
                  <option key={m.value} value={m.value}>{m.label}</option>
                ))}
              </select>
            </label>
            <label className="space-y-1">
              <span>L3 复杂任务模型（多文档问答 / 跨文档分析）</span>
              <select
                className="h-8 w-full rounded-md border border-[var(--border-strong)] bg-[var(--bg-surface)] px-2.5 text-[12.5px]"
                value={l3Value}
                onChange={(event) => setL3Model(event.target.value)}
              >
                {ALLOWED_TIER_MODELS.map((m) => (
                  <option key={m.value} value={m.value}>{m.label}</option>
                ))}
              </select>
            </label>
          </div>
        </fieldset>
        <div className="flex justify-end">
          <Button type="submit" size="sm" variant="primary" disabled={!valid || !changed || save.isPending}>
            {save.isPending ? '正在保存…' : '保存整理设置'}
          </Button>
        </div>
      </form>
    </section>
  )
}

function HealthResult({ result }: { result: OrganizeHealth }) {
  const success = result.configured && result.reachable && result.ok
  const status = !result.configured ? '未配置' : !result.reachable ? '连接失败' : success ? '连接正常' : 'agy 不可用'

  return (
    <div role="status" className="space-y-1 text-[12px] text-[var(--text-secondary)]">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={success ? 'success' : 'warning'}>{status}</Badge>
        {result.agy_version && <span>agy 版本 {result.agy_version}</span>}
        {result.default_model && <span>桥接默认模型 {result.default_model}</span>}
      </div>
      {result.error && <p className="break-words text-[var(--danger)]">{result.error}</p>}
    </div>
  )
}
