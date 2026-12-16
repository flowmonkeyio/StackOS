import './modalLayer.css'
import { nextTick, onBeforeUnmount, ref, useTemplateRef } from 'vue'
import { closeOverlay, isTopOverlay, openOverlay, overlayTransition, type OverlayEntry } from './overlayStack'

// A keyed visit has a new Vue Transition and cannot finish the previous
// instance's leave. Track only unmounted modal backdrops, never live parents
// or independently portaled menus.
const leavingModals = new Set<Element>()
export const modalTransition = {
  ...overlayTransition,
  onLeave(element: Element) {
    leavingModals.add(element)
  },
  onAfterLeave(element: Element) {
    leavingModals.delete(element)
  },
  onLeaveCancelled(element: Element) {
    leavingModals.delete(element)
    overlayTransition.onLeaveCancelled(element)
  },
}

const controls = 'a[href],button,input:not([type="hidden"]),textarea,select,summary,[tabindex]'

function available(element: HTMLElement) {
  if (element.matches(':disabled') || element.closest('[hidden],[inert],[aria-hidden="true"]')) return false
  const details = element.closest('details:not([open])')
  if (details && !details.querySelector('summary')?.contains(element)) return false
  return element.checkVisibility?.({ visibilityProperty: true }) ?? true
}

/** Native constraints can stop submission before the dialog sees a submit event. */
export function revealInvalidControl(target: HTMLElement, body: HTMLElement | null) {
  if (!available(target)) return
  target.focus({ preventScroll: true })
  const field = target.closest<HTMLElement>('.ui-form-field') ?? target
  const region = body && field.offsetHeight > body.clientHeight - 24 ? target : field
  region.scrollIntoView?.({ block: 'nearest', inline: 'nearest', behavior: 'instant' })
}

function trapFocus(event: KeyboardEvent, frame: HTMLElement) {
  const targets = Array.from(frame.querySelectorAll<HTMLElement>(controls))
    .filter(el => el.tabIndex >= 0 && available(el))
  const active = document.activeElement as HTMLElement
  if (!targets.includes(active) || active === (event.shiftKey ? targets[0] : targets.at(-1))) {
    event.preventDefault()
    const target = event.shiftKey ? targets.at(-1) : targets[0]
    if (target) target.focus()
    else frame.focus({ preventScroll: true })
  }
}

// Small confirmations belong beside their originating control. Constrain the
// prompt to its parent when there is room, keeping the triggering click clear.
function placePrompt(frame: HTMLElement, parent: HTMLElement, trigger: HTMLElement | null) {
  const bounds = parent.getBoundingClientRect()
  const margin = 12
  const width = frame.offsetWidth
  const height = frame.offsetHeight
  const left = Math.max(margin, bounds.left + margin)
  const top = Math.max(margin, bounds.top + margin)
  const right = Math.min(window.innerWidth - margin, bounds.right - margin)
  const bottom = Math.min(window.innerHeight - margin, bounds.bottom - margin)
  let x = right - width
  let y = (top + bottom - height) / 2
  if (trigger && parent.contains(trigger)) {
    const anchor = trigger.getBoundingClientRect()
    const footer = trigger.closest('footer')
    const header = trigger.closest('header')
    const above = (footer ?? trigger).getBoundingClientRect().top - height - margin
    const below = (header ?? trigger).getBoundingClientRect().bottom + margin
    y = footer || (!header && (above >= top || below + height - bottom > top - above)) ? above : below
    if (!footer && !header) x = anchor.left + (anchor.width - width) / 2
    else if (anchor.right < bounds.left + bounds.width / 2) x = left
  }
  frame.style.left = Math.max(margin, Math.min(Math.max(left, x), right - width)) + 'px'
  frame.style.top = Math.max(margin, Math.min(Math.max(top, y), bottom - height)) + 'px'
}

/** Shared lifecycle for UiDialog and UiSidePanel. The overlay stack owns
 * portal order, scroll locking and return focus, including during unmount. */
export function useModalLayer(
  dismiss: () => void,
  canEscape: () => boolean = () => true,
  isPrompt: () => boolean = () => false,
) {
  const frame = useTemplateRef<HTMLElement>('frame')
  const overlay = useTemplateRef<HTMLElement>('overlay')
  const body = useTemplateRef<HTMLElement>('body')
  const scrollable = ref(false)
  let entry: OverlayEntry | null = null
  let observer: MutationObserver | undefined
  let resize: ResizeObserver | undefined

  function measure() {
    const el = body.value
    scrollable.value = !!el && el.scrollHeight > el.clientHeight + 2
    const parent = entry?.parent?.element()
    if (entry?.parent?.lockScroll && frame.value && parent && isPrompt()) placePrompt(frame.value, parent, entry.returnFocus)
  }

  function retainFocus() {
    if (!frame.value || !isTopOverlay(entry)) return
    const active = document.activeElement
    if (!frame.value.contains(active) || active?.matches(':disabled')) frame.value.focus({ preventScroll: true })
  }

  function onKey(event: KeyboardEvent) {
    if (!frame.value || !isTopOverlay(entry)) return
    if (event.key === 'Escape' && canEscape()) {
      event.preventDefault()
      event.stopImmediatePropagation()
      dismiss()
    } else if (event.key === 'Tab') trapFocus(event, frame.value)
  }

  async function onSubmit(event: Event) {
    const form = event.target
    if (!(form instanceof HTMLFormElement)) return
    // Let the submitting owner render its validation. Do not intercept typing
    // or move focus to a retained error in another form.
    await Promise.resolve()
    await nextTick()
    if (!isTopOverlay(entry) || !frame.value?.contains(form)) return
    const invalid = Array.from(form.querySelectorAll<HTMLElement>('[aria-invalid="true"]'))
      .map(el => el.matches(controls) ? el : el.querySelector<HTMLElement>(controls))
      .find(el => el && available(el))
    const target = invalid ?? form.querySelector<HTMLElement>('[role="alert"][tabindex="-1"]')
    if (target) revealInvalidControl(target, body.value)
  }

  function opening() {
    entry ??= openOverlay(() => frame.value)
    window.addEventListener('keydown', onKey)
  }

  async function mounted() {
    const active = entry
    if (!active || !frame.value || !overlay.value) return
    // Keep the old click shield until the new backdrop can take its place.
    for (const backdrop of leavingModals) backdrop.remove()
    leavingModals.clear()
    overlay.value.style.zIndex = String(active.layer)
    frame.value.style.zIndex = String(active.layer + 1)
    if (isPrompt() && active.parent?.lockScroll) overlay.value.setAttribute('data-contextual', '')
    await nextTick()
    const node = frame.value
    if (!node || !body.value || active !== entry) return
    measure()
    if (isTopOverlay(active)) {
      const target = Array.from(node.querySelectorAll<HTMLElement>('[data-autofocus]:not([data-autofocus="fallback"]),[autofocus]')).find(available)
        ?? Array.from(node.querySelectorAll<HTMLElement>(controls)).find(el => el.tabIndex >= 0 && available(el))
        ?? node
      target.focus({ preventScroll: true })
    }
    observer = new MutationObserver(() => { measure(); retainFocus() })
    observer.observe(node, {
      subtree: true, childList: true, characterData: true, attributes: true,
      attributeFilter: ['disabled', 'hidden', 'open'],
    })
    if (typeof ResizeObserver !== 'undefined') {
      resize = new ResizeObserver(measure)
      resize.observe(body.value)
      resize.observe(node)
      const parent = active.parent?.element()
      if (parent && isPrompt()) resize.observe(parent)
    }
    window.addEventListener('resize', measure)
  }

  function closed() {
    observer?.disconnect()
    resize?.disconnect()
    window.removeEventListener('resize', measure)
    window.removeEventListener('keydown', onKey)
    closeOverlay(entry)
    entry = null
    scrollable.value = false
  }

  onBeforeUnmount(closed)
  return { frame, body, scrollable, opening, mounted, closed, onSubmit }
}
