import { useState, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode } from 'react'
import {
  FileText,
  FileCode2,
  Image as ImageIcon,
  StickyNote,
  File as FileGeneric,
  AlertTriangle,
  Inbox,
  Loader2,
  X,
} from 'lucide-react'
import type { AssetCategory } from '@/types/api'

type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger'
type ButtonSize = 'sm' | 'md'

export function Button({
  variant = 'secondary',
  size = 'md',
  className = '',
  disabled,
  children,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant
  size?: ButtonSize
}) {
  const sizeCls = size === 'sm' ? 'h-7 px-2.5 text-[12px] gap-1.5' : 'h-8 px-3 text-[12.5px] gap-1.5'
  const styleMap: Record<ButtonVariant, React.CSSProperties> = {
    primary: {
      background: 'var(--accent)',
      color: 'var(--accent-foreground)',
      borderColor: 'transparent',
    },
    secondary: {
      background: 'var(--bg-surface)',
      color: 'var(--text-primary)',
      borderColor: 'var(--border-strong)',
    },
    ghost: {
      background: 'transparent',
      color: 'var(--text-secondary)',
      borderColor: 'transparent',
    },
    danger: {
      background: 'var(--danger-subtle)',
      color: 'var(--danger)',
      borderColor: 'transparent',
    },
  }

  return (
    <button
      type="button"
      disabled={disabled}
      style={styleMap[variant]}
      className={`inline-flex items-center justify-center rounded-md border font-medium transition-opacity duration-150 select-none hover:opacity-90 disabled:opacity-45 disabled:cursor-not-allowed ${sizeCls} ${className}`}
      {...rest}
    >
      {children}
    </button>
  )
}

export function IconButton({
  className = '',
  children,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type="button"
      className={`inline-flex items-center justify-center w-7 h-7 rounded-md transition-colors duration-150 hover:bg-[var(--bg-surface-hover)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-40 ${className}`}
      {...rest}
    >
      {children}
    </button>
  )
}

export function Input({ className = '', ...rest }: InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      className={`h-8 w-full rounded-md border px-2.5 text-[13px] outline-none transition-colors ${className}`}
      style={{
        background: 'var(--bg-surface)',
        borderColor: 'var(--border-strong)',
        color: 'var(--text-primary)',
      }}
      {...rest}
    />
  )
}

export function Badge({
  children,
  tone = 'neutral',
}: {
  children: ReactNode
  tone?: 'neutral' | 'accent' | 'success' | 'warning' | 'danger'
}) {
  const styles: Record<string, React.CSSProperties> = {
    neutral: { background: 'var(--bg-surface-hover)', color: 'var(--text-secondary)' },
    accent: { background: 'var(--accent-subtle)', color: 'var(--accent)' },
    success: { background: 'var(--success-subtle)', color: 'var(--success)' },
    warning: { background: 'var(--warning-subtle)', color: 'var(--warning)' },
    danger: { background: 'var(--danger-subtle)', color: 'var(--danger)' },
  }
  return (
    <span
      className="inline-flex items-center px-1.5 py-0.5 rounded text-[11px] font-medium leading-none"
      style={styles[tone]}
    >
      {children}
    </span>
  )
}

export function TagPill({
  name,
  color,
  onClick,
  onRemove,
  active,
  source,
}: {
  name: string
  color: string
  onClick?: () => void
  onRemove?: () => void
  active?: boolean
  source?: 'ai' | 'manual'
}) {
  return (
    <span
      onClick={onClick}
      className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded text-[11.5px] border transition-colors ${onClick ? 'cursor-pointer' : ''}`}
      style={{
        background: active ? 'var(--accent-subtle)' : 'var(--bg-surface)',
        borderColor: active ? 'var(--accent)' : 'var(--border-strong)',
        color: 'var(--text-primary)',
      }}
    >
      <span className="w-1.5 h-1.5 rounded-full shrink-0" style={{ background: color }} />
      <span>{name}</span>
      {source === 'ai' && <span className="text-[9px] font-medium text-[var(--text-muted)]" title="AI 标签">AI</span>}
      {onRemove && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation()
            onRemove()
          }}
          aria-label={`移除标签 ${name}`}
          className="opacity-60 hover:opacity-100"
        >
          <X className="w-3 h-3" />
        </button>
      )}
    </span>
  )
}

export function FileTypeIcon({
  category,
  extension,
  className = 'w-4 h-4',
}: {
  category: AssetCategory
  extension?: string
  className?: string
}) {
  const ext = (extension ?? '').toLowerCase()
  if (category === 'images') {
    return <ImageIcon className={className} style={{ color: '#4FD1C5' }} />
  }
  if (category === 'code' || ['.py', '.ts', '.js', '.c', '.cpp', '.json'].includes(ext)) {
    return <FileCode2 className={className} style={{ color: '#7AA2F7' }} />
  }
  if (category === 'notes' || ext === '.md') {
    return <StickyNote className={className} style={{ color: '#E2A93B' }} />
  }
  if (category === 'documents' || ext === '.pdf' || ext === '.txt') {
    return <FileText className={className} style={{ color: '#E56B6F' }} />
  }
  return <FileGeneric className={className} style={{ color: 'var(--text-muted)' }} />
}

export function Skeleton({ className = '' }: { className?: string }) {
  return (
    <div
      className={`animate-pulse rounded ${className}`}
      style={{ background: 'var(--bg-surface-hover)' }}
    />
  )
}

export function LoadingState({ label = '正在加载…' }: { label?: string }) {
  return (
    <div className="flex flex-col items-center justify-center py-16 gap-2.5 text-[var(--text-secondary)]">
      <Loader2 className="w-5 h-5 animate-spin" style={{ color: 'var(--accent)' }} />
      <span className="text-[12.5px]">{label}</span>
    </div>
  )
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string
  description?: string
  action?: ReactNode
}) {
  return (
    <div className="flex flex-col items-center justify-center py-16 px-6 text-center">
      <div
        className="w-10 h-10 rounded-lg flex items-center justify-center mb-3 border"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
      >
        <Inbox className="w-5 h-5 text-[var(--text-muted)]" />
      </div>
      <div className="text-[13.5px] font-medium text-[var(--text-primary)]">{title}</div>
      {description && (
        <p className="mt-1 text-[12.5px] text-[var(--text-secondary)] max-w-md">{description}</p>
      )}
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}

export function ErrorState({
  title = '加载失败',
  message,
  onRetry,
}: {
  title?: string
  message?: string
  onRetry?: () => void
}) {
  return (
    <div
      className="flex flex-col items-center justify-center py-14 px-6 text-center rounded-lg border mx-auto max-w-lg my-6"
      style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
    >
      <AlertTriangle className="w-5 h-5 mb-2" style={{ color: 'var(--danger)' }} />
      <div className="text-[13.5px] font-medium text-[var(--text-primary)]">{title}</div>
      {message && <p className="mt-1 text-[12px] text-[var(--text-secondary)]">{message}</p>}
      {onRetry && (
        <div className="mt-4">
          <Button size="sm" onClick={onRetry}>
            重试
          </Button>
        </div>
      )}
    </div>
  )
}

export function Dialog({
  open,
  title,
  onClose,
  children,
}: {
  open: boolean
  title: string
  onClose: () => void
  children: ReactNode
}) {
  if (!open) return null
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label={title}
    >
      <div
        className="w-full max-w-md rounded-lg border p-4"
        style={{
          background: 'var(--bg-elevated)',
          borderColor: 'var(--border-strong)',
          boxShadow: 'var(--shadow-palette)',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between pb-3 mb-3 border-b">
          <h2 className="text-[14px] font-semibold">{title}</h2>
          <IconButton onClick={onClose} aria-label="关闭弹窗">
            <X className="w-4 h-4" />
          </IconButton>
        </div>
        {children}
      </div>
    </div>
  )
}

export function AssetPreviewThumb({
  asset,
  thumbnailUrl,
  size = 'md',
}: {
  asset: {
    id: string
    filename: string
    category: AssetCategory
    extension: string
    has_thumbnail?: boolean
  }
  thumbnailUrl: string
  size?: 'sm' | 'md'
}) {
  const [imgFailed, setImgFailed] = useState(false)
  const dims = size === 'sm' ? 'w-10 h-10' : 'w-12 h-12'
  const showImage = Boolean(asset.has_thumbnail) && asset.category === 'images' && !imgFailed
  const extLabel = asset.extension.replace(/^\./, '').slice(0, 4).toUpperCase() || 'FILE'

  if (showImage) {
    return (
      <div
        className={`${dims} rounded-md overflow-hidden border shrink-0 bg-[var(--bg-sidebar)]`}
        style={{ borderColor: 'var(--border-subtle)' }}
      >
        <img
          src={thumbnailUrl}
          alt={asset.filename}
          loading="lazy"
          onError={() => setImgFailed(true)}
          className="w-full h-full object-cover"
        />
      </div>
    )
  }

  return (
    <div
      className={`${dims} rounded-md border shrink-0 flex flex-col items-center justify-center gap-0.5 select-none`}
      style={{
        background: 'var(--bg-sidebar)',
        borderColor: 'var(--border-subtle)',
      }}
    >
      <FileTypeIcon category={asset.category} extension={asset.extension} className="w-4 h-4" />
      <span className="text-[9px] font-mono font-medium leading-none tracking-tight text-[var(--text-muted)]">
        {extLabel}
      </span>
    </div>
  )
}
