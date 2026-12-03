import { useEffect } from 'react'
import { skipToken, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { invalidateOrganizeQueries } from '@/lib/organize'
import type { IndexJob } from '@/types/api'

function isFinished(job: IndexJob | undefined) {
  return job !== undefined && ['completed', 'failed', 'cancelled'].includes(job.status)
}

export function useOrganizeJob(jobId: string | null, assetId?: string) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ['jobs', jobId],
    queryFn: jobId ? () => api.jobs.get(jobId) : skipToken,
    refetchInterval: ({ state }) => isFinished(state.data) ? false : 2_000,
  })

  const finished = isFinished(query.data)
  useEffect(() => {
    if (finished) invalidateOrganizeQueries(queryClient, assetId)
  }, [assetId, finished, jobId, queryClient])

  return Boolean(jobId && !finished && !query.isError)
}
