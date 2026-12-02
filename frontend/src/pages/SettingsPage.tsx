import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FolderPlus, Play, Trash2, Sun, Moon, Shield, KeyRound } from 'lucide-react'
import { api } from '@/lib/api'
import { formatDateTime } from '@/lib/format'
import { useTheme } from '@/hooks/useTheme'
import { useToast } from '@/hooks/useToast'
import {
  Badge,
  Button,
  Dialog,
  ErrorState,
  Input,
  LoadingState,
} from '@/components/ui/Primitives'

export function SettingsPage() {
  const { theme, setTheme } = useTheme()
  const { toast } = useToast()
  const queryClient = useQueryClient()

  const [addOpen, setAddOpen] = useState(false)
  const [srcName, setSrcName] = useState('')
  const [srcPath, setSrcPath] = useState('')
  const [srcExcludes, setSrcExcludes] = useState('')

  const [curPw, setCurPw] = useState('')
  const [newPw, setNewPw] = useState('')

  const sourcesQuery = useQuery({
    queryKey: ['sources'],
    queryFn: () => api.sources.list(),
  })

  const settingsQuery = useQuery({
    queryKey: ['settings'],
    queryFn: () => api.settings.get(),
  })

  const createSource = useMutation({
    mutationFn: () =>
      api.sources.create({
        name: srcName.trim(),
        root_path: srcPath.trim(),
        exclude_patterns: srcExcludes
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
      }),
    onSuccess: () => {
      toast('数据源已添加', 'success')
      setAddOpen(false)
      setSrcName('')
      setSrcPath('')
      setSrcExcludes('')
      void queryClient.invalidateQueries({ queryKey: ['sources'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '添加数据源失败', 'error'),
  })

  const scanSource = useMutation({
    mutationFn: ({ id, mode }: { id: string; mode: 'incremental' | 'full' }) =>
      api.sources.scan(id, mode),
    onSuccess: () => {
      toast('已启动后台索引任务', 'success')
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['stats'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '触发扫描失败', 'error'),
  })

  const toggleSource = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) =>
      api.sources.update(id, { enabled }),
    onSuccess: () => {
      toast('数据源状态已更新', 'success')
      void queryClient.invalidateQueries({ queryKey: ['sources'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '更新失败', 'error'),
  })

  const removeSource = useMutation({
    mutationFn: (id: string) => api.sources.remove(id),
    onSuccess: () => {
      toast('数据源已移除（原始磁盘文件未受影响）', 'success')
      void queryClient.invalidateQueries({ queryKey: ['sources'] })
      void queryClient.invalidateQueries({ queryKey: ['assets'] })
      void queryClient.invalidateQueries({ queryKey: ['stats'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '移除失败', 'error'),
  })

  const changePassword = useMutation({
    mutationFn: () => api.auth.changePassword(curPw, newPw),
    onSuccess: () => {
      toast('管理员密码已修改', 'success')
      setCurPw('')
      setNewPw('')
    },
    onError: (err) => toast(err instanceof Error ? err.message : '修改密码失败', 'error'),
  })

  const onAddSubmit = (e: FormEvent) => {
    e.preventDefault()
    if (!srcName.trim() || !srcPath.trim()) return
    createSource.mutate()
  }

  const onPwSubmit = (e: FormEvent) => {
    e.preventDefault()
    if (!curPw || newPw.length < 8) {
      toast('新密码至少需要 8 位字符', 'error')
      return
    }
    changePassword.mutate()
  }

  const allowedRoots = sourcesQuery.data?.allowed_roots ?? settingsQuery.data?.allowed_roots ?? []

  return (
    <div className="max-w-4xl mx-auto px-5 py-5 space-y-6">
      <div>
        <h1 className="text-[17px] font-semibold tracking-tight">设置与数据源</h1>
        <p className="text-[12px] text-[var(--text-muted)]">
          仅允许在授权白名单目录内建立数据源 · 原始文件始终只读
        </p>
      </div>

      {/* Data Sources Section */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-[14px] font-semibold">本地数据源</h2>
            <p className="text-[11.5px] text-[var(--text-muted)] font-mono">
              授权根目录白名单：{allowedRoots.length > 0 ? allowedRoots.join(' , ') : '未配置'}
            </p>
          </div>
          <Button
            size="sm"
            variant="primary"
            onClick={() => {
              if (!srcPath && allowedRoots[0]) setSrcPath(allowedRoots[0])
              setAddOpen(true)
            }}
          >
            <FolderPlus className="w-3.5 h-3.5" /> 添加数据源
          </Button>
        </div>

        {sourcesQuery.isLoading ? (
          <LoadingState label="正在加载数据源…" />
        ) : sourcesQuery.isError ? (
          <ErrorState title="无法加载数据源" onRetry={() => void sourcesQuery.refetch()} />
        ) : (sourcesQuery.data?.items ?? []).length === 0 ? (
          <div
            className="rounded-lg border p-6 text-center text-[12.5px] text-[var(--text-secondary)]"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            尚未添加任何数据源。点击右上角「添加数据源」开始索引授权目录。
          </div>
        ) : (
          <div
            className="rounded-lg border divide-y overflow-hidden"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            {(sourcesQuery.data?.items ?? []).map((src) => (
              <div key={src.id} className="p-3.5 flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="font-medium text-[13.5px]">{src.name}</span>
                    <Badge tone={src.enabled ? 'success' : 'neutral'}>
                      {src.enabled ? '已启用' : '已禁用'}
                    </Badge>
                    <span className="text-[11.5px] text-[var(--text-muted)]">{src.asset_count} 个资产</span>
                  </div>
                  <div className="text-[11.5px] font-mono text-[var(--text-muted)] mt-0.5 truncate">
                    {src.root_path}
                  </div>
                  <div className="text-[11px] text-[var(--text-muted)] mt-0.5">
                    上次扫描：{formatDateTime(src.last_scanned_at)}
                  </div>
                </div>

                <div className="flex items-center gap-1.5">
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={!src.enabled || scanSource.isPending}
                    onClick={() => scanSource.mutate({ id: src.id, mode: 'incremental' })}
                  >
                    <Play className="w-3 h-3" /> 增量扫描
                  </Button>
                  <Button
                    size="sm"
                    disabled={!src.enabled || scanSource.isPending}
                    onClick={() => scanSource.mutate({ id: src.id, mode: 'full' })}
                  >
                    全量重扫
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => toggleSource.mutate({ id: src.id, enabled: !src.enabled })}
                  >
                    {src.enabled ? '禁用' : '启用'}
                  </Button>
                  <Button
                    size="sm"
                    variant="danger"
                    onClick={() => removeSource.mutate(src.id)}
                  >
                    <Trash2 className="w-3 h-3" />
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Theme Appearance */}
      <section
        className="rounded-lg border p-4 flex flex-wrap items-center justify-between gap-3"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
      >
        <div>
          <h2 className="text-[13.5px] font-semibold">界面主题</h2>
          <p className="text-[12px] text-[var(--text-muted)]">Linear 风格深色 / 浅色中性灰阶主题</p>
        </div>
        <div className="flex items-center gap-2">
          <Button size="sm" variant={theme === 'dark' ? 'primary' : 'secondary'} onClick={() => setTheme('dark')}>
            <Moon className="w-3.5 h-3.5" /> 深色
          </Button>
          <Button size="sm" variant={theme === 'light' ? 'primary' : 'secondary'} onClick={() => setTheme('light')}>
            <Sun className="w-3.5 h-3.5" /> 浅色
          </Button>
        </div>
      </section>

      {/* Password & Security */}
      <section
        className="rounded-lg border p-4 space-y-3"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
      >
        <div className="flex items-center gap-2">
          <KeyRound className="w-4 h-4 text-[var(--text-muted)]" />
          <h2 className="text-[13.5px] font-semibold">管理员密码</h2>
        </div>
        <form onSubmit={onPwSubmit} className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
          <Input
            type="password"
            value={curPw}
            onChange={(e) => setCurPw(e.target.value)}
            placeholder="当前密码"
          />
          <Input
            type="password"
            value={newPw}
            onChange={(e) => setNewPw(e.target.value)}
            placeholder="新密码（至少 8 位）"
          />
          <Button type="submit" disabled={changePassword.isPending}>
            更新密码
          </Button>
        </form>
      </section>

      {/* System Runtime Info */}
      {settingsQuery.data && (
        <section
          className="rounded-lg border p-4 space-y-1.5 text-[12px] text-[var(--text-secondary)]"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          <div className="flex items-center gap-1.5 font-semibold text-[var(--text-primary)] mb-1">
            <Shield className="w-4 h-4 text-[var(--accent)]" /> 运行时参数
          </div>
          <div>版本：{settingsQuery.data.version}</div>
          <div>最大单文件解析上限：{settingsQuery.data.max_file_size_mb} MB</div>
          <div>索引并发数：{settingsQuery.data.index_max_workers} worker</div>
        </section>
      )}

      {/* Add Data Source Dialog */}
      <Dialog open={addOpen} title="添加本地数据源" onClose={() => setAddOpen(false)}>
        <form onSubmit={onAddSubmit} className="space-y-3">
          <div>
            <label className="block text-[12px] text-[var(--text-secondary)] mb-1">数据源名称</label>
            <Input
              value={srcName}
              onChange={(e) => setSrcName(e.target.value)}
              placeholder="例如：LifeVault 测试库"
            />
          </div>
          <div>
            <label className="block text-[12px] text-[var(--text-secondary)] mb-1">目录绝对路径（须在授权白名单内）</label>
            <Input
              value={srcPath}
              onChange={(e) => setSrcPath(e.target.value)}
              placeholder={allowedRoots[0] ?? '/home/yang/LifeVault-Test'}
              className="font-mono text-[12px]"
            />
          </div>
          <div>
            <label className="block text-[12px] text-[var(--text-secondary)] mb-1">额外排除规则（逗号分隔，可选）</label>
            <Input
              value={srcExcludes}
              onChange={(e) => setSrcExcludes(e.target.value)}
              placeholder="*.tmp, *.bak"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="ghost" onClick={() => setAddOpen(false)}>
              取消
            </Button>
            <Button type="submit" variant="primary" disabled={createSource.isPending}>
              确认添加
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  )
}
