// Shared toast queue. Optional stable keys replace a notice in place, and
// optional actions stay with the caller. Attention notices may pass a zero TTL.
//
// Constraints (deliberate, terse on purpose):
// - Auto-dismiss after 5 s.
// - At most 3 stacked: oldest is evicted when a 4th arrives.
// - Caller can pass `kind: 'error' | 'success' | 'warning' | 'info'` and an optional
//   `detail` string for a second line.
// - Toasts are addressable via the returned `id` so a caller can dismiss
//   programmatically (e.g. once a long-running save finishes).

import { ref } from 'vue'
import { defineStore } from 'pinia'

export type ToastKind = 'error' | 'success' | 'info' | 'warning'

interface ToastOptions {
  key?: string
  deferInModal?: boolean
  annotation?: { label: string; detail: string }
  actionLabel?: string
  onAction?: () => void
}

export interface Toast extends ToastOptions {
  id: number
  kind: ToastKind
  title: string
  detail?: string
  createdAt: number
}

const DEFAULT_TTL_MS = 5_000
const MAX_STACK = 3

export const useToastsStore = defineStore('toasts', () => {
  const items = ref<Toast[]>([])
  type Timer = { remaining: number; started: number; handle?: ReturnType<typeof setTimeout> }
  const timers = new Map<number, Timer>()
  let modalOpen = false
  let nextId = 1

  function start(id: number, timer: Timer) {
    timer.started = Date.now()
    timer.handle = setTimeout(() => dismiss(id), timer.remaining)
  }

  function clearTimer(id: number) {
    clearTimeout(timers.get(id)?.handle)
    timers.delete(id)
  }

  // Count only time the operator can see the notice. Revisions replace the
  // timer even while a drawer is open, and persistent notices never get one.
  function setModalOpen(open: boolean) {
    if (modalOpen === open) return
    modalOpen = open
    for (const { id, deferInModal } of items.value) {
      const timer = timers.get(id)
      if (!deferInModal || !timer) continue
      if (open) {
        clearTimeout(timer.handle)
        timer.remaining -= Date.now() - timer.started
      } else start(id, timer)
    }
  }

  function add(kind: ToastKind, title: string, detail?: string, ttlMs = DEFAULT_TTL_MS, options: ToastOptions = {}): number {
    const existing = options.key ? items.value.find((t) => t.key === options.key) : undefined
    const id = existing?.id ?? nextId++
    const toast: Toast = { id, kind, title, detail, createdAt: Date.now(), ...options }
    if (existing) {
      clearTimer(id)
      items.value.splice(items.value.indexOf(existing), 1, toast)
    } else items.value.push(toast)
    while (items.value.length > MAX_STACK) {
      const evicted = items.value.shift()
      if (evicted) clearTimer(evicted.id)
    }
    if (ttlMs > 0) {
      const timer = { remaining: ttlMs, started: 0 }
      timers.set(id, timer)
      if (!modalOpen || !options.deferInModal) start(id, timer)
    }
    return id
  }

  function error(title: string, detail?: string): number {
    return add('error', title, detail)
  }
  function success(title: string, detail?: string): number {
    return add('success', title, detail)
  }
  function info(title: string, detail?: string): number {
    return add('info', title, detail)
  }

  function dismiss(id: number): void {
    const idx = items.value.findIndex((t) => t.id === id)
    if (idx >= 0) items.value.splice(idx, 1)
    clearTimer(id)
  }

  function clear(): void {
    for (const timer of timers.values()) clearTimeout(timer.handle)
    timers.clear()
    items.value = []
  }

  return { items, add, error, success, info, dismiss, clear, setModalOpen }
})
