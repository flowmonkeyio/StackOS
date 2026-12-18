import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { h } from 'vue'

import UiDialog from './UiDialog.vue'
import UiSidePanel from './UiSidePanel.vue'
import UiDropdownMenu from './UiDropdownMenu.vue'

enableAutoUnmount(afterEach)
afterEach(() => vi.restoreAllMocks())

describe('UiDropdownMenu', () => {
  it('moves between a row and its secondary action without activating the primary command', async () => {
    const select = vi.fn()
    const remove = vi.fn()
    const wrapper = mount(UiDropdownMenu, {
      attachTo: document.body,
      props: { items: [
        { key: 'one', label: 'One', onSelect: select, secondary: { label: 'Remove one', icon: 'trash', disabled: true, onSelect: remove } },
        { key: 'two', label: 'Two', onSelect: select, secondary: { label: 'Remove two', icon: 'trash', onSelect: remove } },
        { key: 'add', label: 'Add', onSelect: select },
      ] },
      slots: { trigger: ({ toggle }: { toggle: () => void }) => h('button', { 'data-dropdown-trigger': '', onClick: toggle }, 'Open') },
    })
    const trigger = wrapper.get('button')
    await trigger.trigger('click')
    const menu = wrapper.get('[role="menu"]')
    const active = () => document.getElementById(menu.attributes('aria-activedescendant')!)!
    const key = (key: string) => menu.trigger('keydown', { key })
    expect(menu.find('button button').exists()).toBe(false)
    await key('ArrowRight')
    expect(active().textContent).toBe('One')
    await key('ArrowDown')
    expect(active().textContent).toBe('Two')
    await key('ArrowRight')
    expect(active().getAttribute('aria-label')).toBe('Remove two')
    await key('ArrowLeft')
    expect(active().textContent).toBe('Two')
    await key('ArrowRight')
    await key('ArrowDown')
    expect(active().textContent).toBe('Add')
    await key('ArrowUp')
    await key('ArrowRight')
    await key('Enter')
    expect(remove).toHaveBeenCalledTimes(1)
    expect(select).not.toHaveBeenCalled()
    expect(wrapper.find('[role="menu"]').exists()).toBe(false)
    expect(document.activeElement).toBe(trigger.element)
  })

  it('portals outside a scrolling ancestor, clamps to the viewport and accepts panel clicks', async () => {
    const host = document.createElement('div')
    document.body.append(host)
    const select = vi.fn()
    const wrapper = mount(UiDropdownMenu, {
      attachTo: document.body,
      props: { portalTarget: host, items: [{ key: 'rename', label: 'Rename project…', onSelect: select }] },
      slots: { trigger: ({ toggle }: { toggle: () => void }) => h('button', { 'data-dropdown-trigger': '', onClick: toggle }, 'Open') },
    })
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      return this.matches('[role="menu"]')
        ? { left: 0, right: 180, top: 0, bottom: 200, width: 180, height: 200 } as DOMRect
        : { left: 1000, right: 1020, top: 740, bottom: 760, width: 20, height: 20 } as DOMRect
    })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    const panel = host.querySelector<HTMLElement>('[role="menu"]')!
    expect(panel).not.toBeNull()
    expect(panel.style.position).toBe('fixed')
    expect(parseFloat(panel.style.left)).toBe(window.innerWidth - 180 - 12)
    expect(parseFloat(panel.style.top)).toBe(536)
    window.dispatchEvent(new Event('resize'))
    await flushPromises()
    expect(parseFloat(panel.style.left) + 180).toBeLessThanOrEqual(window.innerWidth - 12)
    panel.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    await flushPromises()
    expect(host.querySelector('[role="menu"]')).not.toBeNull()
    panel.querySelector('button')!.click()
    await flushPromises()
    expect(select).toHaveBeenCalledTimes(1)
    expect(host.querySelector('[role="menu"]')).toBeNull()
    wrapper.unmount()
    host.remove()
  })
  it('keeps Escape, keyboard movement, scroll and return focus with the top layer', async () => {
    const opener = document.createElement('button')
    document.body.append(opener)
    opener.focus()
    const initial = document.body.style.overflow
    const wrapper = mount({
      components: { UiSidePanel, UiDialog, UiDropdownMenu },
      data: () => ({ drawer: true, nested: false, host: document.body }),
      template: `
        <UiSidePanel v-model="drawer" title="Drawer">
          <button id="launch" @click="nested = true">Open settings</button>
          <UiDialog v-model="nested" title="Settings">
            <UiDropdownMenu aria-label="Actions" :portal-target="host"
              :items="[{ key: 'one', label: 'One' }, { key: 'two', label: 'Two' }]">
              <template #trigger="{ toggle }"><button id="actions" @click="toggle">Actions</button></template>
            </UiDropdownMenu>
          </UiDialog>
        </UiSidePanel>
      `,
    }, { attachTo: document.body })
    await flushPromises()
    const launch = document.querySelector<HTMLButtonElement>('#launch')!
    launch.focus()
    launch.click()
    await flushPromises()
    const trigger = document.querySelector<HTMLButtonElement>('#actions')!
    const body = document.querySelector<HTMLElement>('.ui-dialog__body')!
    body.scrollTop = 60
    trigger.focus()
    trigger.click()
    await flushPromises()
    const key = async (key: string) => {
      document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))
      await flushPromises()
    }
    await key('End')
    const menu = document.querySelector<HTMLElement>('[role="menu"]')!
    expect(document.activeElement).toBe(menu)
    expect(document.getElementById(menu.getAttribute('aria-activedescendant')!)?.textContent).toContain('Two')
    await key('Escape')
    expect(document.querySelector('[role="menu"]')).toBeNull()
    expect(document.activeElement).toBe(trigger)
    expect(body.scrollTop).toBe(60)
    await key('Escape')
    expect(document.activeElement).toBe(launch)
    expect(document.body.style.overflow).toBe('hidden')
    await key('Escape')
    expect(document.activeElement).toBe(opener)
    expect(document.body.style.overflow).toBe(initial)
    wrapper.unmount()
    opener.remove()
  })

  it('returns focus to its trigger when Escape dismisses the menu', async () => {
    const wrapper = mount(UiDropdownMenu, {
      attachTo: document.body,
      props: { items: [{ key: 'edit', label: 'Edit' }] },
      slots: {
        trigger: ({ toggle }: { toggle: () => void }) =>
          h('button', { 'data-dropdown-trigger': '', type: 'button', onClick: toggle }, 'Open'),
      },
    })
    const trigger = wrapper.get('[data-dropdown-trigger]')
    ;(trigger.element as HTMLButtonElement).focus()
    await trigger.trigger('click')
    expect(document.activeElement).toBe(wrapper.get('[role="menu"]').element)

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()

    expect(wrapper.find('[role="menu"]').exists()).toBe(false)
    expect(document.activeElement).toBe(trigger.element)
    expect(wrapper.emitted('select')).toBeUndefined()
  })

  it('does not return trigger focus when an outside control dismisses the menu', async () => {
    const wrapper = mount(UiDropdownMenu, {
      attachTo: document.body,
      props: { items: [{ key: 'edit', label: 'Edit' }] },
      slots: {
        trigger: ({ toggle }: { toggle: () => void }) =>
          h('button', { 'data-dropdown-trigger': '', type: 'button', onClick: toggle }, 'Open'),
      },
    })
    await wrapper.get('[data-dropdown-trigger]').trigger('click')
    const outside = document.createElement('button')
    document.body.append(outside)
    outside.focus()
    outside.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    await flushPromises()

    expect(wrapper.find('[role="menu"]').exists()).toBe(false)
    expect(document.activeElement).toBe(outside)
    outside.remove()
  })

  it('renders supported item icons as inline SVGs', async () => {
    const wrapper = mount(UiDropdownMenu, {
      props: {
        items: [{ key: 'edit', label: 'Edit', icon: 'settings' }],
      },
      slots: {
        trigger: ({ toggle }: { toggle: () => void }) =>
          h('button', { 'data-dropdown-trigger': '', type: 'button', onClick: toggle }, 'Open'),
      },
    })

    await wrapper.find('[data-dropdown-trigger]').trigger('click')

    expect(wrapper.find('svg.ui-dropdown__icon').exists()).toBe(true)
  })
})
