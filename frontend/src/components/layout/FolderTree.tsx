import { useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ChevronDown, ChevronRight, Folder, HardDrive, LockKeyhole } from 'lucide-react'
import { api } from '@/lib/api'
import type { FolderTreeNode, FolderTreeSource } from '@/types/api'

export function FolderTree() {
  const [open, setOpen] = useState(true)
  const location = useLocation()
  const params = new URLSearchParams(location.search)
  const selectedSource = location.pathname === '/assets' ? params.get('source_id') : null
  const selectedPath = params.get('directory_prefix') ?? params.get('directory') ?? ''

  const treeQuery = useQuery({
    queryKey: ['folders-tree'],
    queryFn: api.folders.tree,
    enabled: open,
    refetchInterval: open ? 10_000 : false,
  })

  return (
    <section className="mt-3 border-t pt-2">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex h-7 w-full items-center gap-1.5 rounded px-2 text-[11px] font-medium text-[var(--text-muted)] hover:text-[var(--text-primary)]"
      >
        {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
        目录树
      </button>
      {open && (
        <div className="space-y-0.5">
          {treeQuery.isPending && <p className="px-3 py-1 text-[11px] text-[var(--text-muted)]">正在加载目录…</p>}
          {treeQuery.isError && (
            <button type="button" onClick={() => void treeQuery.refetch()} className="px-3 py-1 text-left text-[11px] text-[var(--danger)]">
              加载失败，点击重试
            </button>
          )}
          {treeQuery.data?.items.length === 0 && <p className="px-3 py-1 text-[11px] text-[var(--text-muted)]">暂无数据源</p>}
          {treeQuery.data?.items.map((source) => (
            <FolderBranch
              key={source.source_id}
              node={source}
              source={source}
              selectedPath={source.source_id === selectedSource ? selectedPath : null}
            />
          ))}
        </div>
      )}
    </section>
  )
}

function FolderBranch({ node, source, selectedPath }: {
  node: FolderTreeNode
  source: FolderTreeSource
  selectedPath: string | null
}) {
  const [expanded, setExpanded] = useState<boolean>()
  const isRoot = node.path === ''
  const active = selectedPath === node.path
  const hasSelectedChild = selectedPath !== null && !active && (isRoot || selectedPath.startsWith(`${node.path}/`))
  const open = expanded ?? hasSelectedChild
  const url = new URLSearchParams({ source_id: source.source_id })
  if (node.path) url.set('directory_prefix', node.path)
  const Icon = isRoot ? (source.managed ? HardDrive : LockKeyhole) : Folder

  return (
    <div>
      <div className={`flex items-center rounded-md pr-1 ${active ? 'bg-[var(--bg-surface-active)] text-[var(--text-primary)]' : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-hover)]'}`}>
        {node.children.length > 0 ? (
          <button
            type="button"
            aria-label={`${open ? '折叠' : '展开'} ${node.name}`}
            aria-expanded={open}
            onClick={() => setExpanded(!open)}
            className="flex h-7 w-5 shrink-0 items-center justify-center text-[var(--text-muted)] hover:text-[var(--text-primary)]"
          >
            {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
          </button>
        ) : <span className="w-5 shrink-0" />}
        <Link
          to={`/assets?${url}`}
          aria-current={active ? 'page' : undefined}
          title={isRoot ? `${source.managed ? '托管' : '只读'} · ${source.root_path}` : node.path}
          className="flex h-7 min-w-0 flex-1 items-center gap-1.5 text-[12px]"
        >
          <Icon size={13} className="shrink-0 text-[var(--text-muted)]" aria-label={isRoot ? (source.managed ? '托管' : '只读') : undefined} />
          <span className="min-w-0 flex-1 truncate">{node.name}</span>
          <span className="shrink-0 text-[10px] tabular-nums text-[var(--text-muted)]">{node.count}</span>
        </Link>
      </div>
      {open && node.children.length > 0 && (
        <div className="ml-2.5 border-l pl-1.5">
          {node.children.map((child) => (
            <FolderBranch key={child.path} node={child} source={source} selectedPath={selectedPath} />
          ))}
        </div>
      )}
    </div>
  )
}
