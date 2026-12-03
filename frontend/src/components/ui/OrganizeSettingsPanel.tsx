import { useState, type FormEvent } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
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

export function OrganizeSettingsPanel({ settings }: { settings: OrganizeSettings }) {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const [toggles, setToggles] = useState<Partial<OrganizeSettings>>({})
  const [threshold, setThreshold] = useState<string>()
  const [depth, setDepth] = useState<string>()
  const [folders, setFolders] = useState<string>()
  const [model, setModel] = useState<string>()
  const health = useMutation({ mutationFn: api.organize.health })
  const save = useMutation({
    mutationFn: (payload: OrganizeSettings) => api.settings.update(payload),
    onSuccess: (updated) => {
      queryClient.setQueryData(['settings'], updated)
      setToggles({})
      setThreshold(undefined)
      setDepth(undefined)
      setFolders(undefined)
      setModel(undefined)
      toast('智能整理设置已保存', 'success')
    },
    onError: (error) => toast(error.message, 'error'),
  })

  const thresholdValue = threshold ?? String(Number((settings.ai_confidence_threshold * 100).toFixed(6)))
  const depthValue = depth ?? String(settings.ai_max_folder_depth)
  const foldersValue = folders ?? settings.managed_top_folders.join('，')
  const modelValue = model ?? settings.agy_model
  const managedFolders = parseLabelList(foldersValue)
  const valid = Boolean(thresholdValue && Number(thresholdValue) >= 0 && Number(thresholdValue) <= 100 &&
    managedFolders.length > 0 && managedFolders.length <= 30 && managedFolders.every((folder) => folder.length <= 80) &&
    /^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$/.test(modelValue.trim()))
  const changed = threshold !== undefined || depth !== undefined || folders !== undefined || model !== undefined ||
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
      agy_model: modelValue.trim(),
    })
  }

  return (
    <section className="space-y-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-[13px] font-semibold">AI 智能整理（Antigravity CLI）</h2>
        <Button size="sm" disabled={health.isPending} onClick={() => health.mutate()}>
          <Plug size={13} /> {health.isPending ? '正在检测…' : '检测 agy 连接'}
        </Button>
      </div>
      {health.data && <HealthResult result={health.data} />}
      {health.isError && <p role="alert" className="text-[12px] text-[var(--danger)]">{health.error.message}</p>}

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
            <label className="space-y-1">
              <span>托管顶级目录（用逗号分隔）</span>
              <Input required aria-invalid={folders !== undefined && (managedFolders.length === 0 || managedFolders.length > 30 || managedFolders.some((folder) => folder.length > 80))} value={foldersValue} onChange={(event) => setFolders(event.target.value)} />
            </label>
            <label className="space-y-1">
              <span>agy 模型</span>
              <Input required pattern="[A-Za-z0-9][A-Za-z0-9_.\-]{0,119}" maxLength={120} value={modelValue} onChange={(event) => setModel(event.target.value)} />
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
