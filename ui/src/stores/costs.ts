// Costs store — read-only monthly cost and budget data.

import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import { ApiError, apiFetch, formatApiError } from '@/lib/client'
import { createProjectRequestGate } from '@/lib/stackos/projectRequestGate'
import type { components } from '@/api'

export type CostResponse = components['schemas']['CostResponse']
export type IntegrationBudget = components['schemas']['IntegrationBudgetOut']

export const INTEGRATION_KINDS = [
  'dataforseo',
  'firecrawl',
  'openai-images',
  'reddit',
  'google-paa',
  'jina',
  'ahrefs',
] as const

export type IntegrationKind = (typeof INTEGRATION_KINDS)[number]

function matchesMonth(row: CostResponse, projectId: number, month: string) {
  return row.project_id === projectId && row.month === month && row.period_start.startsWith(month + '-')
}

export const useCostsStore = defineStore('costs', () => {
  const cost = ref<CostResponse | null>(null)
  const budgets = ref<IntegrationBudget[]>([])
  const history = ref<CostResponse[]>([])
  const costAt = ref<number | null>(null)
  const budgetsAt = ref<number | null>(null)
  const historyMonths = ref<string[]>([])
  const historyAt = ref<Record<string, number>>({})
  const costLoading = ref(false)
  const budgetsLoading = ref(false)
  const historyLoading = ref(false)
  const budgetsLoaded = ref(false)
  const costError = ref<string | null>(null)
  const budgetsError = ref<string | null>(null)
  const historyErrors = ref<Record<string, string>>({})
  const historyEmpty = ref(false)
  let historyRange = ''
  const loading = computed(() => costLoading.value || budgetsLoading.value || historyLoading.value)
  const error = computed(() => costError.value || budgetsError.value || Object.values(historyErrors.value)[0] || null)
  const currentProjectId = ref<number | null>(null)
  const month = ref<string | null>(null)
  // Snapshot and history call the same month endpoint independently. A refusal
  // invalidates that month in both consumers, including outstanding reads.
  const revoked = new Map<string, number>()
  function retireMonth(ym: string, message: string) {
    revoked.set(ym, (revoked.get(ym) ?? 0) + 1)
    if (month.value === ym) {
      cost.value = null
      costAt.value = null
      costError.value = message
    }
    if (historyMonths.value.includes(ym)) {
      history.value = history.value.filter(row => row.month !== ym)
      historyEmpty.value = false
      delete historyAt.value[ym]
      historyErrors.value[ym] = message
    }
  }
  const requests = createProjectRequestGate((projectId) => {
    revoked.clear()
    cost.value = null
    budgets.value = []
    history.value = []
    historyMonths.value = []
    historyAt.value = {}
    costAt.value = budgetsAt.value = null
    costLoading.value = budgetsLoading.value = historyLoading.value = false
    budgetsLoaded.value = false
    costError.value = budgetsError.value = null
    historyErrors.value = {}
    historyEmpty.value = false
    historyRange = ''
    currentProjectId.value = projectId
    month.value = null
  })

  function defaultMonth(): string {
    const d = new Date()
    return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, '0')}`
  }

  async function refreshCost(projectId: number, ym: string | null = null): Promise<void> {
    const request = requests.begin(projectId, 'cost')
    if (!ym) ym = defaultMonth()
    if (month.value !== ym) {
      cost.value = null
      costAt.value = null
      costError.value = null
    }
    month.value = ym
    const access = revoked.get(ym)
    costLoading.value = true
    try {
      const params = new URLSearchParams({ month: ym })
      const nextCost = await apiFetch<CostResponse>(
        `/api/v1/projects/${projectId}/cost?${params.toString()}`,
      )
      if (!request.isCurrent() || access !== revoked.get(ym)) return
      if (!matchesMonth(nextCost, projectId, ym)) {
        retireMonth(ym, 'Spend belongs to another project or month.')
        return
      }
      cost.value = nextCost
      costError.value = null
      costAt.value = Date.now()
    } catch (err) {
      if (request.isCurrent() && access === revoked.get(ym)) {
        const message = formatApiError(err, 'failed to load cost')
        if (err instanceof ApiError && [401, 403, 404].includes(err.status)) retireMonth(ym, message)
        else costError.value = message
      }
    } finally {
      const current = request.isCurrent()
      request.finish()
      if (current) costLoading.value = false
    }
  }

  async function refreshBudgets(projectId: number): Promise<void> {
    const request = requests.begin(projectId, 'budgets')
    budgetsLoading.value = true
    try {
      const nextBudgets = await apiFetch<IntegrationBudget[]>(
        `/api/v1/projects/${projectId}/budgets`,
      )
      if (request.isCurrent()) {
        if (nextBudgets.some(row => row.project_id !== projectId)) {
          budgets.value = []
          budgetsAt.value = null
          budgetsLoaded.value = false
          budgetsError.value = 'Budget caps belong to another project.'
          return
        }
        budgetsAt.value = Date.now()
        budgetsError.value = null
        budgets.value = nextBudgets
        budgetsLoaded.value = true
      }
    } catch (err) {
      if (request.isCurrent()) {
        budgetsError.value = formatApiError(err, 'failed to load budgets')
        if (err instanceof ApiError && [401, 403, 404].includes(err.status)) {
          budgets.value = []
          budgetsAt.value = null
          budgetsLoaded.value = false
        }
      }
    } finally {
      const current = request.isCurrent()
      request.finish()
      if (current) budgetsLoading.value = false
    }
  }

  async function refreshHistory(projectId: number, months = 12): Promise<void> {
    const request = requests.begin(projectId, 'history')
    historyLoading.value = true
    try {
      const now = new Date()
      const ymRange: string[] = []
      for (let i = 0; i < months; i++) {
        const d = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - i, 1))
        const ym = `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, '0')}`
        ymRange.push(ym)
      }
      const range = ymRange.join(',')
      if (historyRange !== range) {
        historyEmpty.value = false
        historyRange = range
        historyMonths.value = [...ymRange].reverse()
        history.value = history.value.filter(row => ymRange.includes(row.period_start.slice(0, 7)))
        historyErrors.value = {}
        historyAt.value = Object.fromEntries(Object.entries(historyAt.value).filter(([ym]) => ymRange.includes(ym)))
      }
      const access = new Map(revoked)
      const results = await Promise.allSettled(
        ymRange.map(async (ym) => {
          const params = new URLSearchParams({ month: ym })
          let invalidIdentity = false
          try {
            const row = await apiFetch<CostResponse>(
              `/api/v1/projects/${projectId}/cost?${params.toString()}`,
            )
            if (!matchesMonth(row, projectId, ym)) {
              invalidIdentity = true
              throw new Error('History belongs to another project or month.')
            }
            return row
          } catch (cause) {
            if (request.isCurrent() && access.get(ym) === revoked.get(ym) &&
              (invalidIdentity || (cause instanceof ApiError && [401, 403, 404].includes(cause.status)))) {
              retireMonth(ym, formatApiError(cause))
            }
            throw cause
          }
        }),
      )
      const next: CostResponse[] = []
      const failures: Record<string, string> = {}
      let accessLost = false
      if (request.isCurrent()) {
        for (const [index, result] of results.entries()) {
          const ym = ymRange[index]!
          if (access.get(ym) !== revoked.get(ym)) {
            failures[ym] = historyErrors.value[ym] ?? 'Month unavailable.'
            accessLost = true
          } else if (result.status === 'fulfilled') {
            next.push(result.value)
            historyAt.value[ym] = Date.now()
          } else {
            failures[ym] = formatApiError(result.reason, 'Failed to load history')
            const previous = history.value.find(row => row.period_start.startsWith(ym))
            if (previous) next.push(previous)
          }
        }
        next.sort((a, b) => a.period_start.localeCompare(b.period_start))
        history.value = next
        historyErrors.value = failures
        // A transient failure cannot change an accepted empty presentation.
        // A first partial read cannot establish empty history either.
        if (accessLost || next.some(row => row.total_usd > 0)) historyEmpty.value = false
        else if (!Object.keys(failures).length) historyEmpty.value = next.length > 0
      }
    } finally {
      const current = request.isCurrent()
      request.finish()
      if (current) historyLoading.value = false
    }
  }

  const hasNoSpendYet = computed<boolean>(() => {
    if (!cost.value) return false
    return cost.value.total_usd <= 0
  })

  function reset(): void {
    requests.invalidate()
    revoked.clear()
    cost.value = null
    budgets.value = []
    history.value = []
    historyMonths.value = []
    historyAt.value = {}
    costAt.value = budgetsAt.value = null
    costLoading.value = budgetsLoading.value = historyLoading.value = false
    budgetsLoaded.value = false
    costError.value = budgetsError.value = null
    historyErrors.value = {}
    historyEmpty.value = false
    historyRange = ''
    currentProjectId.value = null
    month.value = null
  }

  return {
    cost,
    budgets,
    history,
    loading,
    error,
    costAt, budgetsAt, historyAt, historyMonths,
    costLoading,
    budgetsLoading,
    historyLoading,
    budgetsLoaded,
    costError,
    budgetsError,
    historyErrors,
    historyEmpty,
    currentProjectId,
    month,
    hasNoSpendYet,
    refreshCost,
    refreshBudgets,
    refreshHistory,
    reset,
  }
})
