import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'

import UiCard from './UiCard.vue'

describe('UiCard', () => {
  it('uses responsive default padding on a flat panel and supports opt-in elevation', () => {
    const wrapper = mount(UiCard, {
      slots: {
        default: 'Body',
      },
    })

    expect(wrapper.classes()).toEqual(expect.arrayContaining(['rounded-lg', 'bg-bg-surface']))
    expect(wrapper.classes()).not.toContain('shadow-xs')
    const floating = mount(UiCard, { props: { elevated: true } })
    expect(floating.classes()).toContain('shadow-xs')
    expect(wrapper.get('.ui-card__body').classes()).toContain('p-[var(--inset)]')
  })

  it('supports comfortable density and explicit no-padding surfaces', () => {
    const comfortable = mount(UiCard, {
      props: {
        density: 'comfortable',
      },
      slots: {
        default: 'Body',
      },
    })
    expect(comfortable.get('.ui-card__body').classes()).toContain('p-5')

    const unpadded = mount(UiCard, {
      props: {
        padded: false,
        elevated: false,
      },
      slots: {
        default: 'Body',
      },
    })
    expect(unpadded.classes()).not.toContain('shadow-xs')
    expect(unpadded.get('.ui-card__body').classes()).not.toContain('p-[var(--inset)]')
    expect(unpadded.get('.ui-card__body').classes()).not.toContain('p-5')
  })
})
