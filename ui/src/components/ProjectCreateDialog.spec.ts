import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/lib/client'
import { useAuthStore } from '@/stores/auth'
import { useProjectsStore } from '@/stores/projects'
import ProjectCreateDialog from './ProjectCreateDialog.vue'

const callOperation = vi.hoisted(() => vi.fn())
vi.mock('@/lib/operations', () => ({ callOperation }))

afterEach(() => {
  callOperation.mockReset()
  document.body.innerHTML = ''
  vi.restoreAllMocks()
})

describe('ProjectCreateDialog', () => {
  it('auto-derives editable slug, preserves stable submit label while loading, and creates server project', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore(pinia)
    auth.mode = 'server'
    auth.state = { kind: 'ready' }
    const projects = useProjectsStore(pinia)

    let resolveCreate!: (value: unknown) => void
    callOperation.mockImplementationOnce(
      () => new Promise((done) => { resolveCreate = done }),
    )

    const wrapper = mount(ProjectCreateDialog, {
      attachTo: document.body,
      global: { plugins: [pinia] },
    })
    await flushPromises()

    const nameInput = document.querySelector<HTMLInputElement>('#create-project-name')!
    const slugInput = document.querySelector<HTMLInputElement>('#create-project-slug')!
    const domainInput = document.querySelector<HTMLInputElement>('#create-project-domain')!
    const localeInput = document.querySelector<HTMLInputElement>('#create-project-locale')!
    const submitBtn = () =>
      Array.from(document.querySelectorAll<HTMLButtonElement>('button')).find(
        (b) => b.type === 'submit',
      )!

    expect(localeInput.value).toBe('en-US')
    nameInput.value = 'Acme Marketing!'
    nameInput.dispatchEvent(new Event('input'))
    await flushPromises()
    expect(slugInput.value).toBe('acme-marketing')

    // Manual slug edit stops auto-derivation on later name edits.
    slugInput.value = 'acme-hq'
    slugInput.dispatchEvent(new Event('input'))
    nameInput.value = 'Acme Global'
    nameInput.dispatchEvent(new Event('input'))
    await flushPromises()
    expect(slugInput.value).toBe('acme-hq')

    domainInput.value = 'acme.example'
    domainInput.dispatchEvent(new Event('input'))
    await flushPromises()

    expect(submitBtn().textContent?.trim()).toBe('Create project')
    document.querySelector<HTMLFormElement>('#create-project-form')!.dispatchEvent(
      new Event('submit', { cancelable: true }),
    )
    await flushPromises()

    // Button accessible label remains stable while loading (pattern:5).
    expect(submitBtn().textContent?.trim()).toBe('Create project')
    expect(submitBtn().getAttribute('aria-busy')).toBe('true')
    expect(callOperation).toHaveBeenCalledWith('project.create', {
      name: 'Acme Global',
      slug: 'acme-hq',
      domain: 'acme.example',
      locale: 'en-US',
    })

    const created = {
      id: 42,
      slug: 'acme-hq',
      name: 'Acme Global',
      order_index: 1,
      domain: 'acme.example',
      niche: null,
      locale: 'en-US',
      is_active: true,
      schedule_json: null,
      created_at: '2026-12-01T00:00:00Z',
      updated_at: '2026-12-01T00:00:00Z',
    }
    resolveCreate({ data: created, project_id: 42, run_id: null })
    await flushPromises()

    expect(projects.items.map((item) => item.id)).toEqual([42])
    expect(wrapper.emitted('created')?.[0]).toEqual([created])
    expect(wrapper.emitted('close')).toHaveLength(1)
    wrapper.unmount()
  })

  it('surfaces server conflict errors without closing the dialog', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore(pinia)
    auth.mode = 'server'
    auth.state = { kind: 'ready' }

    callOperation.mockRejectedValueOnce(new ApiError('project slug already exists', 409, null))

    const wrapper = mount(ProjectCreateDialog, {
      attachTo: document.body,
      global: { plugins: [pinia] },
    })
    await flushPromises()

    const nameInput = document.querySelector<HTMLInputElement>('#create-project-name')!
    const domainInput = document.querySelector<HTMLInputElement>('#create-project-domain')!
    nameInput.value = 'Acme'
    nameInput.dispatchEvent(new Event('input'))
    domainInput.value = 'acme.example'
    domainInput.dispatchEvent(new Event('input'))
    await flushPromises()

    document.querySelector<HTMLFormElement>('#create-project-form')!.dispatchEvent(
      new Event('submit', { cancelable: true }),
    )
    await flushPromises()

    expect(document.body.textContent).toContain('project slug already exists')
    expect(wrapper.emitted('close')).toBeUndefined()
    wrapper.unmount()
  })
})
