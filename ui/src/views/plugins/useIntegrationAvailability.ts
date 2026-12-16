import { computed, ref, shallowRef } from 'vue'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import type { IntegrationAvailability } from './viewModel'

interface IntegrationInventory {
  project_id: number
  items: IntegrationAvailability[]
}

/** Feature-local inventory: unrelated catalog consumers do not fetch availability. */
export function useIntegrationAvailability() {
  const accepted = shallowRef<IntegrationAvailability[]>([])
  const owner = shallowRef<(slug: string) => boolean>(() => true)
  const readAt = ref<Date | null>(null)
  const scope = ref<() => boolean>(() => true)
  const items = computed(() => scope.value() ? accepted.value.filter(item => owner.value(item.plugin_slug)) : [])
  const loading = ref(false)
  const error = ref(false)
  let generation = 0
  let project: number | null = null

  function reset(): void {
    generation += 1
    project = null
    accepted.value = []
    readAt.value = null
    loading.value = false
    error.value = false
  }

  async function refresh(projectId: number, isCurrent = () => true, authorized: (slug: string) => boolean = () => true): Promise<void> {
    if (project !== projectId || !scope.value()) reset()
    project = projectId
    scope.value = isCurrent
    const request = ++generation
    loading.value = true
    error.value = false
    try {
      const result = await callOperation<IntegrationInventory>('integration.list', {
        project_id: projectId,
        include_unavailable: true,
      })
      if (request !== generation || !isCurrent()) return
      if (result.project_id !== projectId || !Array.isArray(result.items)) {
        accepted.value = []
        readAt.value = null
        error.value = true
        return
      }
      owner.value = authorized
      accepted.value = result.items.filter(item => authorized(item.plugin_slug))
      readAt.value = new Date()
    } catch (cause) {
      if (request !== generation || !isCurrent()) return
      if (cause instanceof ApiError && [401, 403, 404].includes(cause.status)) {
        accepted.value = []
        readAt.value = null
      }
      error.value = true
    } finally {
      if (request === generation) loading.value = false
    }
  }

  return { items, loading, error, readAt, refresh, reset }
}
