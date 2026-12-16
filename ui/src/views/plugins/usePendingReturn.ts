import { onBeforeUnmount } from 'vue'

export interface PendingReturn<T> {
  readonly visit: T | undefined
  cancel: () => void
}

/** A return can span several reads. Observe the whole window only while
 * waiting, including the shell, teleported controls and keyboard shortcuts. */
export function usePendingReturn<T>(visit: T | undefined): PendingReturn<T> {
  const controller = new AbortController()
  function cancel() {
    visit = undefined
    controller.abort()
  }
  if (visit) {
    const options = { capture: true, passive: true, signal: controller.signal }
    for (const event of ['pointerdown', 'click', 'input', 'focusin', 'keydown', 'wheel', 'touchstart', 'touchmove']) {
      window.addEventListener(event, cancel, options)
    }
    onBeforeUnmount(cancel)
  }
  return { get visit() { return visit }, cancel }
}
