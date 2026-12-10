/**
 * Visibility-aware light polling for live operational surfaces (Home, Inbox,
 * Activity). A calm console should reflect agent work without a manual refresh,
 * but it must not burn cycles in a hidden tab.
 *
 * This refreshes DATA on an interval; it does not tick clocks. Relative
 * timestamps stay computed-at-render per `lib/stackos/time.ts` — each poll that
 * updates `lastRunAt` naturally re-renders "updated Ns ago" without a watcher.
 */

import { onBeforeUnmount, onMounted, ref, type Ref } from 'vue'

export interface UsePollingOptions {
  /** Poll cadence in ms while the tab is visible. Default 20s. */
  intervalMs?: number
  /** Run once immediately during setup. Default true. */
  immediate?: boolean
  /** When false, polling is completely inactive (no immediate run, timer, or visibility listener). */
  enabled?: boolean
}

export interface UsePollingHandle {
  /** Timestamp of the last completed run, or null before the first run. */
  lastRunAt: Ref<Date | null>
  /** True while a run is in flight (prevents overlap). */
  running: Ref<boolean>
  /** Trigger a run now (used by manual refresh buttons). */
  refresh: () => Promise<void>
  /** Stop polling (keeps state). */
  pause: () => void
  /** Resume polling and run once. */
  resume: () => void
}

export function usePolling(
  task: () => void | Promise<void>,
  options: UsePollingOptions = {},
): UsePollingHandle {
  const intervalMs = options.intervalMs ?? 20_000
  const immediate = options.immediate ?? true
  const enabled = options.enabled ?? true

  const lastRunAt = ref<Date | null>(null)
  const running = ref(false)
  let timer: ReturnType<typeof setInterval> | null = null

  async function refresh(): Promise<void> {
    if (!enabled || running.value) return
    running.value = true
    try {
      await task()
      lastRunAt.value = new Date()
    } finally {
      running.value = false
    }
  }

  function startTimer(): void {
    if (!enabled || timer !== null) return
    timer = setInterval(() => {
      void refresh()
    }, intervalMs)
  }

  function stopTimer(): void {
    if (timer !== null) {
      clearInterval(timer)
      timer = null
    }
  }

  function pause(): void {
    stopTimer()
  }

  function resume(): void {
    void refresh()
    startTimer()
  }

  function onVisibilityChange(): void {
    if (typeof document === 'undefined') return
    if (document.hidden) {
      stopTimer()
    } else {
      void refresh()
      startTimer()
    }
  }

  // Run before the first render. Project-keyed route remounts can otherwise
  // expose retained store data until Vue reaches the mounted hook.
  if (enabled && immediate) void refresh()

  onMounted(() => {
    if (!enabled) return
    startTimer()
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', onVisibilityChange)
    }
  })

  onBeforeUnmount(() => {
    stopTimer()
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
  })

  return { lastRunAt, running, refresh, pause, resume }
}
