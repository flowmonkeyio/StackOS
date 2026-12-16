import { describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'

import UiFormField from './UiFormField.vue'
import UiSelect from './UiSelect.vue'
import UiDialog from './UiDialog.vue'

describe('UiSelect', () => {
  it.each([
    { selected: 0, searchable: false, heights: [71.875, 54.375] },
    { selected: 1, searchable: false, heights: [71.875, 54.375] },
    { selected: 1, searchable: true, heights: [71.875, 54.375, 54.375] },
  ])('keeps every fitting row at fractional zoom with option $selected active and search $searchable', async ({ selected, searchable, heights }) => {
    const options = heights.map((_, i) => `Account ${i}`)
    const wrapper = mount(UiSelect, {
      props: { options, modelValue: options[selected], searchable, fitOptions: true },
      attachTo: document.body,
    })
    try {
      vi.stubGlobal('innerHeight', 768)
      const frame = searchable ? 62.8 : 11.8
      const offset = (i: number) => heights.slice(0, i).reduce((sum, h) => sum + h + 2, 0)
      const content = offset(heights.length) - 2
      // At 110% the list and last option report the same edge a few millionths of a pixel apart.
      const menu = () => document.querySelector<HTMLElement>('.ui-select__menu')!
      const available = () => Math.min(content - 0.00002, parseFloat(menu().style.maxHeight) - frame)
      const listTop = () => parseFloat(menu().style.top) + frame - 5.9
      vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
        if (this.matches('button[role="combobox"]')) return new DOMRect(24, 670, 364, 39)
        if (this.matches('.ui-select__menu')) return new DOMRect(24, parseFloat(this.style.top), 364, frame + available())
        if (this.matches('[role="listbox"]')) return new DOMRect(24, listTop(), 364, available())
        if (this.matches('[role="option"]')) {
          const i = Number(this.id.split('-').at(-1))
          return new DOMRect(24, listTop() + offset(i) - this.parentElement!.scrollTop, 364, heights[i])
        }
        return new DOMRect()
      })
      vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(() => Math.round(frame + available()))
      vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockImplementation(() => Math.round(available()))
      vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(Math.round(content))
      await wrapper.get('button').trigger('click')
      await flushPromises()
      const list = menu().querySelector<HTMLElement>('[role="listbox"]')!
      expect(list.clientHeight).toBe(list.scrollHeight)
      expect(list.scrollTop).toBeCloseTo(0)
      expect(menu().getBoundingClientRect().bottom).toBeCloseTo(666)
    } finally {
      wrapper.unmount()
      vi.restoreAllMocks()
      vi.unstubAllGlobals()
    }
  })

  it.each([
    // All rows plus 8px of padding fit. Shrinking the list would add a scrollbar and rewrap a title.
    { available: 268.25, fitted: 321, scroll: 0 },
    // Three rows span 210px but the padded viewport only has 206px for options.
    { available: 214, fitted: 176, scroll: 144.25 },
  ])('reserves both list insets when fitting a $available px viewport', async ({ available, fitted, scroll }) => {
    const style = document.createElement('style')
    style.textContent = '.ui-select__menu [role="listbox"] { padding: 4px 0; }'
    document.head.append(style)
    const wrapper = mount(UiSelect, {
      props: { options: ['First', 'Second', 'Third', 'Last'], modelValue: 'Last', searchable: true, fitOptions: true },
      attachTo: document.body,
    })
    try {
      const heights = [48.25, 92, 66, 48]
      const starts = [4, 54.25, 148.25, 216.25]
      const frame = 52
      const list = () => document.querySelector<HTMLElement>('.ui-select__menu [role="listbox"]')!
      vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
        if (this.matches('button[role="combobox"]')) return new DOMRect(24, 130, 246, 39)
        if (this.matches('.ui-select__menu')) return new DOMRect(24, 173, 246, frame + available)
        if (this.matches('[role="listbox"]')) return new DOMRect(24, 225, 246, available)
        if (this.matches('[role="option"]')) {
          const index = Number(this.id.split('-').at(-1))
          return new DOMRect(24, 225 + starts[index]! - list().scrollTop, 246, heights[index])
        }
        return new DOMRect()
      })
      vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(frame + Math.round(available))
      vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(Math.round(available))
      vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(268)
      await wrapper.get('button').trigger('click')
      await flushPromises()
      const menu = document.querySelector<HTMLElement>('.ui-select__menu')!
      expect(menu.style.maxHeight).toBe(`${fitted}px`)
      expect(list().scrollTop).toBe(scroll)
      expect(document.activeElement).toBe(menu.querySelector('input'))
    } finally {
      wrapper.unmount()
      style.remove()
      vi.restoreAllMocks()
    }
  })

  it('fits complete wrapped options around the selected row once, then keeps the fitted height through search', async () => {
    const wrapper = mount(UiSelect, {
      props: { searchable: true, options: ['First', 'Second', 'Third', 'Last'], modelValue: 'Last', fitOptions: true },
      attachTo: document.body,
    })
    try {
      const heights = [48, 92, 66, 48]
      const top = (index: number) => heights.slice(0, index).reduce((sum, height) => sum + height + 2, 0)
      vi.stubGlobal('innerHeight', 441)
      vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
        if (this.matches('button[role="combobox"]')) return new DOMRect(24, 130, 246, 39)
        if (this.matches('.ui-select__menu')) return new DOMRect(24, 173, 246, 260)
        if (this.matches('[role="listbox"]')) return new DOMRect(24, 225, 246, 208)
        const index = Number(this.id.split('-').at(-1))
        if (this.matches('[role="option"]')) return new DOMRect(24, 225 + top(index), 246, heights[index])
        return new DOMRect()
      })
      vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(260)
      vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(208)
      vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(260)
      await wrapper.get('button').trigger('click')
      await flushPromises()
      const body = new DOMWrapper(document.body)
      const menu = body.get<HTMLElement>('.ui-select__menu').element
      // The final three need 210px, so show the two complete rows (116px) and 52px frame.
      expect(menu.style.maxHeight).toBe('168px')
      await body.get<HTMLInputElement>('input').setValue('First')
      expect(menu.style.maxHeight).toBe('168px')
    } finally {
      wrapper.unmount()
      vi.restoreAllMocks()
      vi.unstubAllGlobals()
    }
  })
  it.each([
    [undefined, 975, '214px', '510px'],
    [754, 975, '754px', '213px'],
    [754, 320, '304px', '8px'],
  ] as const)('clamps optional menu width %s within a %spx viewport', async (menuMinWidth, viewport, width, left) => {
    vi.stubGlobal('innerWidth', viewport)
    const wrapper = mount(UiSelect, { props: { options: ['Alpha'], menuMinWidth } })
    try {
      const trigger = wrapper.get('button')
      vi.spyOn(trigger.element, 'getBoundingClientRect').mockReturnValue(new DOMRect(viewport === 320 ? 40 : 510, 100, 214, 38))
      await trigger.trigger('click')
      await flushPromises()
      const menu = document.querySelector<HTMLElement>('.ui-select__menu')!
      expect(menu.style.width).toBe(width)
      expect(menu.style.left).toBe(left)
    } finally {
      wrapper.unmount()
      vi.unstubAllGlobals()
    }
  })

  it('portals its menu and gives Escape and logical Tab ownership back to its dialog', async () => {
    const wrapper = mount({
      components: { UiDialog, UiSelect },
      data: () => ({ shown: true }),
      template: `<UiDialog v-model="shown" title="Settings"><UiSelect searchable :options="['A', 'B']" /><button id="after-select">After</button></UiDialog>`,
    }, { attachTo: document.body })
    await flushPromises()
    const trigger = document.querySelector<HTMLButtonElement>('.ui-select__button')!
    trigger.focus()
    trigger.click()
    await flushPromises()
    expect(document.querySelector('[role="dialog"]')!.contains(document.querySelector('[role="listbox"]'))).toBe(false)
    expect(document.activeElement?.getAttribute('aria-label')).toBe('Search options')
    document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(document.querySelector('[role="listbox"]')).toBeNull()
    expect(document.querySelector('[role="dialog"]')).not.toBeNull()
    expect(document.activeElement).toBe(trigger)
    for (const shiftKey of [false, true]) {
      trigger.click()
      await flushPromises()
      const event = new KeyboardEvent('keydown', { key: 'Tab', shiftKey, bubbles: true, cancelable: true })
      document.activeElement!.dispatchEvent(event)
      await flushPromises()
      expect(document.querySelector('[role="listbox"]')).toBeNull()
      expect(document.activeElement).toBe(trigger)
      expect(event.defaultPrevented).toBe(false)
    }
    trigger.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    wrapper.unmount()
  })

  it('renders the selected label and emits update/change when an option is selected', async () => {
    const wrapper = mount(UiSelect, {
      props: {
        modelValue: 'plan',
        options: [
          { value: 'plan', label: 'Plan' },
          { value: 'write', label: 'Write' },
        ],
      },
      global: { stubs: { teleport: true } },
      attachTo: document.body,
    })

    expect(wrapper.get('[role="combobox"]').text()).toContain('Plan')

    await wrapper.get('[role="combobox"]').trigger('click')
    await wrapper.findAll('[role="option"]')[1].trigger('click')

    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['write'])
    expect(wrapper.emitted('change')?.[0]).toEqual(['write'])
    wrapper.unmount()
  })

  it('retires an open menu when disabled and preserves the underlying scroll lock', async () => {
    const wrapper = mount({
      components: { UiDialog, UiSelect },
      data: () => ({ pending: false }),
      template: `<UiDialog :model-value="true" title="Pending" no-escape static-backdrop><UiSelect :disabled="pending" :options="['A', 'B']" /></UiDialog>`,
    }, { attachTo: document.body })
    await flushPromises()
    document.querySelector<HTMLButtonElement>('.ui-select__button')!.click()
    await flushPromises()
    await wrapper.setData({ pending: true })
    await flushPromises()
    expect(document.querySelector('[role="listbox"]')).toBeNull()
    expect(document.body.style.overflow).toBe('hidden')
    document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(document.querySelector('[role="dialog"]')).not.toBeNull()
    wrapper.unmount()
    expect(document.body.style.overflow).not.toBe('hidden')
  })

  it('preserves search focus on menu spacing without interrupting editing, clearing or scrolling', async () => {
    const wrapper = mount(UiSelect, { props: { searchable: true, options: ['Alpha', 'Alpine'] }, attachTo: document.body })
    try {
      await wrapper.get('button').trigger('click')
      await flushPromises()
      const menu = new DOMWrapper(document.body).get('.ui-select__menu')
      const input = menu.get<HTMLInputElement>('input')
      const list = menu.get<HTMLElement>('[role="listbox"]').element
      Object.defineProperties(list, { clientWidth: { value: 189 }, offsetWidth: { value: 200 } })
      vi.spyOn(list, 'getBoundingClientRect').mockReturnValue(new DOMRect(40, 90, 200, 160))
      const mouseDown = (target: Element, clientX = 100) => {
        const event = new MouseEvent('mousedown', { bubbles: true, cancelable: true, clientX })
        target.dispatchEvent(event)
        return event
      }
      await input.setValue('Al')
      input.element.setSelectionRange(0, 1)
      // jsdom does not perform the browser's default focus transfer on mousedown.
      for (const target of [menu.element, menu.get('.ui-select__search').element, menu.get('.ui-input').element, list]) {
        expect(mouseDown(target).defaultPrevented).toBe(true)
      }
      expect(mouseDown(input.element).defaultPrevented).toBe(false)
      expect(mouseDown(list, 235).defaultPrevented).toBe(false)
      expect(list.dispatchEvent(new Event('pointerdown', { bubbles: true, cancelable: true }))).toBe(true)
      expect(document.activeElement).toBe(input.element)
      expect([input.element.selectionStart, input.element.selectionEnd]).toEqual([0, 1])
      await input.trigger('keydown', { key: 'ArrowDown' })
      expect(input.attributes('aria-activedescendant')).toContain('option-1')
      await menu.get('[aria-label="Clear input"]').trigger('click')
      expect(input.element.value).toBe('')
      expect(document.activeElement).toBe(input.element)
      expect(wrapper.emitted('change')).toBeUndefined()
    } finally {
      wrapper.unmount()
      vi.restoreAllMocks()
    }
  })

  it('keeps the focused trigger ready for arrow keys across gaps in a plain list', async () => {
    const wrapper = mount(UiSelect, { props: { options: ['A', 'B'] }, attachTo: document.body })
    try {
      const trigger = wrapper.get<HTMLButtonElement>('button')
      trigger.element.focus()
      await trigger.trigger('keydown', { key: 'Enter' })
      await flushPromises()
      const menu = new DOMWrapper(document.body).get('.ui-select__menu')
      for (const target of [menu.element, menu.get('[role="listbox"]').element]) {
        const down = new MouseEvent('mousedown', { bubbles: true, cancelable: true })
        target.dispatchEvent(down)
        expect(down.defaultPrevented).toBe(true)
      }
      expect(document.activeElement).toBe(trigger.element)
      await trigger.trigger('keydown', { key: 'ArrowDown' })
      await trigger.trigger('keydown', { key: 'Enter' })
      expect(wrapper.emitted('change')).toEqual([['B']])
    } finally {
      wrapper.unmount()
    }
  })

  it.each([false, true])('leaves unrelated focus alone when searchable is %s', async searchable => {
    const other = document.createElement('button')
    document.body.append(other)
    const wrapper = mount(UiSelect, { props: { options: ['A', 'B'], searchable }, attachTo: document.body })
    try {
      await wrapper.get('button').trigger('click')
      await flushPromises()
      other.focus()
      const list = document.querySelector('[role="listbox"]')!
      const down = new MouseEvent('mousedown', { bubbles: true, cancelable: true })
      list.dispatchEvent(down)
      expect(down.defaultPrevented).toBe(false)
      expect(document.activeElement).toBe(other)
    } finally {
      wrapper.unmount()
      other.remove()
    }
  })

  it('closes on outside pointer without stealing its destination, and standalone menus do not lock the page', async () => {
    const wrapper = mount(UiSelect, { props: { options: ['A', 'B'] }, attachTo: document.body })
    await wrapper.get('button').trigger('click')
    expect(document.body.style.overflow).not.toBe('hidden')
    const menu = document.querySelector('.ui-select__menu')!
    expect(menu.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }))).toBe(true)
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await flushPromises()
    expect(document.querySelector('[role="listbox"]')).toBeNull()
    wrapper.unmount()
  })

  it('renders right-aligned option metadata in the button and menu', async () => {
    const wrapper = mount(UiSelect, {
      props: {
        modelValue: 'reporting',
        options: [
          {
            value: 'reporting',
            label: 'Reporting module',
            rightLabel: 'complete',
            rightMeta: '2/2 tasks',
            rightTone: 'success',
          },
          {
            value: 'setup',
            label: 'Setup',
            rightLabel: 'not started',
            rightMeta: '0/3 tasks',
            rightTone: 'neutral',
          },
        ],
      },
      global: { stubs: { teleport: true } },
      attachTo: document.body,
    })

    const button = wrapper.get('[role="combobox"]')
    expect(button.text()).toContain('Reporting module')
    expect(button.text()).toContain('complete')
    expect(button.text()).toContain('2/2 tasks')

    await button.trigger('click')
    const option = wrapper.findAll('[role="option"]')[1]
    expect(option.text()).toContain('Setup')
    expect(option.text()).toContain('not started')
    expect(option.text()).toContain('0/3 tasks')
    wrapper.unmount()
  })

  it('supports custom selected-value and option presentation', async () => {
    const wrapper = mount(UiSelect, {
      props: {
        modelValue: 'slack-bot',
        options: [{ value: 'slack-bot', label: 'Slack Bot' }],
      },
      slots: {
        selected: '<template #selected="{ option }"><strong class="selected-custom" :title="option.label">{{ option.label }} selected</strong></template>',
        option: '<template #option="{ option }"><span class="option-custom">Icon · {{ option.label }}</span></template>',
      },
      global: { stubs: { teleport: true } },
      attachTo: document.body,
    })

    expect(wrapper.get('.selected-custom').text()).toBe('Slack Bot selected')
    expect(wrapper.get('.selected-custom').attributes('title')).toBe('Slack Bot')

    await wrapper.get('[role="combobox"]').trigger('click')
    expect(wrapper.get('.option-custom').text()).toBe('Icon · Slack Bot')
    expect(wrapper.get('[role="option"]').attributes('title')).toBeUndefined()
    wrapper.unmount()
  })

  it('keeps grouped multiline options at their content height in a scrolling menu', async () => {
    const wrapper = mount(UiSelect, {
      props: {
        options: Array.from({ length: 72 }, (_, value) => ({
          value, label: `Account ${value}`, group: value < 36 ? 'Personal' : 'Team',
        })),
        modelValue: 10,
        searchable: true,
        fitOptions: true,
      },
      slots: {
        option: `<template #option="{ option, selected }">
          <span class="grid">
            <strong>{{ option.label }}</strong>
            <span>Connected · Last test completed</span>
            <span v-if="selected">Needs attention</span>
          </span>
        </template>`,
      },
      attachTo: document.body,
    })
    try {
      await wrapper.get('button').trigger('click')
      await flushPromises()
      const menu = new DOMWrapper(document.body).get('.ui-select__menu')
      const list = menu.get('[role="listbox"]')
      const search = menu.get<HTMLInputElement>('input')
      expect(list.findAll('[role="option"]')).toHaveLength(72)
      expect(list.get('[aria-selected="true"]').text()).toContain('Needs attention')
      // The grid must scroll at intrinsic row heights, even when the menu's flex column shrinks.
      expect(list.classes()).toEqual(expect.arrayContaining(['auto-rows-max', 'content-start', 'overflow-y-auto']))
      await search.trigger('keydown', { key: 'End' })
      expect(search.attributes('aria-activedescendant')).toBe(list.findAll('[role="option"]').at(-1)!.attributes('id'))
      await search.setValue('Account 71')
      expect(list.findAll('[role="option"]')).toHaveLength(1)
      expect(list.text()).toContain('Team')
      await search.trigger('keydown', { key: 'Enter' })
      expect(wrapper.emitted('change')).toEqual([[71]])
      expect(document.activeElement).toBe(wrapper.get('button').element)
    } finally {
      wrapper.unmount()
    }
  })

  it('wraps long option content instead of allowing horizontal menu overflow', async () => {
    const wrapper = mount(UiSelect, {
      props: {
        modelValue: 'very-long',
        options: [
          {
            value: 'very-long',
            label: 'Very long service label that must remain inside the select dropdown width',
            group: 'Very long group name that must not stretch the dropdown panel',
            rightLabel: 'connected-with-a-very-long-state',
            rightMeta: 'very-long-provider-ref.local.example',
          },
        ],
      },
      global: { stubs: { teleport: true } },
      attachTo: document.body,
    })

    await wrapper.get('[role="combobox"]').trigger('click')

    const listbox = wrapper.get('[role="listbox"]')
    expect(listbox.classes()).toContain('min-w-0')
    expect((listbox.element.parentElement as HTMLElement).className).toContain('overflow-x-hidden')

    const group = wrapper.get('[role="listbox"] > div')
    expect(group.classes()).toContain('truncate')

    const option = wrapper.get('[role="option"]')
    expect(option.classes()).toContain('overflow-hidden')
    expect(option.find('span').classes()).toContain('[overflow-wrap:anywhere]')
    expect(option.get('.ui-select__right-meta').classes()).toContain('ui-select__right-meta')
    wrapper.unmount()
  })

  it('supports keyboard open, movement, selection, and Escape close', async () => {
    const wrapper = mount(UiSelect, {
      props: {
        modelValue: 'a',
        options: [
          { value: 'a', label: 'A' },
          { value: 'b', label: 'B' },
          { value: 'c', label: 'C' },
        ],
      },
      global: { stubs: { teleport: true } },
      attachTo: document.body,
    })
    const button = wrapper.get('[role="combobox"]')

    await button.trigger('keydown', { key: 'ArrowDown' })
    expect(button.attributes('aria-expanded')).toBe('true')
    await button.trigger('keydown', { key: 'ArrowDown' })
    await button.trigger('keydown', { key: 'Enter' })

    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['b'])

    await button.trigger('click')
    expect(button.attributes('aria-expanded')).toBe('true')
    await button.trigger('keydown', { key: 'Escape' })
    expect(button.attributes('aria-expanded')).toBe('false')
    wrapper.unmount()
  })

  it('keeps search outside the scrolling list and moves to enabled boundaries without disturbing typing', async () => {
    const wrapper = mount(UiSelect, {
      props: {
        searchable: true,
        options: [
          { label: 'Unavailable', value: 'none', disabled: true },
          ...Array.from({ length: 20 }, (_, i) => `Choice ${i}`),
        ],
      },
      attachTo: document.body,
    })
    try {
      await wrapper.get('button').trigger('click')
      await flushPromises()
      const menu = new DOMWrapper(document.body).get('.ui-select__menu')
      const list = menu.get<HTMLElement>('[role="listbox"]')
      const input = menu.get<HTMLInputElement>('input')
      expect(menu.classes()).not.toContain('overflow-y-auto')
      expect(list.classes()).toContain('overflow-y-auto')
      expect(list.element.contains(input.element)).toBe(false)
      const active = () => document.getElementById(input.attributes('aria-activedescendant')!)?.textContent
      await input.trigger('keydown', { key: 'End' })
      expect(active()).toBe('Choice 19')
      await list.findAll('[role="option"]')[4].trigger('mouseenter')
      expect(active()).toBe('Choice 19')
      await input.trigger('keydown', { key: 'Home' })
      expect(active()).toBe('Choice 0')
      await input.setValue('Choice')
      await input.trigger('keydown', { key: 'End' })
      expect(active()).toBe('Choice 0')
      expect(document.activeElement).toBe(input.element)
    } finally {
      wrapper.unmount()
    }
  })

  it('includes string and numeric values in searches by default', async () => {
    const wrapper = mount(UiSelect, {
      props: {
        searchable: true,
        options: [{ label: 'First', value: 'key-250' }, { label: 'Second', value: 1250 }],
      },
      attachTo: document.body,
    })
    try {
      await wrapper.get('button').trigger('click')
      const menu = new DOMWrapper(document.body).get('.ui-select__menu')
      await menu.get<HTMLInputElement>('input').setValue('250')
      expect(menu.findAll('[role="option"]').map(row => row.text())).toEqual(['First', 'Second'])
    } finally {
      wrapper.unmount()
    }
  })

  it('can exclude internal values while retaining labels, groups, details and selection identity', async () => {
    const wrapper = mount(UiSelect, {
      props: {
        searchable: true,
        searchValue: false,
        options: [
          { label: 'Studio 1', value: 'key-250' },
          { label: 'Studio 2', value: 1250 },
          { label: 'Studio 250', value: 'key-3', group: 'Team', rightLabel: 'Ready', rightMeta: 'Bot', searchText: 'Shared' },
        ],
      },
      attachTo: document.body,
    })
    try {
      await wrapper.get('button').trigger('click')
      const menu = new DOMWrapper(document.body).get('.ui-select__menu')
      const input = menu.get<HTMLInputElement>('input')
      await input.setValue('key-250')
      expect(menu.findAll('[role="option"]')).toHaveLength(0)
      await input.trigger('keydown', { key: 'Enter' })
      expect(wrapper.emitted('change')).toBeUndefined()
      for (const query of ['team', 'ready', 'bot', 'shared', '250']) {
        await input.setValue(query)
        expect(menu.findAll('[role="option"]').map(row => row.attributes('title'))).toEqual(['Studio 250'])
      }
      await input.trigger('keydown', { key: 'Enter' })
      expect(wrapper.emitted('change')).toEqual([['key-3']])
    } finally {
      wrapper.unmount()
    }
  })

  it('filters searchable option lists by label, value, and group', async () => {
    const wrapper = mount(UiSelect, {
      props: {
        modelValue: 'meta-ads',
        searchable: true,
        searchPlaceholder: 'Search services',
        emptyLabel: 'No services found',
        options: [
          { value: 'meta-ads', label: 'Meta Ads', group: 'Media Buying' },
          { value: 'trackbooth', label: 'Trackbooth', group: 'Affiliation' },
        ],
      },
      attachTo: document.body,
    })
    const menu = new DOMWrapper(document.body)
    const button = wrapper.get('[role="combobox"]')

    await button.trigger('click')
    const searchInput = menu.get<HTMLInputElement>('input[aria-label="Search options"]')
    expect(searchInput.attributes('placeholder')).toBe('Search services')
    expect(searchInput.attributes('role')).toBe('combobox')
    expect(searchInput.attributes('aria-controls')).toBeTruthy()
    expect(searchInput.attributes('aria-activedescendant')).toBeTruthy()
    expect(menu.findAll('[role="option"]').every((option) => option.attributes('tabindex') === '-1')).toBe(true)

    await searchInput.trigger('keydown', { key: 'ArrowDown' })
    expect(searchInput.attributes('aria-activedescendant')).toContain('option-1')

    await searchInput.trigger('keydown', { key: 'Tab' })
    expect(button.attributes('aria-expanded')).toBe('false')

    await button.trigger('click')
    const reopenedSearchInput = menu.get<HTMLInputElement>('input[aria-label="Search options"]')

    await reopenedSearchInput.setValue('affiliation')
    expect(menu.findAll('[role="option"]').map((option) => option.text())).toEqual([
      'Trackbooth',
    ])
    expect(menu.text()).toContain('Affiliation')

    await reopenedSearchInput.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['trackbooth'])

    await button.trigger('click')
    const input = menu.get<HTMLInputElement>('input[aria-label="Search options"]')
    await input.setValue('missing')
    expect(menu.findAll('[role="option"]')).toHaveLength(0)
    expect(menu.get('[role="listbox"]').isVisible()).toBe(false)
    expect(menu.get('[role="status"]').text()).toBe('No services found')
    expect(input.attributes('aria-activedescendant')).toBeUndefined()
    await input.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:modelValue')).toHaveLength(1)
    await input.setValue('Meta')
    expect(menu.get('[role="listbox"]').isVisible()).toBe(true)
    expect(input.attributes('aria-activedescendant')).toBe(menu.get('[role="option"]').attributes('id'))
    await input.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:modelValue')?.[1]).toEqual(['meta-ads'])
    wrapper.unmount()
  })

  it('uses the surrounding UiFormField id for label association', () => {
    const wrapper = mount({
      components: { UiFormField, UiSelect },
      template: `
        <UiFormField label="Stage">
          <UiSelect model-value="plan" :options="[{ value: 'plan', label: 'Plan' }]" />
        </UiFormField>
      `,
    })

    const labelFor = wrapper.get('label').attributes('for')
    expect(labelFor).toBeTruthy()
    expect(wrapper.get('[role="combobox"]').attributes('id')).toBe(labelFor)
  })
})
