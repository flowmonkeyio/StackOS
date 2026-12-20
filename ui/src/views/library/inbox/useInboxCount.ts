import { onBeforeUnmount, ref } from 'vue'
import type { SchemaInboxPage } from '@/api'
import { callOperation } from '@/lib/operations'
import { createProjectRequestGate } from '@/lib/stackos/projectRequestGate'

// A page result or a scope change supersedes any outstanding count-only read.
export function useInboxCount(onDenied?: (error: unknown) => boolean) {
  const requests = createProjectRequestGate()
  const unreadCount = ref<number>()
  const countError = ref(false)

  function replace(total?: number) {
    requests.invalidate()
    unreadCount.value = total
    countError.value = false
  }

  async function refresh(projectId: number) {
    const request = requests.begin(projectId)
    try {
      const result = await callOperation<SchemaInboxPage>('inbox.list', { project_id: projectId, count_only: true })
      if (request.isCurrent()) {
        unreadCount.value = result.unread_count
        countError.value = false
      }
    } catch (error) {
      if (!request.isCurrent() || onDenied?.(error)) return
      unreadCount.value = undefined
      countError.value = true
    } finally {
      request.finish()
    }
  }

  onBeforeUnmount(requests.invalidate)
  return { unreadCount, countError, refresh, replace }
}
