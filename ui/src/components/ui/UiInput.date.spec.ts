import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import UiFormField from './UiFormField.vue'
import UiInput from './UiInput.vue'

enableAutoUnmount(afterEach)
afterEach(() => {
  document.body.innerHTML = ''
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const calendar = () => new DOMWrapper(document.body).get('[role="dialog"][aria-label="Choose a date"]')
const activeDay = () => calendar().get('button[tabindex="0"]')
const key = (key: string) => new DOMWrapper(document.activeElement!).trigger('keydown', { key })
function render(modelValue = '2024-02-28', attrs = {}) {
  return mount(UiInput, {
    attachTo: document.body,
    attrs,
    props: { type: 'date', modelValue, size: 'sm' },
  })
}

describe('UiInput date', () => {
  it('keeps partial and invalid drafts private and commits a real day just once', async () => {
    const field = mount({
      components: { UiFormField, UiInput },
      template: '<UiFormField label="From" help="First day"><UiInput type="date" v-model="value" /></UiFormField>',
      data: () => ({ value: '2023-12-01' }),
    }, { attachTo: document.body })
    const input = field.get('input')
    const control = field.getComponent(UiInput)
    expect(input.attributes('type')).toBe('text')
    expect(field.get('label').attributes('for')).toBe(input.element.id)
    const help = input.attributes('aria-describedby')
    for (const invalid of ['0000-01-01', '10000-01-01', '02/29/1900', '2023-02-29', '2/3', '04/31/2024']) {
      await input.setValue(invalid)
      expect(input.element.value).toBe(invalid)
      expect(input.element.validity.valid).toBe(false)
      expect(input.attributes('aria-invalid')).toBe('true')
      expect(input.attributes('aria-describedby')).not.toContain(help)
      expect(field.text()).not.toContain('First day')
      expect(input.attributes('aria-describedby')).toContain(field.get('[role="alert"]').attributes('id'))
    }
    expect(control.emitted('update:modelValue')).toBeUndefined()
    expect(control.emitted('change')).toBeUndefined()
    expect(field.get('[role="alert"]').text()).toBe('Invalid date.')
    expect(control.find('[role="alert"]').exists()).toBe(false)
    const invalid = new Event('invalid', { cancelable: true })
    input.element.dispatchEvent(invalid)
    expect(invalid.defaultPrevented).toBe(true)
    expect(document.activeElement).toBe(input.element)
    input.element.value = '2/29/2000'
    await input.trigger('input')
    await input.trigger('keydown', { key: 'Enter' })
    await input.trigger('change')
    await input.trigger('blur')
    expect(input.element.value).toBe('02/29/2000')
    expect(input.element.validity.valid).toBe(true)
    expect(input.attributes('aria-describedby')).toBe(help)
    expect(field.find('[role="alert"]').exists()).toBe(false)
    await input.setValue('')
    expect(control.emitted('update:modelValue')).toEqual([['2000-02-29'], ['']])
    expect(control.emitted('change')).toEqual([['2000-02-29'], ['']])
  })

  it('matches typed and picked bounds, clamps navigation and preserves focus on the day', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date(2024, 2, 20))
    const field = render('2024-01-31', { min: '2024-01-30', max: '2024-03-01' })
    const input = field.get('input')
    const trigger = field.get('button[aria-haspopup="dialog"]')
    await input.setValue('2024-01-29')
    expect(field.get('[role="alert"]').text()).toContain('01/30/2024')
    await input.setValue('03/02/2024')
    expect(field.get('[role="alert"]').text()).toContain('03/01/2024')
    await input.trigger('keydown', { key: 'Escape' })
    expect(input.element.value).toBe('01/31/2024')
    await trigger.trigger('click')
    await flushPromises()
    expect(trigger.attributes('aria-controls')).toBe(calendar().attributes('id'))
    expect(document.body.style.overflow).not.toBe('hidden')
    expect(activeDay().attributes('aria-pressed')).toBe('true')
    expect(calendar().get('[aria-label="Monday, January 29, 2024"]').attributes('disabled')).toBeDefined()
    expect(calendar().get('[aria-label="Previous month"]').attributes('disabled')).toBeDefined()
    for (const [action, expected] of [
      ['PageDown', 'February 29'], ['ArrowRight', 'March 1'], ['ArrowDown', 'March 1'],
      ['Home', 'February 25'], ['ArrowUp', 'February 18'], ['End', 'February 24'],
      ['PageUp', 'January 30'], ['ArrowLeft', 'January 30'],
    ]) {
      await key(action)
      await flushPromises()
      expect(document.activeElement).toBe(activeDay().element)
      expect(activeDay().attributes('aria-label')).toContain(expected)
    }
    await key('Tab')
    expect(document.activeElement).toBe(trigger.element)
    expect(trigger.attributes('aria-expanded')).toBe('false')
    expect(field.emitted('change')).toBeUndefined()
  })

  it.each([
    ['0001-01-01', 'ArrowLeft', 'PageUp'],
    ['9999-12-31', 'ArrowRight', 'PageDown'],
  ])('stays in the supported calendar at %s', async (day, arrow, page) => {
    const field = render(day)
    await field.get('button').trigger('click')
    await flushPromises()
    await key(arrow)
    await key(page)
    expect(activeDay().attributes('aria-pressed')).toBe('true')
    expect(calendar().text()).not.toContain('10000')
    await key('Escape')
    expect(field.emitted('change')).toBeUndefined()
  })

  it('retires a stale picker or draft on replacement, disable and readonly', async () => {
    const field = render()
    const trigger = field.get('button')
    const input = field.get('input')
    await input.setValue('not a date')
    await field.setProps({ modelValue: '2024-03-10' })
    expect(input.element.value).toBe('03/10/2024')
    expect(input.element.validity.valid).toBe(true)
    for (const change of [{ modelValue: '2024-04-10' }, { readonly: true }, { disabled: true }]) {
      await trigger.trigger('click')
      const prior = activeDay().element as HTMLButtonElement
      await field.setProps(change)
      prior.click()
      expect(trigger.attributes('aria-expanded')).toBe('false')
      if (!change.modelValue) {
        expect(trigger.attributes('disabled')).toBeDefined()
        await input.trigger('keydown', { key: 'ArrowDown' })
        expect(trigger.attributes('aria-expanded')).toBe('false')
        await field.setProps({ readonly: false, disabled: false })
      }
    }
    expect(field.emitted('change')).toBeUndefined()
  })

  it('opens on the just-entered day and keeps the calendar in the viewport through scrolling', async () => {
    const form = mount({
      components: { UiInput },
      template: '<UiInput v-model="value" type="date" clearable />',
      data: () => ({ value: '2024-01-01' }),
    }, { attachTo: document.body })
    const input = form.get('input')
    const field = form.getComponent(UiInput)
    const anchor = vi.spyOn(field.element, 'getBoundingClientRect')
    anchor.mockReturnValue(new DOMRect(window.innerWidth - 90, window.innerHeight - 40, 80, 36))
    input.element.focus()
    input.element.value = '03/10/2024'
    await input.trigger('input')
    await input.trigger('keydown', { key: 'ArrowDown' })
    await flushPromises()
    expect(activeDay().attributes('aria-label')).toBe('Sunday, March 10, 2024')
    const popup = calendar().element as HTMLElement
    expect(parseFloat(popup.style.left) + parseFloat(popup.style.width)).toBeLessThan(window.innerWidth)
    expect(parseFloat(popup.style.top)).toBeLessThan(window.innerHeight - 40)
    anchor.mockReturnValue(new DOMRect(20, 0, 80, 36))
    document.dispatchEvent(new Event('scroll'))
    expect(popup.style.top).toBe('42px')
    await calendar().get('[aria-label="Next month"]').trigger('click')
    expect(activeDay().attributes('aria-label')).toBe('Wednesday, April 10, 2024')
    await key('Escape')
    expect(document.activeElement).toBe(input.element)
    await form.get('[aria-label="Clear input"]').trigger('click')
    expect(field.emitted('change')).toEqual([['2024-03-10'], ['']])
    expect(field.emitted('update:modelValue')).toEqual([['2024-03-10'], ['']])
    expect(field.emitted('clear')).toHaveLength(1)
    expect(input.element.value).toBe('')
  })

  it('takes Today from local time on every open, and leaves focus outside on pointer dismissal', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date(2024, 0, 31, 23, 55))
    const field = render('')
    const trigger = field.get('button')
    await trigger.trigger('click')
    expect(activeDay().attributes('aria-label')).toBe('Wednesday, January 31, 2024')
    expect(activeDay().attributes('aria-current')).toBe('date')
    const outside = document.body.appendChild(document.createElement('button'))
    outside.focus()
    await new DOMWrapper(outside).trigger('pointerdown')
    expect(document.activeElement).toBe(outside)
    expect(field.emitted('change')).toBeUndefined()
    vi.setSystemTime(new Date(2024, 1, 1, 0, 5))
    await trigger.trigger('click')
    await calendar().findAll('button').find(item => item.text() === 'Today')!.trigger('click')
    expect(field.emitted('change')).toEqual([['2024-02-01']])
    expect(document.activeElement).toBe(trigger.element)
  })

  it('dismisses when the anchor leaves the viewport or its scrolling parent, without refocusing it', async () => {
    let intersect!: (entries: { isIntersecting: boolean }[]) => void
    const disconnect = vi.fn()
    vi.stubGlobal('IntersectionObserver', class {
      constructor(callback: typeof intersect) { intersect = callback }
      observe() {}
      disconnect = disconnect
    })
    const field = render()
    const trigger = field.get('button')
    const anchor = vi.spyOn(field.element, 'getBoundingClientRect')
    anchor.mockReturnValue(new DOMRect(20, 80, 135, 36))
    await field.get('input').setValue('2/3')
    await trigger.trigger('click')
    await flushPromises()
    await calendar().trigger('scroll')
    expect(trigger.attributes('aria-expanded')).toBe('true')
    anchor.mockReturnValue(new DOMRect(20, -241, 135, 36))
    document.dispatchEvent(new Event('scroll'))
    await flushPromises()
    expect(trigger.attributes('aria-expanded')).toBe('false')
    expect(document.activeElement).not.toBe(trigger.element)
    anchor.mockReturnValue(new DOMRect(20, 80, 135, 36))
    await trigger.trigger('click')
    await flushPromises()
    intersect([{ isIntersecting: false }])
    await flushPromises()
    expect(trigger.attributes('aria-expanded')).toBe('false')
    expect(document.activeElement).not.toBe(trigger.element)
    expect(disconnect).toHaveBeenCalledTimes(2)
    expect(field.get('input').element.value).toBe('2/3')
    expect(field.emitted('change')).toBeUndefined()
  })
})
