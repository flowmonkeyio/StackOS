import { afterEach, expect, it } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter, RouterView, useRoute } from 'vue-router'
import { defineComponent, ref } from 'vue'
import { UiDialog } from '@/components/ui'
import { withDialogHistory } from '@/lib/dialogHistory'

enableAutoUnmount(afterEach)

const Probe = defineComponent({
  components: { UiDialog },
  setup() {
    const editor = ref(false)
    const confirm = ref(false)
    const dirty = ref(false)
    const pending = ref(false)
    const route = useRoute()
    function close() {
      if (dirty.value) confirm.value = true
      else editor.value = false
    }
    return { editor, confirm, dirty, pending, route, close }
  },
  template: `
    <button id="edit" @click="editor = true">Edit</button>
    <UiDialog :model-value="editor" title="Editor" :no-escape="pending" @close="close">
      <button id="draft" @click="dirty = !dirty">Edit draft</button>
      <button id="pending" @click="pending = !pending">Toggle pending</button>
      <RouterLink to="/other">Other page</RouterLink>
    </UiDialog>
    <UiDialog v-model="confirm" title="Discard?" />
    <UiDialog :model-value="!!route.query.detail" route-dialog title="Detail" />`,
})

async function setup() {
  const history = withDialogHistory(createMemoryHistory())
  const router = createRouter({ history, routes: [
    { path: '/other', component: { template: '<div>Other page</div>' } },
    { path: '/', component: Probe },
  ] })
  await router.push('/other')
  await router.push('/')
  const app = mount(RouterView, { attachTo: document.body, global: { plugins: [router] } })
  const open = async () => {
    const trigger = app.get('#edit')
    ;(trigger.element as HTMLElement).focus()
    await trigger.trigger('click')
    await flushPromises()
  }
  const back = async () => { router.back(); await flushPromises() }
  return { router, open, back }
}
const dialogs = () => Array.from(document.querySelectorAll('[role=dialog] h2'), h => h.textContent)
const press = async (selector: string) => {
  document.querySelector<HTMLButtonElement>(selector)!.click()
  await flushPromises()
}

it('consumes one history entry per page dialog, including nested draft and pending checks', async () => {
  const { router, open, back } = await setup()
  await open()
  await press('#pending')
  await back()
  expect(router.currentRoute.value.path).toBe('/')
  expect(dialogs()).toEqual(['Editor'])
  await press('#pending')
  await press('#draft')
  await back()
  expect(dialogs()).toEqual(['Editor', 'Discard?'])
  await back()
  expect(dialogs()).toEqual(['Editor'])
  await press('#draft')
  await back()
  expect(dialogs()).toEqual([])
  expect(document.activeElement?.id).toBe('edit')
  await open()
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
  await flushPromises()
  await back()
  expect(router.currentRoute.value.path).toBe('/other')
})

it('leaves router-backed dialogs under their existing route and guards', async () => {
  const { router, back } = await setup()
  await router.push('/?detail=abc')
  await flushPromises()
  expect(dialogs()).toEqual(['Detail'])
  await back()
  expect(router.currentRoute.value.fullPath).toBe('/')
  expect(dialogs()).toEqual([])
})

it('does not leave a duplicate visit when navigating from a dialog', async () => {
  const { router, open, back } = await setup()
  await open()
  await press('[role=dialog] a')
  expect(router.currentRoute.value.path).toBe('/other')
  await back()
  expect(router.currentRoute.value.path).toBe('/')
  await back()
  expect(router.currentRoute.value.path).toBe('/other')
})
