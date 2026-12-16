import { computed, nextTick, ref, useTemplateRef } from 'vue'
import type { UiSidePanel } from '@/components/ui'
import {
  accountLabel, accountRowNeedsAttention, connectionActionKey, providerLabel, telegramAuthorizationSaved,
} from '../connections/formatters'
import type { ConnectionCredentials } from '../connections/useConnectionCredentials'
import type { AccountCredentials } from './useAccountCredentials'

// One visit owns the focused option and reading position of each step. The
// credentials composables retain drafts and own all calls to the daemon.
export function useAccountDrawer(
  editor: AccountCredentials,
  connections: ConnectionCredentials | undefined,
  emit: (event: 'close' | 'updated') => void,
) {
  const panel = useTemplateRef<InstanceType<typeof UiSidePanel>>('panel')
  const discard = ref(false)
  let discardToSelector = false
  const settings = ref(false)
  const details = ref(false)
  const savedHere = ref(false)
  const existing = ref(!!connections?.attachPanelOpen)
  const search = ref('')
  const category = ref('')
  const accountSearch = ref('')
  const scrollPositions = new Map<string, number>()
  let selectedKey = ''

  const account = computed(() => editor.managedAccount)
  const managed = computed(() => !!editor.managedRef)
  const busy = computed(() => !!editor.busyAction || !!connections?.busyAction)
  const testing = computed(() => !!account.value && editor.busyAction === connectionActionKey(account.value.id, 'test'))
  const editing = computed(() => !!account.value && editor.busyAction === connectionActionKey(account.value.id, 'edit'))
  const provider = computed(() => account.value ? editor.providerByKey.get(account.value.provider_key) : editor.selectedProvider)
  const method = computed(() => editor.selectedProvider ? editor.selectedMethod(editor.selectedProvider) : null)
  const title = computed(() => managed.value ? account.value?.display_name || 'Account details' : connections ? 'Add connection' : 'Add Account')
  const subtitle = computed(() => {
    if (!managed.value) return connections ? 'Choose an Account for this project.' : 'Set up an external service for your projects.'
    return account.value ? provider.value?.name ?? providerLabel(account.value.provider_key) : ''
  })
  const editLabel = computed(() => {
    if (editor.editing) return 'Resume editing'
    if (account.value?.status === 'expired' && provider.value &&
        editor.authMethods(provider.value).some(item => item.key === account.value?.auth_method_key && item.interactive))
      return 'Reconnect'
    if (account.value?.provider_key === 'telegram') {
      if (account.value.auth_method_key === 'tdlib-user-session')
        return telegramAuthorizationSaved(account.value) ? 'Manage sign-in' : 'Sign in'
      if (account.value.setup_required) return 'Review verification'
    }
    return account.value && accountRowNeedsAttention(account.value) ? 'Review settings' : 'Edit settings'
  })
  const canSave = computed(() => method.value && (method.value.interactive || method.value.payload_format !== 'none') &&
    !(editor.selectedProvider?.key === 'telegram' && !editor.editing && editor.telegramApplicationConfigured === null))
  const telegramStage = computed(() => {
    if (!editor.nativeAuthorizationActive || details.value) return 'details'
    return ['connected','disconnected'].includes(editor.nativeAuthorization?.status ?? '') ? 'ready' : 'signin'
  })
  const page = computed(() => {
    if (managed.value && !settings.value) return 'overview'
    if (existing.value) return 'attach'
    return editor.selectedProvider ? 'settings' : 'catalog'
  })
  const eligible = computed(() => {
    const term = accountSearch.value.trim().toLocaleLowerCase()
    return connections?.availableAccounts.filter(row => !term || [
      row.display_name, row.provider_key, row.credential_ref, accountLabel(row), editor.providerByKey.get(row.provider_key)?.name,
    ].join(' ').toLocaleLowerCase().includes(term)) ?? []
  })
  const canAttach = computed(() => eligible.value.some(row => row.id === connections?.selectedAccountRef))

  function remember() {
    scrollPositions.set(page.value, panel.value?.body?.scrollTop ?? 0)
  }
  async function reveal(target?: string) {
    await nextTick()
    const body = panel.value?.body
    if (!body) return
    body.scrollTop = scrollPositions.get(page.value) ?? 0
    const frame = body.closest<HTMLElement>('.ui-sidepanel')
    const option = page.value === 'catalog' && selectedKey
      ? Array.from(body.querySelectorAll<HTMLElement>('[data-service]')).find(node => node.dataset.service === selectedKey)
      : null
    const focus = option || frame?.querySelector<HTMLElement>(target ?? 'input[type=search]') || frame
    focus?.focus({ preventScroll: true })
  }
  function select(key: string) {
    remember()
    if (key !== selectedKey) scrollPositions.delete('settings')
    selectedKey = key
    editor.setSelectedProvider(key)
    void reveal('#account-display-name')
  }
  function chooseExisting(value: boolean) {
    if (!connections || busy.value || existing.value === value || editor.editing) return
    if (value && editor.draftDirty) {
      discardToSelector = true
      discard.value = true
      return
    }
    remember()
    existing.value = value
    if (!value && !editor.panelOpen) editor.openAddAccount(connections.providerFilter || undefined)
    void reveal()
  }
  async function edit() {
    if (!account.value || busy.value) return
    remember()
    if (!editor.editing) await editor.openEditAccount(account.value)
    if (!editor.editing) return
    settings.value = true
    await reveal(editor.draftDirty ? '[data-back]' : '#account-display-name')
  }
  function close() {
    discard.value = false
    editor.closeAccount()
    connections?.closeAttachPanel()
    emit('close')
  }
  function confirmDiscard() {
    if (!discardToSelector) return close()
    discard.value = false
    editor.closeAccount()
    chooseExisting(true)
  }
  function requestClose() {
    discardToSelector = false
    if (busy.value) return
    if (editor.draftDirty) discard.value = true
    else close()
  }
  function back() {
    if (busy.value) return
    remember()
    if (details.value && editor.nativeAuthorizationActive) {
      details.value = false
      void reveal('[data-details]')
    } else if (settings.value) {
      settings.value = false
      void reveal('[data-edit-account]')
    } else if (page.value === 'settings' && !editor.editing) {
      editor.setSelectedProvider(null)
      void reveal()
    } else if (page.value === 'catalog' && connections) chooseExisting(true)
    else requestClose()
  }
  function resetList() {
    if (panel.value?.body) panel.value.body.scrollTop = 0
  }
  async function submit() {
    const selected = editor.selectedProvider
    if (!selected || !canSave.value || busy.value) return
    if (method.value?.interactive) {
      const url = await editor.startProvider(selected)
      if (url) window.open(url, '_self', 'noopener,noreferrer')
      return
    }
    const saved = method.value?.config?.account_kind === 'user' && !editor.editing
      ? await editor.saveAndContinueNativeAuthorization(selected)
      : await editor.saveAccount(selected, () => { details.value = false })
    if (!saved) return
    if (!editor.nativeAuthorizationActive) {
      savedHere.value = true
      settings.value = false
      existing.value = false
      scrollPositions.clear()
      void reveal('[data-edit-account]')
    }
    connections?.closeAttachPanel()
    if (!editor.panelOpen) emit('close')
    else resetList()
    emit('updated')
    await connections?.load()
  }
  async function test() {
    if (!account.value || busy.value) return
    await editor.testAccount(account.value)
    emit('updated')
  }
  async function attach() {
    if (!connections || !canAttach.value || busy.value) return
    const selected = connections.selectedAccountRef
    await connections.attachSelectedAccount()
    if (!connections.attachPanelOpen) {
      if (connections.ready && connections.activeConnections.some(row => row.id === selected))
        editor.lastSavedRef = selected
      close()
      emit('updated')
    }
  }
  async function remove() {
    if (connections) await connections.confirmDetach()
    else await editor.confirmRevoke()
    if (!account.value) close()
    emit('updated')
  }

  return {
    discard, details, savedHere, search, category, accountSearch, account, managed, busy, testing,
    editing, provider, method, title, subtitle, editLabel, canSave, telegramStage, page, eligible,
    canAttach, reveal, select, chooseExisting, edit, close, confirmDiscard, requestClose, back,
    resetList, submit, test, attach, remove,
  }
}
