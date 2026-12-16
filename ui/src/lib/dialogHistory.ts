import { nextTick } from 'vue'
import type { RouterHistory } from 'vue-router'
import { modalRoot, onModalChange, topModal } from '@/components/ui/overlayStack'

function escapeLayer() {
  const target = document.activeElement ?? window
  target.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true, bubbles: true }))
}

/**
 * A local dialog and any nested prompts share one visit. Consume that visit
 * before Vue Router evaluates route guards. Sending the same Escape event to
 * the focused control respects nested menus, dirty checks and disabled close.
 * A route-dialog has its own visit and must keep using the route's guards.
 */
export function withDialogHistory(history: RouterHistory): RouterHistory {
  const listeners = new Set<Parameters<RouterHistory['listen']>[0]>()
  let visit: { from: string; closing: boolean } | null = null
  let unsubscribe: (() => void) | undefined
  let unlisten: (() => void) | undefined

  function sync() {
    if (!listeners.size) return
    const root = modalRoot()
    if (root && !root.hasAttribute('data-route-dialog')) {
      if (!visit) {
        visit = { from: history.location, closing: false }
        history.push(visit.from)
      }
    } else if (visit && !visit.closing) {
      visit.closing = true
      history.go(-1)
    }
  }

  function listen() {
    unsubscribe = onModalChange(() => { void nextTick(sync) })
    unlisten = history.listen((to, from, info) => {
      const previous = visit
      visit = null
      if (!previous && info.delta === -1 && modalRoot()?.hasAttribute('data-route-dialog')) {
        const top = topModal()
        if (top && !top.hasAttribute('data-route-dialog')) {
          // The route belongs to the parent. Restore its existing visit and let
          // only the local prompt handle Back, including a locked submission.
          history.go(1, false)
          escapeLayer()
          return
        }
      }
      if (previous && info.delta === -1 && to === previous.from) {
        // A replace inside the dialog (e.g. removing a deep-link query)
        // changed the page in place. Preserve that URL on dismissal.
        if (from !== to) history.replace(from)
        if (!previous.closing) escapeLayer()
        // A prompt, pending submission or child menu can retain the dialog.
        void nextTick(sync)
        return
      }
      for (const listener of listeners) listener(to, from, info)
    })
  }

  function stop() {
    unsubscribe?.()
    unlisten?.()
    visit = null
  }

  return {
    base: history.base,
    get location() { return history.location },
    get state() { return history.state },
    createHref: to => history.createHref(to),
    go: (delta, trigger) => history.go(delta, trigger),
    replace: (to, data) => history.replace(to, data),
    push(to, data) {
      // A link inside an open dialog uses its visit for the destination.
      if (visit) {
        visit = null
        history.replace(to, data)
      } else history.push(to, data)
    },
    listen(callback) {
      if (!listeners.size) listen()
      listeners.add(callback)
      return () => {
        listeners.delete(callback)
        if (!listeners.size) stop()
      }
    },
    destroy() {
      stop()
      listeners.clear()
      history.destroy()
    },
  }
}
