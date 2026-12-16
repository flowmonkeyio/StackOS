import { onScopeDispose, ref, type Ref } from 'vue'

import { ApiError, formatApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import type { TrackerTask } from '@/lib/task-tracker/types'

import type {
  TaskExecutionContext,
  TaskExecutionContextArtifact,
  TaskExecutionContextArtifactPage,
  TaskExecutionContextArtifactPageInfo,
  TaskExecutionContextPage,
  TaskExecutionContextPageInfo,
} from './executionContextTypes'

interface UseTrackerExecutionContextsOptions {
  projectId: Readonly<Ref<number>>
}

export function useTrackerExecutionContexts({ projectId }: UseTrackerExecutionContextsOptions) {
  const contexts = ref<TaskExecutionContext[]>([])
  const artifacts = ref<Record<string, TaskExecutionContextArtifact[]>>({})
  const pageInfo = ref<TaskExecutionContextPageInfo | null>(null)
  const artifactPageInfo = ref<TaskExecutionContextArtifactPageInfo>({})
  const loading = ref(false)
  const artifactsLoading = ref(false)
  const error = ref<string | null>(null)
  let requestSeq = 0
  let disposed = false
  let scope = ''
  let readAt = ''
  const artifactReadAt = new Map<string, string>()

  function clearFiles(contextRef: string) {
    delete artifacts.value[contextRef]
    delete artifactPageInfo.value[contextRef]
    artifactReadAt.delete(contextRef)
  }

  async function load(task: TrackerTask | null, includeArtifacts = true): Promise<void> {
    if (disposed) return
    const currentRequest = ++requestSeq
    const requestProject = projectId.value
    const current = () => !disposed && currentRequest === requestSeq && projectId.value === requestProject
    error.value = null
    if (!validProjectId(projectId.value) || !task || (task.project_id != null && task.project_id !== requestProject)) {
      reset()
      return
    }

    const identity = `${requestProject}:${task.key}`
    if (scope !== identity) reset()
    scope = identity
    loading.value = true
    artifactsLoading.value = false
    try {
      const page = await callOperation<TaskExecutionContextPage>('executionContext.list', {
        project_id: requestProject,
        task_key: task.key,
        limit: 20,
      })
      if (!current()) return

      contexts.value = page.items
      readAt = new Date().toLocaleTimeString()
      pageInfo.value = paginationInfo(page, 20)
      loading.value = false
      const previews = page.items.filter(item => item.context_ref && (item.artifact_count ?? 0) > 0)
      const retained = new Set(previews.map(item => item.context_ref))
      for (const ref of artifactReadAt.keys()) {
        if (!retained.has(ref)) clearFiles(ref)
      }
      if (!includeArtifacts) return
      artifactsLoading.value = previews.length > 0
      let index = 0
      // Context facts are useful independently of file previews. Keep failures
      // local to a secondary pane and bound the existing per-context requests.
      await Promise.all(Array.from({ length: Math.min(4, previews.length) }, async () => {
        while (current() && index < previews.length) {
          const contextRef = previews[index++]!.context_ref
          try {
            const files = await callOperation<TaskExecutionContextArtifactPage>('executionContext.artifact.list', {
              project_id: requestProject, context_ref: contextRef, limit: 5,
            })
            if (!current()) return
            artifacts.value = { ...artifacts.value, [contextRef]: files.items }
            artifactPageInfo.value = { ...artifactPageInfo.value, [contextRef]: paginationInfo(files, 5) }
            artifactReadAt.set(contextRef, new Date().toLocaleTimeString())
          } catch (cause) {
            if (!current()) return
            if (cause instanceof ApiError && [401, 403, 404].includes(cause.status)) clearFiles(contextRef)
            const last = artifactReadAt.get(contextRef)
            const stale = last ? ` Showing files from the last read at ${last}.` : ''
            error.value = formatApiError(cause, 'Could not load context artifacts. Context facts are still available.') + stale
          }
        }
      }))
    } catch (cause) {
      if (!current()) return
      if (cause instanceof ApiError && [401, 403, 404].includes(cause.status)) reset()
      const stale = readAt ? ` Showing the last read from ${readAt}.` : ''
      error.value = formatApiError(cause, 'Could not load task contexts.') + stale
    } finally {
      if (currentRequest === requestSeq) {
        artifactsLoading.value = false
        if (projectId.value !== requestProject) reset()
        else loading.value = false
      }
    }
  }

  function reset(): void {
    scope = ''
    readAt = ''
    contexts.value = []
    artifacts.value = {}
    artifactReadAt.clear()
    pageInfo.value = null
    artifactPageInfo.value = {}
    loading.value = false
    artifactsLoading.value = false
  }

  onScopeDispose(() => { disposed = true; requestSeq++; reset() })

  return {
    contexts,
    artifacts,
    pageInfo,
    artifactPageInfo,
    loading,
    artifactsLoading,
    error,
    load,
  }
}

function paginationInfo(
  page: { next_cursor: number | null; total_estimate: number } | null,
  limit: number,
): TaskExecutionContextPageInfo {
  return {
    limit,
    nextCursor: page?.next_cursor ?? null,
    totalEstimate: page?.total_estimate ?? 0,
  }
}

function validProjectId(projectId: number): boolean {
  return Boolean(projectId) && !Number.isNaN(projectId)
}
