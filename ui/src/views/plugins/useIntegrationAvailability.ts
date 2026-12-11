import { ref } from 'vue'
import type { components } from '@/api'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import type { IntegrationAvailability } from './viewModel'

export type IntegrationListResponse = components['schemas']['IntegrationListOut']
export type IntegrationAvailabilityItem = components['schemas']['IntegrationListItemOut']

/** Feature-local inventory: unrelated catalog consumers do not fetch availability. */
export function useIntegrationAvailability() {
  const items = ref<IntegrationAvailability[]>([])
  const loading = ref(false)
  const error = ref(false)
  let generation = 0
  let loadedProjectId: number | null = null

  function reset(): void {
    generation += 1
    loadedProjectId = null
    items.value = []
    loading.value = false
    error.value = false
  }

  async function refresh(projectId: number | null | undefined): Promise<void> {
    if (projectId == null || !Number.isSafeInteger(projectId) || projectId <= 0) {
      reset()
      return
    }
    const request = ++generation
    if (loadedProjectId !== projectId) {
      items.value = []
      loadedProjectId = null
    }
    loading.value = true
    error.value = false
    try {
      const result = await callOperation<IntegrationListResponse>('integration.list', {
        project_id: projectId,
        include_unavailable: true,
      })
      if (request !== generation) return
      if (result.project_id !== projectId || !Array.isArray(result.items)) {
        items.value = []
        loadedProjectId = null
        throw new Error('Integration inventory does not match the requested project.')
      }
      items.value = result.items
      loadedProjectId = projectId
    } catch (cause) {
      if (request === generation) {
        if (cause instanceof ApiError && [401, 403, 404].includes(cause.status)) {
          items.value = []
          loadedProjectId = null
        }
        error.value = true
      }
    } finally {
      if (request === generation) loading.value = false
    }
  }

  return { items, loading, error, refresh, reset }
}
