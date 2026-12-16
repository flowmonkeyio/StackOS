import { onBeforeUnmount, ref } from 'vue'
import { zIndex } from '@/design/tokens'

export interface OverlayEntry {
  layer: number
  returnFocus: HTMLElement | null
  element: () => HTMLElement | null
  lockScroll: boolean
  parent: OverlayEntry | null
}

const stack: OverlayEntry[] = []
let previousBodyOverflow = ''

const modalListeners = new Set<() => void>()

/** Read after the current render, when the first frame and its route owner exist. */
export function modalRoot(): HTMLElement | null {
  return stack.find(entry => entry.lockScroll)?.element() ?? null
}

export function topModal(): HTMLElement | null {
  return [...stack].reverse().find(entry => entry.lockScroll)?.element() ?? null
}

export function onModalChange(listener: () => void) {
  modalListeners.add(listener)
  return () => modalListeners.delete(listener)
}

/** Floating notices yield as soon as a modal registers, before its frame mounts. */
export function useModalOpen(onChange?: (open: boolean) => void) {
  const open = ref(false)
  function sync() {
    open.value = stack.some(entry => entry.lockScroll)
    onChange?.(open.value)
  }
  sync()
  onBeforeUnmount(onModalChange(sync))
  return open
}

/** Shared opening order, logical portal ownership and modal scroll locking. */
export function openOverlay(
  element: OverlayEntry['element'],
  lockScroll = true,
  opener = document.activeElement instanceof HTMLElement ? document.activeElement : null,
): OverlayEntry {
  if (lockScroll && !stack.some(entry => entry.lockScroll)) {
    previousBodyOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
  }
  const entry: OverlayEntry = {
    layer: (stack.at(-1)?.layer ?? zIndex.overlay) + 2,
    returnFocus: opener,
    element,
    lockScroll,
    parent: [...stack].reverse().find(entry => opener && entry.element()?.contains(opener)) ?? null,
  }
  stack.push(entry)
  if (lockScroll) modalListeners.forEach(listener => listener())
  return entry
}

export function isTopOverlay(entry: OverlayEntry | null): boolean {
  return entry !== null && stack.at(-1) === entry
}

export function canFocusControl(target: HTMLElement): boolean {
  const top = stack.at(-1)
  return !top || !!top.element()?.contains(target)
}

/** A portaled child is inside its parent for outside-pointer handling. */
export function overlayContains(entry: OverlayEntry | null, target: Node): boolean {
  if (!entry) return false
  return Boolean(entry.element()?.contains(target))
    || stack.some(child => child.parent === entry && overlayContains(child, target))
}

export function closeOverlay(entry: OverlayEntry | null): void {
  if (!entry) return
  const index = stack.indexOf(entry)
  if (index < 0) return
  const wasTop = isTopOverlay(entry)
  // A lower overlay may unmount before its child; keep the final return target alive.
  for (const later of stack.slice(index + 1)) {
    if (later.returnFocus && entry.element()?.contains(later.returnFocus)) later.returnFocus = entry.returnFocus
    if (later.parent === entry) later.parent = entry.parent
  }
  stack.splice(index, 1)
  if (entry.lockScroll) modalListeners.forEach(listener => listener())
  if (entry.lockScroll && !stack.some(item => item.lockScroll)) document.body.style.overflow = previousBodyOverflow
  if (wasTop && entry.returnFocus?.isConnected) entry.returnFocus.focus({ preventScroll: true })
}

// A transition can keep the unmounted view in the document for several
// frames. Retire its controls now, but keep the outer surface as a hit target
// so a second click cannot activate a control underneath the fading layer.
const restoreLayer = new WeakMap<Element, () => void>()
const pointerEvents = ['pointerdown', 'mousedown', 'click'] as const

function absorb(event: Event) {
  event.preventDefault()
  event.stopImmediatePropagation()
}

function restore(element: Element) {
  restoreLayer.get(element)?.()
  restoreLayer.delete(element)
}

export const overlayTransition = {
  onBeforeLeave(element: Element) {
    const content = Array.from(element.children).filter(child => !child.hasAttribute('inert'))
    const tabIndex = element.getAttribute('tabindex')
    for (const child of content) child.setAttribute('inert', '')
    element.removeAttribute('tabindex')
    element.setAttribute('aria-hidden', 'true')
    for (const event of pointerEvents) element.addEventListener(event, absorb, true)

    restoreLayer.set(element, () => {
      for (const child of content) child.removeAttribute('inert')
      if (tabIndex !== null) element.setAttribute('tabindex', tabIndex)
      element.removeAttribute('aria-hidden')
      for (const event of pointerEvents) element.removeEventListener(event, absorb, true)
    })
  },
  onBeforeEnter: restore,
  onLeaveCancelled: restore,
}
