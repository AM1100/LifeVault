import type { QueryClient } from '@tanstack/react-query'
import type { OrganizeLog, OrganizeStatus } from '@/types/api'

export const ORGANIZE_STATUS_LABELS: Record<OrganizeStatus, string> = {
  unorganized: '未整理',
  pending_review: '待审核',
  auto_organized: '已自动归档',
  manual_organized: '已手动归档',
  ignored: '留在收件箱',
  failed: '分析失败',
}

export const ORGANIZE_ACTION_LABELS: Record<OrganizeLog['action'], string> = {
  auto_move: '自动归档',
  manual_move: '手动归档',
  accept_review: '采纳建议',
  undo: '撤销归档',
  ignore: '留在收件箱',
}

export const PENDING_INBOX_PARAMS = { include_failed: false, page: 1, page_size: 25 } as const

export function confidencePercent(confidence: number): string {
  return `${Math.round(confidence * 100)}%`
}

export function invalidateOrganizeQueries(queryClient: QueryClient, assetId?: string) {
  for (const key of ['organize-inbox', 'folders-tree', 'assets', 'tags', 'search', 'cmd-search', 'jobs', 'duplicates', 'ocr-status']) {
    void queryClient.invalidateQueries({ queryKey: [key] })
  }
  void queryClient.invalidateQueries({ queryKey: assetId ? ['asset', assetId] : ['asset'] })
  void queryClient.invalidateQueries({ queryKey: assetId ? ['organize-logs', assetId] : ['organize-logs'] })
}

export function parseLabelList(value: string) {
  return [...new Set(value.split(/[,，\n]/).map((part) => part.trim()).filter(Boolean))]
}
