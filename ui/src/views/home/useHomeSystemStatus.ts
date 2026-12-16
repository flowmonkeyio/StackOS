import { computed, inject, onBeforeUnmount, provide, ref, type InjectionKey } from 'vue'

import type { UiMetadataStripItem } from '@/components/ui/UiMetadataStrip.vue'
import { apiFetch } from '@/lib/client'
import { desktop, isDesktopShell } from '@/lib/desktop'
import type { DesktopDoctorResult } from '@/lib/desktop'
import { formatDurationMinutes } from '@/lib/stackos/time'
import { useToastsStore } from '@/stores/toasts'
import type { SchemaHealthResponse } from '@/api'

type HealthState =
  | { kind: 'loading' }
  | { kind: 'ok'; data: SchemaHealthResponse }
  | { kind: 'down' }

type SystemAction = 'restart' | 'doctor' | 'repair'

interface UseHomeSystemStatusOptions {
  onDoctorResult?: (result: DesktopDoctorResult | null) => void
  onRepairComplete?: () => Promise<void> | void
}

const serviceKey: InjectionKey<ReturnType<typeof createSystemStatus>> = Symbol('local-service')

// The shell owns the installation snapshot. Only the mounted dashboard
// receives native host updates, including when the panel opens from Help.
export function useHomeSystemStatus(options?: UseHomeSystemStatusOptions) {
  const owner = inject(serviceKey, null)
  const service = owner ?? createSystemStatus()
  if (!owner) provide(serviceKey, service)
  if (options) service.connectDashboard(options)
  return service
}

function createSystemStatus() {
  const toasts = useToastsStore()
  let disposed = false
  onBeforeUnmount(() => { disposed = true })
  const health = ref<HealthState>({ kind: 'loading' })
  const checking = ref(false)
  let pending: Promise<void> | undefined
  let dashboard: UseHomeSystemStatusOptions | undefined
  const systemBusy = ref<SystemAction | null>(null)

  function connectDashboard(options: UseHomeSystemStatusOptions) {
    dashboard = options
    onBeforeUnmount(() => { if (dashboard === options) dashboard = undefined })
  }

  const statusTone = computed<'success' | 'warning' | 'danger' | 'neutral'>(() => {
    if (health.value.kind === 'loading') return 'neutral'
    if (health.value.kind === 'down') return 'danger'
    return health.value.data.db_status === 'ok' ? 'success' : 'warning'
  })

  const statusLabel = computed(() => {
    if (health.value.kind === 'loading') return 'Checking…'
    if (health.value.kind === 'down') return 'Service unreachable'
    return health.value.data.db_status === 'ok' ? 'Running' : 'Storage degraded'
  })

  const systemFacts = computed<UiMetadataStripItem[]>(() => {
    if (health.value.kind !== 'ok') return []
    const d = health.value.data
    const facts: UiMetadataStripItem[] = []
    if (d.version) facts.push({ label: 'Version', value: `v${d.version}` })
    if (typeof d.daemon_uptime_s === 'number') {
      facts.push({ label: 'Uptime', value: formatDurationMinutes(d.daemon_uptime_s / 60) })
    }
    facts.push({ label: 'Storage', value: d.db_status === 'ok' ? 'Healthy' : 'Degraded' })
    facts.push({ label: 'Automation', value: d.scheduler_running ? 'On' : 'Off' })
    return facts
  })

  function loadHealth(): Promise<void> {
    if (disposed) return Promise.resolve()
    if (pending) return pending
    checking.value = true
    pending = apiFetch<SchemaHealthResponse>('/api/v1/health')
      .then(data => {
        if (!disposed) health.value = data?.db_status ? { kind: 'ok', data } : { kind: 'down' }
      })
      .catch(() => { if (!disposed) health.value = { kind: 'down' } })
      .finally(() => {
        checking.value = false
        pending = undefined
      })
    return pending
  }

  async function runSystemAction(action: SystemAction): Promise<void> {
    if (!isDesktopShell() || systemBusy.value || checking.value || disposed) return
    systemBusy.value = action
    try {
      if (action === 'restart') {
        const result = await desktop.restartService()
        toastResult(result?.ok ?? false, 'Service restarted', 'Restart failed')
        await loadHealth()
      } else if (action === 'doctor') {
        const result = await desktop.runDoctor()
        toastResult(result?.ok ?? false, 'Doctor passed', 'Doctor found issues - see the StackOS log')
        dashboard?.onDoctorResult?.(result)
      } else if (action === 'repair') {
        const result = await desktop.installOrRepair()
        toastResult(result?.ok ?? false, 'Install or repair complete', 'Install or repair failed')
        await loadHealth()
        await dashboard?.onRepairComplete?.()
      }
    } catch {
      toasts.error('Service action failed', 'Check the local service and try again.')
    } finally {
      systemBusy.value = null
    }
  }

  function toastResult(ok: boolean, okMsg: string, failMsg: string): void {
    if (ok) toasts.success(okMsg)
    else toasts.error(failMsg)
  }

  return {
    connectDashboard,
    health,
    checking,
    systemBusy,
    statusTone,
    statusLabel,
    systemFacts,
    loadHealth,
    runSystemAction,
  }
}
