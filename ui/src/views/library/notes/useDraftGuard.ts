import { onBeforeUnmount, onMounted, ref, type Ref } from 'vue'

export function useDraftGuard(dirty: Ref<boolean>, saving: Ref<boolean>) {
  const discardOpen = ref(false)
  let resolveDiscard: ((result: boolean) => void) | undefined

  function confirmDiscard() {
    if (saving.value || resolveDiscard) return Promise.resolve(false)
    if (!dirty.value) return Promise.resolve(true)
    discardOpen.value = true
    return new Promise<boolean>(resolve => { resolveDiscard = resolve })
  }

  function finishDiscard(value: boolean) {
    discardOpen.value = false
    resolveDiscard?.(value)
    resolveDiscard = undefined
  }

  function unload(event: BeforeUnloadEvent) {
    if (dirty.value || saving.value) {
      event.preventDefault()
      event.returnValue = true
    }
  }

  onMounted(() => window.addEventListener('beforeunload', unload))
  onBeforeUnmount(() => {
    window.removeEventListener('beforeunload', unload)
    finishDiscard(false)
  })

  return { discardOpen, confirmDiscard, finishDiscard }
}
