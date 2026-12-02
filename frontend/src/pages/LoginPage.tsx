import { useState, type FormEvent } from 'react'
import { ShieldCheck, Sun, Moon, Lock } from 'lucide-react'
import { useAuth } from '@/hooks/useAuth'
import { useTheme } from '@/hooks/useTheme'
import { ApiError } from '@/lib/api'
import { Button, IconButton, Input } from '@/components/ui/Primitives'

export function LoginPage() {
  const { login } = useAuth()
  const { theme, toggleTheme } = useTheme()
  const [username, setUsername] = useState('admin')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault()
    setError(null)
    if (!username.trim() || !password) {
      setError('请输入用户名和密码')
      return
    }
    setSubmitting(true)
    try {
      await login(username.trim(), password)
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message)
      } else {
        setError('无法连接到 LifeVault 后端服务，请确认服务已启动')
      }
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div
      className="min-h-full flex flex-col items-center justify-center p-6 relative"
      style={{ background: 'var(--bg-canvas)' }}
    >
      <div className="absolute top-4 right-4">
        <IconButton onClick={toggleTheme} aria-label="切换主题">
          {theme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
        </IconButton>
      </div>

      <div
        className="w-full max-w-[360px] rounded-lg border p-6"
        style={{
          background: 'var(--bg-surface)',
          borderColor: 'var(--border-strong)',
          boxShadow: 'var(--shadow-md)',
        }}
      >
        <div className="flex items-center gap-2.5 mb-1">
          <div
            className="w-8 h-8 rounded-md flex items-center justify-center"
            style={{ background: 'var(--accent-subtle)', color: 'var(--accent)' }}
          >
            <ShieldCheck className="w-4 h-4" />
          </div>
          <div>
            <h1 className="text-[16px] font-semibold tracking-tight leading-tight">LifeVault</h1>
            <p className="text-[11.5px] text-[var(--text-muted)]">Your digital life, in your hands.</p>
          </div>
        </div>

        <form onSubmit={onSubmit} className="mt-5 space-y-3.5">
          <div>
            <label htmlFor="lv-username" className="block text-[12px] text-[var(--text-secondary)] mb-1">
              管理员用户名
            </label>
            <Input
              id="lv-username"
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="admin"
            />
          </div>

          <div>
            <label htmlFor="lv-password" className="block text-[12px] text-[var(--text-secondary)] mb-1">
              密码
            </label>
            <Input
              id="lv-password"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="输入管理员密码"
            />
          </div>

          {error && (
            <div
              className="text-[12px] px-2.5 py-2 rounded-md border"
              style={{
                background: 'var(--danger-subtle)',
                color: 'var(--danger)',
                borderColor: 'transparent',
              }}
              role="alert"
            >
              {error}
            </div>
          )}

          <Button type="submit" variant="primary" className="w-full" disabled={submitting}>
            <Lock className="w-3.5 h-3.5" />
            {submitting ? '正在验证…' : '登录 LifeVault'}
          </Button>
        </form>

        <p className="mt-4 text-[11.5px] text-[var(--text-muted)] text-center">
          Local-first · Privacy-first · v0.1.0
        </p>
      </div>
    </div>
  )
}
