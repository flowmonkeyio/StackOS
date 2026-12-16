import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'

import { overlayTransition } from './overlayStack'
import UiDialog from './UiDialog.vue'
import UiDropdownMenu from './UiDropdownMenu.vue'
import UiPopover from './UiPopover.vue'
import UiSidePanel from './UiSidePanel.vue'

// Use Vue's real transition. A stub removes the leaving DOM synchronously and
// cannot reproduce Tab entering a dismissed layer before the next paint.
const cases = [
  ['dialog', `<button @click="open = true">Open</button>
    <UiDialog v-model="open" title="Options">
      <button data-action @click="action">Choose</button>
    </UiDialog>`],
  ['drawer', `<button @click="open = true">Open</button>
    <UiSidePanel v-model="open" title="Options">
      <button data-action @click="action">Choose</button>
    </UiSidePanel>`],
  ['popover', `<UiPopover aria-label="Options">
    <template #trigger="{ toggle }"><button data-popover-trigger @click="toggle">Open</button></template>
    <button data-action @click="action">Choose</button>
  </UiPopover>`],
  ['menu', `<UiDropdownMenu aria-label="Options" :items="[{ key: 'choose', label: 'Choose', onSelect: action }]">
    <template #trigger="{ toggle }"><button data-dropdown-trigger @click="toggle">Open</button></template>
  </UiDropdownMenu>`],
] as const

describe('overlay transitions', () => {
  it.each([
    ['UiSidePanel', 'ui-sidepanel-slide'],
    ['UiDialog', 'ui-dialog-slide'],
  ])('enters an already-open %s on each visit and traps Tab before the first paint', async (component, transition) => {
    const wrapper = mount({
      components: { UiDialog, UiSidePanel },
      data: () => ({ visit: 0, open: false }),
      template: `<button @click="visit++; open = true">Open</button>
        <${component} :key="visit" v-model="open" title="Options">
          <input data-autofocus>
        </${component}>`,
    }, { attachTo: document.body, global: { stubs: { transition: false } } })
    try {
      const trigger = wrapper.get('button').element
      trigger.focus()
      let previous: Element | undefined
      for (let visit = 0; visit < 2; visit++) {
        trigger.click()
        await nextTick()
        await nextTick()
        if (previous) expect(previous.isConnected).toBe(false)
        const input = document.activeElement as HTMLInputElement
        expect(input.matches('input[data-autofocus]')).toBe(true)
        expect(input.value).toBe('')
        const frame = input.closest('[role=dialog]')!
        expect(frame.parentElement!.classList).toContain(transition + '-enter-from')
        expect(frame.parentElement!.classList).toContain(transition + '-enter-active')
        input.value = 'First draft'
        const tab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true })
        input.dispatchEvent(tab)
        expect(tab.defaultPrevented).toBe(true)
        expect(document.activeElement).toBe(frame.querySelector('button'))
        window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
        await nextTick()
        expect(document.activeElement).toBe(trigger)
        expect(frame.hasAttribute('inert')).toBe(true)
        previous = frame.parentElement!
        expect(previous.isConnected).toBe(true)
      }
    } finally {
      wrapper.unmount()
    }
  })

  it('replaces a leaving child and its scrim while keeping the active parent and its draft', async () => {
    const wrapper = mount({
      components: { UiDialog, UiSidePanel },
      data: () => ({ confirm: false, detail: false }),
      template: `<UiSidePanel :model-value="true" title="Editor">
          <input aria-label="Draft">
          <button data-autofocus @click="confirm = true">Confirm</button>
          <button data-detail @click="detail = true">Details</button>
        </UiSidePanel>
        <UiDialog v-model="confirm" title="Confirm" />
        <UiSidePanel v-model="detail" title="Details" />`,
    }, { attachTo: document.body, global: { stubs: { transition: false } } })
    try {
      await nextTick()
      const details = document.querySelector<HTMLButtonElement>('[data-detail]')!
      const parent = details.closest<HTMLElement>('[role=dialog]')!
      const draft = parent.querySelector('input')!
      draft.value = 'Unsubmitted'
      const confirm = parent.querySelector<HTMLButtonElement>('[data-autofocus=""]')!
      expect(document.activeElement).toBe(confirm)
      confirm.click()
      await nextTick()
      await nextTick()
      const scrim = document.activeElement!.closest('.ui-dialog__overlay')!
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
      await nextTick()
      expect(scrim.isConnected).toBe(true)
      expect(document.activeElement).toBe(confirm)
      details.focus()
      details.click()
      await nextTick()
      await nextTick()
      expect(scrim.isConnected).toBe(false)
      expect(parent.isConnected).toBe(true)
      expect(draft.value).toBe('Unsubmitted')
      expect(document.activeElement?.closest('[role=dialog]')?.querySelector('h2')?.textContent).toBe('Details')
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
      await nextTick()
      expect(document.activeElement).toBe(details)
      expect(document.body.style.overflow).toBe('hidden')
    } finally {
      wrapper.unmount()
    }
  })

  it('restores a reused surface after leave cancellation without enabling previously inert content', async () => {
    const action = vi.fn()
    const wrapper = mount({
      setup: () => ({ overlayTransition, action }),
      data: () => ({ open: true }),
      template: `<Transition v-bind="overlayTransition">
        <div v-show="open" role="menu" tabindex="-1">
          <button @click="action">Choose</button>
          <section inert>Unavailable</section>
        </div>
      </Transition>`,
    }, { attachTo: document.body, global: { stubs: { transition: false } } })
    try {
      const surface = wrapper.get('[role="menu"]')
      const button = wrapper.get('button')
      await wrapper.setData({ open: false })
      expect(button.element.hasAttribute('inert')).toBe(true)
      await wrapper.setData({ open: true })
      expect(wrapper.get('[role="menu"]').element).toBe(surface.element)
      expect(surface.attributes('tabindex')).toBe('-1')
      expect(surface.attributes('aria-hidden')).toBeUndefined()
      expect(button.element.hasAttribute('inert')).toBe(false)
      expect(wrapper.get('section').element.hasAttribute('inert')).toBe(true)
      await button.trigger('click')
      expect(action).toHaveBeenCalledTimes(1)
    } finally {
      wrapper.unmount()
    }
  })

  it.each(cases)('retires the %s at leave start and restores interaction on rapid reopen', async (_, template) => {
    const action = vi.fn()
    const wrapper = mount({
      components: { UiDialog, UiSidePanel, UiPopover, UiDropdownMenu },
      data: () => ({ open: false, action }),
      template,
    }, { attachTo: document.body, global: { stubs: { transition: false } } })
    try {
      const trigger = wrapper.get('button').element
      const show = async () => {
        trigger.focus()
        trigger.click()
        await nextTick()
        await nextTick()
        return Array.from(document.querySelectorAll<HTMLElement>('[data-action], [role="menuitem"]')).at(-1)!
      }
      const previous = await show()
      expect(previous.isConnected).toBe(true)
      expect(previous.closest('[inert]')).toBeNull()
      document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
      await nextTick()
      expect(document.activeElement).toBe(trigger)
      expect(previous.isConnected).toBe(true)
      expect(previous.closest('[inert]')).not.toBeNull()
      const retiring = previous.closest('[aria-hidden="true"]')!
      expect(retiring).not.toBeNull()
      expect(retiring.hasAttribute('tabindex')).toBe(false)
      // The empty fading surface must absorb stray input. jsdom also
      // dispatches synthetic clicks into inert content, unlike real pointers.
      const down = new MouseEvent('mousedown', { bubbles: true, cancelable: true })
      retiring.dispatchEvent(down)
      expect(down.defaultPrevented).toBe(true)
      previous.click()
      expect(action).not.toHaveBeenCalled()
      expect(document.activeElement).toBe(trigger)

      const current = await show()
      expect(current.isConnected).toBe(true)
      expect(current.closest('[inert], [aria-hidden="true"]')).toBeNull()
      expect(current.closest('[role="dialog"], [role="menu"]')?.contains(document.activeElement)).toBe(true)
      current.click()
      expect(action).toHaveBeenCalledTimes(1)
    } finally {
      wrapper.unmount()
    }
  })
})
