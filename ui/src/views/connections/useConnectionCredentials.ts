import { computed, onBeforeUnmount, ref, type ComputedRef } from 'vue'
import { storeToRefs } from 'pinia'

import type { SchemaAuthProviderOut } from '@/api'
import { formatApiError } from '@/lib/client'
import { useStackOsCatalogStore } from '@/stores/plugins'
import {
  compareConnections,
  accountRowNeedsAttention,
  connectionStatusKey,
  serviceName,
} from './formatters'
import type { ConnectionRow, MessageMap, ServiceGroup } from './types'
import type { ShallowUnwrapRef } from 'vue'

export type ConnectionCredentials = ShallowUnwrapRef<ReturnType<typeof useConnectionCredentials>>

export function useConnectionCredentials(projectId: ComputedRef<number>) {
  const catalogStore = useStackOsCatalogStore()
  const {
    globalAccountsStatus,
    authStatus,
    accountsLoading,
    accountsError,
    accountsReadAt,
    authLoading,
    authError,
    authReadAt,
  } = storeToRefs(catalogStore)
  const mountedProjectId = projectId.value
  const initializing = ref(!globalAccountsStatus.value)
  const loading = computed(() => initializing.value || authLoading.value || accountsLoading.value)
  const ready = computed(() => !!globalAccountsStatus.value && !!authStatus.value &&
    catalogStore.connectionProjectId === projectId.value && projectId.value === mountedProjectId)
  const error = computed(() => authError.value ?? accountsError.value)
  let retired = false
  let generation = 0
  onBeforeUnmount(() => {
    retired = true
    catalogStore.releaseAuth(mountedProjectId)
  })

  const attachPanelOpen = ref(false)
  const attachVisit = ref(0)
  const selectedAccountRef = ref('')
  const providerFilter = ref('')
  const busyAction = ref<string | null>(null)
  const connectionMessages = ref<MessageMap>({})
  const pendingDetach = ref<ConnectionRow | null>(null)

  const connections = computed<ConnectionRow[]>(() =>
    (authStatus.value?.accounts ?? []).map((account) => ({
      ...account,
      id: account.credential_ref,
      project_ids: account.project_ids ?? [],
    })),
  )
  const allAccounts = computed<ConnectionRow[]>(() =>
    (globalAccountsStatus.value?.accounts ?? []).map((account) => ({
      ...account,
      id: account.credential_ref,
      project_ids: account.project_ids ?? [],
    })),
  )
  const providerByKey = computed(() => {
    const rows = new Map<string, SchemaAuthProviderOut>()
    for (const provider of authStatus.value?.providers ?? []) rows.set(provider.key, provider)
    return rows
  })
  const attachedAccountRefs = computed(
    () => new Set(connections.value.map((connection) => connection.credential_ref)),
  )
  const availableAccounts = computed(() =>
    ready.value ? allAccounts.value.filter(
      (account) =>
        // An Account may be attached alongside any number of Accounts from the
        // same provider. The only duplicate we exclude is this exact Account.
        !attachedAccountRefs.value.has(account.credential_ref) &&
        !account.project_ids.includes(projectId.value) &&
        (!providerFilter.value || account.provider_key === providerFilter.value) &&
        account.revoked_at === null &&
        account.status !== 'revoked',
    ) : [],
  )
  const activeConnections = computed(() =>
    connections.value.filter((connection) => connection.revoked_at === null),
  )
  const connectedConnections = computed(() =>
    activeConnections.value.filter((connection) => connectionStatusKey(connection) === 'connected'),
  )
  const serviceGroups = computed<ServiceGroup[]>(() => {
    const grouped = new Map<string, ConnectionRow[]>()
    for (const connection of activeConnections.value) {
      const rows = grouped.get(connection.provider_key) ?? []
      rows.push(connection)
      grouped.set(connection.provider_key, rows)
    }
    return Array.from(grouped.entries())
      .map(([providerKey, rows]) => ({
        providerKey,
        provider: providerByKey.value.get(providerKey) ?? null,
        connections: [...rows].sort(compareConnections),
      }))
      .sort((left, right) => {
        const attentionDiff =
          Number(!left.connections.some(accountRowNeedsAttention)) -
          Number(!right.connections.some(accountRowNeedsAttention))
        if (attentionDiff !== 0) return attentionDiff
        return serviceName(left).localeCompare(serviceName(right))
      })
  })

  async function load(related?: () => Promise<void>): Promise<void> {
    if (retired || projectId.value !== mountedProjectId) return
    const request = ++generation
    const previous = catalogStore.connectionProjectId
    if (previous !== null && previous !== mountedProjectId) catalogStore.releaseAuth(previous)
    const cold = !globalAccountsStatus.value
    const inventory = catalogStore.refreshAccounts()
    // On a new installation these all depend on the same first provider sync.
    // A failed read still lets the other, independently authorized reads run.
    if (cold) await inventory
    if (retired || request !== generation || projectId.value !== mountedProjectId) return
    initializing.value = false
    await Promise.all([inventory, catalogStore.refreshAuth(mountedProjectId), related?.()])
    if (retired || request !== generation) return
    if (!ready.value) {
      closeAttachPanel()
      pendingDetach.value = null
      connectionMessages.value = {}
    }
  }

  function selectAccount(credentialRef: string): void {
    // Attach failures stay in the panel until the operator changes their
    // selection. A previous attempt on a different Account must not reappear
    // when they come back to it later in this panel session.
    if (connectionMessages.value[credentialRef]) {
      const nextMessages = { ...connectionMessages.value }
      delete nextMessages[credentialRef]
      connectionMessages.value = nextMessages
    }
    selectedAccountRef.value = credentialRef
  }

  function openAddConnection(providerKey?: string, credentialRef?: string): void {
    if (!ready.value || busyAction.value) return
    attachVisit.value += 1
    providerFilter.value = providerKey ?? ''
    const selected = credentialRef
      ? availableAccounts.value.find(row => row.credential_ref === credentialRef)
      : availableAccounts.value.length === 1 ? availableAccounts.value[0] : null
    selectAccount(selected?.credential_ref ?? '')
    if (credentialRef && !selected) {
      connectionMessages.value[''] = { tone: 'warning', text: 'That Account is no longer available to attach. Choose another Account.' }
    } else delete connectionMessages.value['']
    attachPanelOpen.value = true
  }

  function closeAttachPanel(): void {
    attachPanelOpen.value = false
    providerFilter.value = ''
    selectedAccountRef.value = ''
  }

  async function attachSelectedAccount(): Promise<void> {
    const credentialRef = selectedAccountRef.value
    if (!credentialRef || busyAction.value || !ready.value || retired) return
    if (!availableAccounts.value.some(row => row.credential_ref === credentialRef)) {
      connectionMessages.value[credentialRef] = { tone: 'warning', text: 'Choose an available Account again.' }
      return
    }
    busyAction.value = `${credentialRef}:attach`
    try {
      await catalogStore.attachAccount(projectId.value, credentialRef)
      connectionMessages.value = {
        ...connectionMessages.value,
        [credentialRef]: { tone: 'success', text: 'Account attached to this project.' },
      }
      closeAttachPanel()
    } catch (err) {
      connectionMessages.value = {
        ...connectionMessages.value,
        [credentialRef]: {
          tone: 'danger',
          text: formatApiError(err, 'failed to attach Account'),
        },
      }
    } finally {
      busyAction.value = null
    }
  }

  function requestDetach(connection: ConnectionRow): void {
    pendingDetach.value = connection
  }

  async function confirmDetach(): Promise<void> {
    const connection = pendingDetach.value
    if (!connection || !ready.value || busyAction.value || retired ||
        !activeConnections.value.some(row => row.credential_ref === connection.credential_ref)) return
    busyAction.value = `${connection.credential_ref}:detach`
    try {
      await catalogStore.detachAccount(projectId.value, connection.credential_ref)
    } catch (err) {
      connectionMessages.value = {
        ...connectionMessages.value,
        [connection.credential_ref]: {
          tone: 'danger',
          text: formatApiError(err, 'failed to detach Account'),
        },
      }
    } finally {
      busyAction.value = null
      pendingDetach.value = null
    }
  }

  return {
    projectId,
    attachVisit,
    initializing,
    ready,
    authReadAt,
    accountsReadAt,
    accountsError,
    authError,
    authLoading,
    accountsLoading,
    providerByKey,
    authStatus,
    loading,
    error,
    attachPanelOpen,
    selectedAccountRef,
    providerFilter,
    busyAction,
    connectionMessages,
    pendingDetach,
    connections,
    availableAccounts,
    activeConnections,
    connectedConnections,
    serviceGroups,
    load,
    openAddConnection,
    closeAttachPanel,
    selectAccount,
    attachSelectedAccount,
    requestDetach,
    confirmDetach,
  }
}
