import { useRef, useState, type DragEvent, type FormEvent } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Upload, File as FileIcon, X } from 'lucide-react'
import { api } from '@/lib/api'
import { formatBytes } from '@/lib/format'
import { useToast } from '@/hooks/useToast'
import { Button, Dialog, Input } from '@/components/ui/Primitives'

interface UploadDialogProps {
  open: boolean
  onClose: () => void
}

export function UploadDialog({ open, onClose }: UploadDialogProps) {
  const [files, setFiles] = useState<File[]>([])
  const [subdir, setSubdir] = useState('')
  const [dragging, setDragging] = useState(false)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const queryClient = useQueryClient()
  const { toast } = useToast()

  const resetAndClose = () => {
    setFiles([])
    setSubdir('')
    setDragging(false)
    onClose()
  }

  const uploadMutation = useMutation({
    mutationFn: () => api.assets.upload(files, subdir),
    onSuccess: (res) => {
      toast(`已上传 ${res.uploaded.length} 个文件并触发自动索引`, 'success')
      void queryClient.invalidateQueries({ queryKey: ['assets'] })
      void queryClient.invalidateQueries({ queryKey: ['stats'] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['sources'] })
      resetAndClose()
    },
    onError: (err) => {
      toast(err instanceof Error ? err.message : '上传失败', 'error')
    },
  })

  const appendFiles = (incoming: FileList | null) => {
    if (!incoming || incoming.length === 0) return
    const next = Array.from(incoming)
    setFiles((prev) => [...prev, ...next])
  }

  const onDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    setDragging(false)
    appendFiles(e.dataTransfer.files)
  }

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    if (files.length === 0) return
    uploadMutation.mutate()
  }

  return (
    <Dialog open={open} title="上传文件到收件箱" onClose={resetAndClose}>
      <form onSubmit={onSubmit} className="space-y-3.5">
        <div
          onDragOver={(e) => {
            e.preventDefault()
            setDragging(true)
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          onClick={() => fileInputRef.current?.click()}
          className="rounded-lg border border-dashed p-5 text-center cursor-pointer transition-colors"
          style={{
            background: dragging ? 'var(--accent-subtle)' : 'var(--bg-surface)',
            borderColor: dragging ? 'var(--accent)' : 'var(--border-strong)',
          }}
        >
          <input
            ref={fileInputRef}
            type="file"
            multiple
            className="hidden"
            onChange={(e) => {
              appendFiles(e.target.files)
              e.target.value = ''
            }}
          />
          <Upload className="w-5 h-5 mx-auto mb-2" style={{ color: 'var(--accent)' }} />
          <div className="text-[13px] font-medium">点击选择文件或拖拽到此处</div>
          <p className="text-[11.5px] text-[var(--text-muted)] mt-1">
            写入独立收件箱（原只读资料目录不受影响）· 重名自动改名不覆盖 · 单文件 ≤ 50 MB
          </p>
        </div>

        <div>
          <label className="block text-[12px] text-[var(--text-secondary)] mb-1">
            目标子目录（可选，默认按当前年月如 2026-12 归档）
          </label>
          <Input
            value={subdir}
            onChange={(e) => setSubdir(e.target.value)}
            placeholder="例如：notes 或 2026-12（仅支持字母、数字、-、_）"
          />
        </div>

        {files.length > 0 && (
          <div
            className="max-h-40 overflow-y-auto rounded-md border divide-y"
            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            {files.map((f, idx) => (
              <div key={`${f.name}-${idx}`} className="flex items-center justify-between px-2.5 py-1.5 text-[12px] gap-2">
                <span className="flex items-center gap-2 min-w-0">
                  <FileIcon className="w-3.5 h-3.5 shrink-0 text-[var(--text-muted)]" />
                  <span className="truncate">{f.name}</span>
                </span>
                <span className="flex items-center gap-2 shrink-0 text-[var(--text-muted)]">
                  <span className="font-mono text-[11px]">{formatBytes(f.size)}</span>
                  <button
                    type="button"
                    onClick={() => setFiles((prev) => prev.filter((_, i) => i !== idx))}
                    aria-label={`移除 ${f.name}`}
                    className="hover:text-[var(--text-primary)]"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                </span>
              </div>
            ))}
          </div>
        )}

        <div className="flex items-center justify-between pt-1">
          <span className="text-[11.5px] text-[var(--text-muted)]">
            {files.length > 0 ? `已选 ${files.length} 个文件` : '未选择文件'}
          </span>
          <div className="flex items-center gap-2">
            <Button variant="ghost" onClick={resetAndClose} disabled={uploadMutation.isPending}>
              取消
            </Button>
            <Button type="submit" variant="primary" disabled={files.length === 0 || uploadMutation.isPending}>
              <Upload className="w-3.5 h-3.5" />
              {uploadMutation.isPending ? '正在上传…' : '开始上传'}
            </Button>
          </div>
        </div>
      </form>
    </Dialog>
  )
}
