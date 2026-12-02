import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus, Trash2, FolderOpen } from 'lucide-react'
import { api } from '@/lib/api'
import { useToast } from '@/hooks/useToast'
import {
  Button,
  EmptyState,
  ErrorState,
  IconButton,
  Input,
  LoadingState,
  TagPill,
} from '@/components/ui/Primitives'

const PALETTE = ['#38B2AC', '#5E6AD2', '#E2A93B', '#E56B6F', '#34C77B', '#7AA2F7', '#B48EAD']

export function TagsPage() {
  const [name, setName] = useState('')
  const [color, setColor] = useState(PALETTE[0])
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const { toast } = useToast()

  const tagsQuery = useQuery({
    queryKey: ['tags'],
    queryFn: () => api.tags.list(),
  })

  const createMutation = useMutation({
    mutationFn: () => api.tags.create(name.trim(), color),
    onSuccess: () => {
      setName('')
      toast('标签已创建', 'success')
      void queryClient.invalidateQueries({ queryKey: ['tags'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '创建标签失败', 'error'),
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.tags.remove(id),
    onSuccess: () => {
      toast('标签已删除（原始文件不受影响）', 'success')
      void queryClient.invalidateQueries({ queryKey: ['tags'] })
      void queryClient.invalidateQueries({ queryKey: ['assets'] })
    },
    onError: (err) => toast(err instanceof Error ? err.message : '删除失败', 'error'),
  })

  const onCreate = (e: FormEvent) => {
    e.preventDefault()
    if (!name.trim()) return
    createMutation.mutate()
  }

  return (
    <div className="max-w-4xl mx-auto px-5 py-5 space-y-5">
      <div>
        <h1 className="text-[17px] font-semibold tracking-tight">标签与虚拟分类</h1>
        <p className="text-[12px] text-[var(--text-muted)]">
          标签仅保存在 LifeVault 数据库中，不会修改任何原始文件。
        </p>
      </div>

      {/* Create Tag Form */}
      <form
        onSubmit={onCreate}
        className="flex flex-wrap items-center gap-2.5 p-3.5 rounded-lg border"
        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
      >
        <div className="flex-1 min-w-[180px]">
          <Input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="输入新标签名称，例如：电机、工程笔记、Python…"
          />
        </div>
        <div className="flex items-center gap-1.5">
          {PALETTE.map((c) => (
            <button
              key={c}
              type="button"
              onClick={() => setColor(c)}
              aria-label={`选择颜色 ${c}`}
              className="w-5 h-5 rounded-full transition-transform"
              style={{
                background: c,
                outline: color === c ? '2px solid var(--text-primary)' : 'none',
                outlineOffset: '2px',
              }}
            />
          ))}
        </div>
        <Button type="submit" variant="primary" disabled={!name.trim() || createMutation.isPending}>
          <Plus className="w-3.5 h-3.5" /> 创建标签
        </Button>
      </form>

      {/* Tags List */}
      {tagsQuery.isLoading ? (
        <LoadingState label="正在加载标签…" />
      ) : tagsQuery.isError ? (
        <ErrorState title="无法加载标签" onRetry={() => void tagsQuery.refetch()} />
      ) : (tagsQuery.data ?? []).length === 0 ? (
        <EmptyState title="暂无标签" description="创建一个标签来对资产进行跨目录虚拟分类。" />
      ) : (
        <div
          className="rounded-lg border divide-y overflow-hidden"
          style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
        >
          {(tagsQuery.data ?? []).map((tag) => (
            <div key={tag.id} className="flex items-center justify-between px-4 py-2.5 hover:bg-[var(--bg-surface-hover)]">
              <div className="flex items-center gap-3">
                <TagPill name={tag.name} color={tag.color} />
                <span className="text-[12px] text-[var(--text-muted)]">
                  {tag.asset_count ?? 0} 个资产
                </span>
              </div>
              <div className="flex items-center gap-1">
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => navigate(`/assets?tag_ids=${tag.id}`)}
                >
                  <FolderOpen className="w-3.5 h-3.5" /> 查看资产
                </Button>
                <IconButton
                  onClick={() => deleteMutation.mutate(tag.id)}
                  title="删除标签"
                  aria-label={`删除标签 ${tag.name}`}
                >
                  <Trash2 className="w-3.5 h-3.5" style={{ color: 'var(--danger)' }} />
                </IconButton>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
