import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'

import UiFormField from './UiFormField.vue'
import UiInput from './UiInput.vue'
import UiTextarea from './UiTextarea.vue'

afterEach(() => vi.restoreAllMocks())

describe('UiFormField', () => {
  it('reflects only the current description and inherited invalid state on the input', async () => {
    const field = mount({
      components: { UiFormField, UiInput },
      data: () => ({ error: '' }),
      template: '<UiFormField label="Name" help="Choose a name" :error="error" required><UiInput /></UiFormField>',
    })
    const input = field.get('input')
    expect(input.attributes('id')).toBe(field.get('label').attributes('for'))
    expect(input.attributes('aria-describedby')).toBe(field.get('p').attributes('id'))
    expect(input.element.required).toBe(true)
    await field.setData({ error: 'Name is required' })
    expect(input.attributes('aria-invalid')).toBe('true')
    expect(input.attributes('aria-describedby')).toBe(field.get('[role="alert"]').attributes('id'))
    expect(field.get('.ui-input').classes()).toContain('border-danger')
    await field.setData({ error: '' })
    expect(input.attributes('aria-invalid')).toBeUndefined()
    expect(input.attributes('aria-describedby')).toBe(field.get('p').attributes('id'))
  })

  it('fits externally updated multiline drafts in fallback browsers and preserves the parent scroll offset', async () => {
    vi.spyOn(CSS, 'supports').mockReturnValue(false)
    const wrapper = mount(UiTextarea, { props: { modelValue: 'Draft' }, attachTo: document.body })
    const area = wrapper.get('textarea').element
    const parent = area.parentElement!
    parent.className = 'ui-dialog__body'
    parent.scrollTop = 80
    Object.defineProperty(area, 'scrollHeight', { get: () => area.value.length * 10 })
    await wrapper.setProps({ modelValue: 'Draft with a longer description' })
    expect(area.style.height).toBe(`${area.scrollHeight + 2}px`)
    await wrapper.setProps({ modelValue: 'Short again' })
    expect(area.style.height).toBe('112px')
    expect(parent.scrollTop).toBe(80)
    wrapper.unmount()
  })
})
