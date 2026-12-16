import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { SetupWorkflowOutStatus } from '@/api'
import { ApiError, apiFetch } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import ProjectSetupView from './ProjectSetupView.vue'
import { attemptFixture, setupFixture, setupHosts, updateFixture, workFixture } from './setupFixtures'

vi.mock('@/lib/operations', () => ({ callOperation: vi.fn() }))
vi.mock('@/lib/client', async original => ({ ...await original<object>(), apiFetch: vi.fn() }))

const first = () => updateFixture('example.first', 'First workflow')
const second = () => updateFixture('example.second', 'Second workflow', '3.1')
const pending = () => ({ ...updateFixture('example.pending', 'Check only'), status: SetupWorkflowOutStatus.activation_pending })
const mixed = () => setupFixture({ workflows: [first(), pending(), second()], update_count: 2, launch_preferences: { host_key: 'codex', model: 'second-model' } })
let state = mixed()
let wrapper: VueWrapper
const writes = () => vi.mocked(callOperation).mock.calls.filter(([name]) => name === 'projectSetup.start')
const button = (label: string) => wrapper.findAll('button').find(item => item.text() === label)!
const page = new DOMWrapper(document.body)
const updateSecond = () => wrapper.get('button[aria-label="Update Second workflow"]')
async function open(single = true) {
  await (single ? updateSecond() : button('Update all (2)')).trigger('click')
  await flushPromises()
  return page.get('[role="dialog"]')
}

beforeEach(async () => {
  state = mixed()
  vi.mocked(apiFetch).mockResolvedValue({ items: [] })
  vi.mocked(callOperation).mockReset().mockImplementation(async name => {
    if (name === 'projectSetup.get') return state
    if (name === 'hostMcp.status') return setupHosts
    if (name === 'projectSetup.start') {
      state = { ...state, current_attempt: attemptFixture({ workflow_keys: ['example.first'] }), work: workFixture() }
      return { data: { attempt: state.current_attempt, attached: true } }
    }
    throw new Error('Unexpected operation ' + name)
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/projects/:id/setup', component: ProjectSetupView },
    { path: '/projects/:id/plugins/:pluginSlug/workflows/:templateKey', component: { template: '<p>Workflow</p>' } },
    { path: '/projects/:id', component: { template: '<p>Home</p>' } },
  ] })
  await router.push('/projects/1/setup')
  wrapper = mount({ template: '<RouterView />' }, { attachTo: document.body, global: { plugins: [router, createPinia()] } })
  await flushPromises()
})
afterEach(() => { wrapper.unmount(); document.body.innerHTML = '' })

it.each([true, false])('confirms only the explicit updates on a mixed project (single %s), then shows the attached attempt', async single => {
  expect(wrapper.text()).toContain('Codex')
  expect(wrapper.text()).toContain('2 updates available')
  expect(wrapper.text()).toContain('1 awaiting verification')
  expect(wrapper.findAll('button[aria-label^="Update "]')).toHaveLength(2)
  const dialog = await open(single)
  expect(dialog.text().includes('First workflow')).toBe(!single)
  expect(dialog.text()).toContain('Second workflow')
  expect(dialog.text()).toContain('1.0')
  expect(dialog.text()).toContain('3.1')
  expect(dialog.text()).not.toContain('Check only')
  expect(writes()).toEqual([])
  const confirm = dialog.findAll('button').find(item => item.text() === (single ? 'Update workflow' : 'Update all (2)'))!
  let finish!: (value: typeof state) => void
  vi.mocked(callOperation).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  await Promise.all([confirm.trigger('click'), confirm.trigger('click')])
  expect(writes()).toEqual([])
  expect(callOperation).toHaveBeenLastCalledWith('projectSetup.get', { project_id: 1 })
  finish({ ...state, workflows: [second(), first(), pending()] })
  await flushPromises()
  expect(writes()).toEqual([['projectSetup.start', {
    project_id: 1, entry_kind: 'managed_ui', mode: 'update', requested_scope: 'ready_to_use',
    workflow_keys: single ? ['example.second'] : ['example.first', 'example.second'],
    preferences: { host_key: 'codex', model: 'second-model', model_reasoning_effort: null, profile: null, provider: null },
  }]])
  expect(page.find('[role="dialog"]').exists()).toBe(false)
  expect(wrapper.text()).toContain('Setup is queued')
  expect(wrapper.text()).toContain('Requested scope')
  expect(wrapper.text()).toContain('1 queued')
  expect(wrapper.get('a[href*="task=workflow-42"]').text()).toContain('View work')
})

it('pins the original selection across refresh and prioritizes changed guidance after a failed launch', async () => {
  const dialog = await open()
  const confirm = dialog.findAll('button').find(item => item.text() === 'Update workflow')!
  const read = vi.mocked(callOperation).getMockImplementation()!
  vi.mocked(callOperation).mockImplementation(async (name, args) => {
    if (name !== 'projectSetup.start') return read(name, args)
    state = { ...state, workflows: [first(), pending(), updateFixture('example.second', 'Second workflow', '4.0')] }
    throw new ApiError('Refresh setup and try again.', 409, null)
  })
  await confirm.trigger('click')
  await flushPromises()
  expect(dialog.text()).toContain('3.1')
  expect(dialog.text()).not.toContain('4.0')
  expect(dialog.get('[role="alert"]').text()).toContain('Available updates changed')
  expect(confirm.attributes('disabled')).toBeDefined()
  expect(writes()).toHaveLength(1)
  await dialog.findAll('button').find(item => item.text() === 'Review results')!.trigger('click')
  await flushPromises()
  const next = await open()
  expect(next.text()).toContain('4.0')
  expect(next.find('[role="alert"]').exists()).toBe(false)
})

it('retains changed launch choices and keeps the same dialog through a failed preflight and retry', async () => {
  const dialog = await open()
  const confirm = dialog.findAll('button').find(item => item.text() === 'Update workflow')!
  await dialog.findAll('button').find(item => item.text() === 'Change')!.trigger('click')
  const model = wrapper.findAllComponents({ name: 'UiSelect' })[1]!
  model.vm.$emit('update:modelValue', 'catalog-model')
  await flushPromises()
  vi.mocked(callOperation).mockRejectedValueOnce(new ApiError('Temporary setup outage.', 503, null))
  await confirm.trigger('click')
  await flushPromises()
  expect(writes()).toEqual([])
  expect(dialog.get('[role="alert"]').text()).toContain('Temporary setup outage.')
  expect(page.get('[role="dialog"]').element).toBe(dialog.element)
  await confirm.trigger('click')
  await flushPromises()
  expect(writes()).toHaveLength(1)
  expect(writes()[0]![1]).toMatchObject({ workflow_keys: ['example.second'], preferences: { model: 'catalog-model' } })
})

it('never starts an update after the selected project is left during its final read', async () => {
  const dialog = await open()
  let finish!: (value: typeof state) => void
  vi.mocked(callOperation).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  await dialog.findAll('button').find(item => item.text() === 'Update workflow')!.trigger('click')
  await wrapper.vm.$router.push('/projects/2')
  finish(state)
  await flushPromises()
  expect(writes()).toEqual([])
  expect(page.find('[role="dialog"]').exists()).toBe(false)
})

it.each(['available version', 'same-version change', 'receipt', 'removed', 'no longer eligible', 'new update', 'new binding', 'active attempt'])('refuses changed selection on confirmation (%s)', async change => {
  const dialog = await open(false)
  const changed = second()
  if (change === 'available version') changed.available_sources![0]!.version = '3.2'
  if (change === 'same-version change') changed.available_sources![0]!.digest = 'c'.repeat(64)
  if (change === 'receipt') changed.revision++
  if (change === 'no longer eligible') changed.status = SetupWorkflowOutStatus.current
  state = { ...state, workflows: [first(), pending(), changed] }
  if (change === 'removed') state.workflows!.pop()
  if (change === 'new update') state.workflows!.push(updateFixture('example.extra', 'Extra workflow'))
  if (change === 'new binding') state.binding_id = 9
  if (change === 'active attempt') state = { ...state, current_attempt: attemptFixture(), work: workFixture() }
  const confirm = dialog.findAll('button').find(item => item.text() === 'Update all (2)')!
  expect(confirm.attributes('disabled')).toBeUndefined()
  await confirm.trigger('click')
  await flushPromises()
  expect(writes()).toEqual([])
  expect(callOperation).toHaveBeenLastCalledWith('projectSetup.get', { project_id: 1 })
  expect(page.get('[role="dialog"]').element).toBe(dialog.element)
  expect(dialog.get('[role="alert"]').text()).toMatch(/changed|in progress|running/i)
  expect(confirm.attributes('disabled')).toBeDefined()
})

it('keeps results through a transient error, retries, and retires stale results and the open selection on denial', async () => {
  vi.mocked(callOperation).mockRejectedValueOnce(new ApiError('Refresh failed', 503, null))
  await button('Refresh').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('Refresh failed')
  expect(updateSecond().attributes('disabled')).toBeDefined()
  await button('Check again').trigger('click')
  await flushPromises()
  const dialog = await open()
  vi.mocked(callOperation).mockRejectedValueOnce(new ApiError('No access', 403, null))
  await dialog.findAll('button').find(item => item.text() === 'Update workflow')!.trigger('click')
  await flushPromises()
  expect(wrapper.text()).not.toContain('Second workflow')
  expect(page.find('[role="dialog"]').exists()).toBe(false)
  expect(wrapper.text()).toContain('No access')
  expect(writes()).toEqual([])
})

it('restores expanded evidence and focus on the originating setup entry after workflow inspection', async () => {
  const row = wrapper.get('[data-workflow="example.second"]')
  const link = row.get('a')
  expect(link.attributes('href')).toBe('/projects/1/plugins/example/workflows/example.second')
  row.get('details').element.open = true
  await link.trigger('click')
  await flushPromises()
  const router = wrapper.vm.$router
  expect(router.options.history.state.setupOrigin).toMatchObject({ key: 'example.second', projectId: 1, path: '/projects/1/setup' })
  router.back()
  await flushPromises()
  const restored = wrapper.get('[data-workflow="example.second"]')
  expect(restored.get('details').element.open).toBe(true)
  expect(document.activeElement).toBe(restored.get('a').element)
  expect(writes()).toEqual([])
})
