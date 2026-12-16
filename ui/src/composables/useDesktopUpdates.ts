import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { desktop, isDesktopShell } from '@/lib/desktop'
import type { DesktopUpdateResult, DesktopUpdateState } from '@/lib/desktop'

type UpdateAction = 'check' | 'download' | 'install'
const DISMISSED_UPDATE_VERSION_KEY = 'stackos.desktopUpdates.dismissedVersion'

export function useDesktopUpdates() {
  const isShell = ref(false)
  const updateState = ref<DesktopUpdateState | null>(null)
  const busy = ref<UpdateAction | null>(null)
  const actionError = ref<string | null>(null)
  const dismissedVersion = ref(readDismissedVersion())
  const dismissedThisSession = ref(false)
  let pollTimer: ReturnType<typeof setTimeout> | null = null
  let disposed = false
  let pollGeneration = 0

  const version = computed(() => updateInfoVersion(updateState.value?.updateInfo))
  const status = computed(() => updateState.value?.status ?? 'idle')
  const percent = computed(() => {
    const raw = updateState.value?.progress?.percent
    return typeof raw === 'number' && Number.isFinite(raw) ? Math.max(0, Math.min(100, Math.round(raw))) : null
  })
  const dismissVersion = computed(() => version.value)
  const isDismissed = computed(() => {
    const current = dismissVersion.value
    return Boolean(current && dismissedVersion.value === current)
  })

  const promptVisible = computed(() => {
    if (!isShell.value || !updateState.value?.enabled || isDismissed.value || dismissedThisSession.value) return false
    return (
      status.value === 'available' ||
      status.value === 'preparing' ||
      status.value === 'downloading' ||
      status.value === 'downloaded' ||
      status.value === 'installing' ||
      Boolean(actionError.value)
    )
  })
  const canDismiss = computed(() => promptVisible.value)

  const canClick = computed(
    () =>
      status.value === 'available' ||
      status.value === 'downloaded' ||
      Boolean(actionError.value),
  )

  function clearPoll(): void {
    pollGeneration++
    if (pollTimer) clearTimeout(pollTimer)
    pollTimer = null
  }

  function dismissPrompt(): void {
    const current = dismissVersion.value
    if (current) {
      dismissedVersion.value = current
      writeDismissedVersion(current)
    } else {
      dismissedThisSession.value = true
    }
    clearPoll()
  }

  function applyResult(result: DesktopUpdateResult | DesktopUpdateState | null): void {
    if (!result) return
    const nextState = hasStateEnvelope(result) ? result.state : result
    if (isUpdateState(nextState)) updateState.value = nextState
  }

  async function refreshState(surfaceErrors = false): Promise<void> {
    const generation = pollGeneration
    const state = await desktop.updateState()
    if (disposed || generation !== pollGeneration) return
    applyResult(state)
    if (surfaceErrors && status.value === 'error') {
      actionError.value =
        updateState.value?.lastError || updateState.value?.reason || 'StackOS could not complete the update.'
    }
    if (busy.value === 'download' || busy.value === 'install' || ['downloading', 'preparing', 'installing'].includes(status.value)) {
      scheduleUpdatePoll(surfaceErrors)
    }
  }

  async function runCheck(showErrors = false): Promise<void> {
    busy.value = 'check'
    try {
      const result = await desktop.checkForUpdates()
      applyResult(result)
      actionError.value = null
      if (!result?.ok && showErrors) {
        actionError.value = result?.reason || 'StackOS could not read the update feed.'
      }
    } finally {
      busy.value = null
    }
  }

  async function runDownload(): Promise<void> {
    busy.value = 'download'
    actionError.value = null
    // Native downloadUpdate resolves after the file is ready. Poll its real
    // progress while it runs, retiring pending reads at the final result.
    scheduleUpdatePoll(true)
    try {
      const result = await desktop.downloadUpdate()
      clearPoll()
      applyResult(result)
      if (!result?.ok) {
        actionError.value = result?.reason || 'StackOS could not download the update.'
        return
      }
      if (status.value === 'downloading') scheduleUpdatePoll(true)
    } finally {
      busy.value = null
    }
  }

  async function runInstall(): Promise<void> {
    busy.value = 'install'
    actionError.value = null
    scheduleUpdatePoll(true)
    try {
      const result = await desktop.installUpdate()
      clearPoll()
      applyResult(result)
      if (!result?.ok) {
        if (result?.reason === 'download the update before installing') return
        actionError.value = result?.reason || 'StackOS could not install the downloaded update.'
        return
      }
      if (['preparing', 'installing'].includes(status.value)) scheduleUpdatePoll(true)
    } finally {
      busy.value = null
    }
  }

  async function runPrimaryAction(): Promise<void> {
    if (busy.value || !promptVisible.value) return
    if (actionError.value) {
      await runCheck(true)
      return
    }
    if (status.value === 'available') {
      await runDownload()
    } else if (status.value === 'downloaded') {
      await runInstall()
    }
  }

  function scheduleUpdatePoll(surfaceErrors = false): void {
    clearPoll()
    if (disposed || isDismissed.value || dismissedThisSession.value) return
    pollTimer = setTimeout(async () => {
      await refreshState(surfaceErrors)
    }, 1500)
  }

  onMounted(async () => {
    isShell.value = isDesktopShell()
    if (!isShell.value) return
    await refreshState()
    if (disposed) return
    if (status.value === 'idle' || status.value === 'not-available' || status.value === 'error') {
      await runCheck(false)
    }
  })

  onBeforeUnmount(() => {
    disposed = true
    clearPoll()
  })

  return {
    isShell,
    updateState,
    busy,
    actionError,
    status,
    version,
    percent,
    promptVisible,
    canClick,
    canDismiss,
    refreshState,
    runCheck,
    runDownload,
    runInstall,
    runPrimaryAction,
    dismissPrompt,
  }
}

function updateInfoVersion(info: unknown): string | null {
  if (!info || typeof info !== 'object') return null
  const version = (info as { version?: unknown }).version
  return typeof version === 'string' && version.trim() ? version : null
}

function hasStateEnvelope(value: DesktopUpdateResult | DesktopUpdateState): value is DesktopUpdateResult {
  return 'state' in value
}

function isUpdateState(value: unknown): value is DesktopUpdateState {
  return Boolean(value && typeof value === 'object' && typeof (value as { status?: unknown }).status === 'string')
}

function readDismissedVersion(): string | null {
  if (typeof window === 'undefined') return null
  return window.localStorage.getItem(DISMISSED_UPDATE_VERSION_KEY)
}

function writeDismissedVersion(version: string): void {
  if (typeof window === 'undefined') return
  window.localStorage.setItem(DISMISSED_UPDATE_VERSION_KEY, version)
}
