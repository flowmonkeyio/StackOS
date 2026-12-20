import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { defineComponent, ref } from 'vue'
import { callOperation } from '@/lib/operations'
import { ApiError, apiFetch } from '@/lib/client'
import { ProjectSetupOutFolder_status, ProjectSetupOutStatus, SetupAttemptEntry_kind, SetupAttemptStatus, SetupQuestionAnswer_state, SetupQuestionResponse_channel, SetupWorkOutDelivery_statusAnyOf0 as Delivery, SetupWorkOutRun_status, SetupWorkflowOutActivation_status, SetupWorkflowOutStatus } from '@/api'
import HomeConsoleView from '../HomeConsoleView.vue'
import { activeTasksFixture } from '../home/activeTaskFixtures'
import { agentStatsFixture } from '../home/agentStatsFixtures'
import ProjectSetupView from './ProjectSetupView.vue'
import ProjectSetupLaunchDialog from './ProjectSetupLaunchDialog.vue'
import { useProjectSetup } from './useProjectSetup'
import { reviewLaunch } from './viewModel'
import { attemptFixture, setupFixture, setupHosts, updateFixture, workFixture } from './setupFixtures'

vi.mock('@/lib/operations', () => ({ callOperation: vi.fn() }))
vi.mock('@/lib/client', async original => ({ ...await original<object>(), apiFetch: vi.fn() }))
let state = setupFixture()
let wrapper: VueWrapper | undefined
beforeEach(() => {
  state = setupFixture()
  vi.mocked(apiFetch).mockResolvedValue({ items: [], accounts: [] })
  vi.mocked(callOperation).mockReset()
  vi.mocked(callOperation).mockImplementation(async (name, args) => {
    if (name === 'projectSetup.get') return args.resolve_launch_preferences
      ? { ...state, launch_preferences: { host_key: 'codex', ...state.launch_preferences } } : state
    if (name === 'hostMcp.status') return setupHosts
    if (name === 'tracker.activeTasks') return activeTasksFixture(Number(args.project_id), [])
    if (name === 'tracker.agentStats') return agentStatsFixture({ project_id: Number(args.project_id), ...args })
    if (name === 'projectSetup.setReminders') {
      state = { ...state, ...(args.dismiss_setup ? { setup_reminder_dismissed_at: '2026-11-12T00:00:00Z' } : {}), ...(args.dismiss_updates ? { update_reminder_dismissed_at: '2026-11-12T00:00:00Z' } : {}) }
      return { project_id: 1, data: state }
    }
    if (name === 'projectSetup.start') {
      state = { ...state, current_attempt: attemptFixture(), work: workFixture() }
      return { project_id: 1, run_id: 51, data: { attempt: state.current_attempt, attached: false, run_plan_id: 42, run_id: 51, task_key: 'workflow-42' } }
    }
    if (name === 'project.portfolio') return { items: [] }
    return {}
  })
})
afterEach(() => { wrapper?.unmount(); wrapper = undefined; document.body.innerHTML = '' })

async function home(path = '/projects/1') {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/projects/:id', component: HomeConsoleView },
    { path: '/projects/:id/setup', component: ProjectSetupView },
    { path: '/projects/:id/agents', component: { template: '<p>Agent setup</p>' } },
  ] })
  await router.push(path); await router.isReady()
  wrapper = mount({ template: '<RouterView :key="$route.path" />' }, {
    attachTo: document.body,
    global: { plugins: [router, createPinia()], stubs: { teleport: true, AgentActivitySection: true, HomeConnectionsSection: true, DeliveryCapacityControl: true } },
  })
  await flushPromises()
  return router
}
function button(label: string) {
  return wrapper!.findAll('button').find(item => item.text() === label)!
}
const writes = () => vi.mocked(callOperation).mock.calls.filter(([name]) => ['projectSetup.start', 'projectSetup.setReminders'].includes(name))

function serveSummary() {
  const operation = vi.mocked(callOperation).getMockImplementation()!
  vi.mocked(callOperation).mockImplementation(async (name, args) => {
    if (name !== 'projectSetup.get' || !args.summary_only) return operation(name, args)
    return { ...state, summary_only: true, workflows: state.workflows!.map(item => ({
      ...item, successful: null, latest_result: null, available_sources: [],
    })) }
  })
}

describe('setup confirmation from Home and project setup', () => {
  it.each([
    [Delivery.pausing, 'Setup is pausing', 'Pausing'],
    [Delivery.paused, 'Setup is paused', 'Paused'],
    [Delivery.manual, 'Setup is under manual control', 'Manual control'],
  ] as const)('directs %s setup to Work without offering a duplicate launch', async (delivery_status, heading, label) => {
    state = setupFixture({ current_attempt: attemptFixture(), work: workFixture({ delivery_status, busy: true }) })
    await home('/projects/1/setup')
    expect(wrapper!.text()).toContain(heading)
    const badge = wrapper!.get(`[data-kind="projectSetup"][data-status="${delivery_status}"]`)
    expect(badge.text()).toBe(label)
    expect(badge.attributes('title')).toBe(label)
    expect(wrapper!.get('a[href="/projects/1/tasks?view=graph&task=workflow-42"]').text()).toContain('View work')
    expect(button('Set up again')).toBeUndefined()
    expect(writes()).toEqual([])
  })

  it.each(['defaults', 'new workflow', 'busy', 'recoverable cancellation', 'attempt revision'])(
    'checks the initial empty Home summary before starting setup after a change to %s', async change => {
      const previous = change === 'attempt revision'
        ? attemptFixture({ entry_kind: SetupAttemptEntry_kind.existing_agent, status: SetupAttemptStatus.success }) : null
      state = setupFixture({ current_attempt: previous, launch_preferences: { host_key: 'codex', model: 'second-model' } })
      serveSummary()
      const router = await home()
      const next = { ...state }
      if (change === 'defaults') {
        next.delivery_defaults_digest = 'b'.repeat(64)
        next.launch_preferences = { host_key: 'codex', model: 'catalog-model' }
      }
      if (change === 'new workflow') next.workflows = [{ ...updateFixture('new', 'New'), status: SetupWorkflowOutStatus.activation_pending }]
      if (change === 'busy') next.work = workFixture()
      if (change === 'recoverable cancellation') {
        next.current_attempt = attemptFixture({ status: SetupAttemptStatus.cancelled, revision: 3 })
        next.work = workFixture({ run_status: SetupWorkOutRun_status.aborted, delivery_status: 'stopped' as NonNullable<typeof state.work>['delivery_status'],
          busy: false, can_continue: true, can_cancel: false })
      }
      if (previous) next.current_attempt = { ...previous, revision: previous.revision + 1, status: SetupAttemptStatus.cancelled }
      state = next
      await button('Set up project').trigger('click'); await flushPromises()
      await button('Start setup').trigger('click'); await flushPromises()
      expect(writes()).toEqual([])
      expect(button('Start setup').attributes('disabled')).toBeDefined()
      expect(wrapper!.get('[role="dialog"] [role="alert"]').text()).toContain('changed')
      // A background read agreeing with the preview cannot restore a superseded choice.
      document.dispatchEvent(new Event('visibilitychange')); await flushPromises()
      expect(button('Start setup').attributes('disabled')).toBeDefined()
      await button('Review results').trigger('click'); await flushPromises()
      expect(router.currentRoute.value.path).toBe('/projects/1/setup')
      if (change === 'recoverable cancellation') expect(button('Resume setup').attributes('disabled')).toBeUndefined()
      expect(writes()).toEqual([])
    })

  it('starts once from matching empty Home and preview workflows with saved choices', async () => {
    state = setupFixture({ launch_preferences: { host_key: 'codex', model: 'second-model' } })
    serveSummary()
    await home()
    const reminder = wrapper!.get('[aria-label="Current work"] [aria-label="Project setup reminder"]')
    expect(reminder.isVisible()).toBe(true)
    expect(reminder.text()).toContain('Set up project')
    await button('Set up project').trigger('click'); await flushPromises()
    const start = button('Start setup')
    await Promise.all([start.trigger('click'), start.trigger('click')]); await flushPromises()
    expect(writes()).toEqual([['projectSetup.start', {
      project_id: 1, entry_kind: 'managed_ui', mode: 'setup', requested_scope: 'ready_to_use',
      preferences: { host_key: 'codex', model: 'second-model', model_reasoning_effort: null, provider: null, profile: null },
    }]])
    expect(wrapper!.text()).toContain('Setup is queued')
  })

  it.each([
    ['Home', 'preview', 'updates'], ['Home', 'confirmation', 'binding'], ['Home', 'confirmation', 'busy'],
    ['Setup', 'preview', 'binding'], ['Setup', 'preview', 'folder'], ['Setup', 'preview', 'updates'],
    ['Setup', 'preview', 'busy'], ['Setup', 'confirmation', 'updates'], ['Setup', 'confirmation', 'binding'],
    ['Setup', 'confirmation', 'receipt'], ['Home', 'confirmation', 'source'],
  ])('blocks a superseded %s launch during %s (%s)', async (source, timing, change) => {
    state = setupFixture({ workflows: [updateFixture('one', 'First')],
      launch_preferences: change === 'receipt' || change === 'source' ? { host_key: 'codex' } : {} })
    serveSummary()
    await home(source === 'Home' ? '/projects/1' : '/projects/1/setup')
    const next = { ...state, workflows: [updateFixture('one', 'First')] }
    if (change === 'binding') next.binding_id = 9
    if (change === 'folder') next.folder_status = ProjectSetupOutFolder_status.unavailable
    if (change === 'updates') next.status = ProjectSetupOutStatus.updates_available
    if (change === 'busy') next.work = workFixture()
    if (change === 'receipt') next.workflows[0]!.revision++
    if (change === 'source') next.workflows[0]!.available_sources![0]!.digest = 'c'.repeat(64)
    if (timing === 'preview') state = next
    await button('Set up project').trigger('click'); await flushPromises()
    if (timing === 'confirmation') {
      expect(button('Start setup').attributes('disabled')).toBeUndefined()
      state = next
    }
    await button('Start setup').trigger('click'); await flushPromises()
    expect(writes()).toEqual([])
    expect(button('Start setup').attributes('disabled')).toBeDefined()
    expect(wrapper!.get('[role="dialog"] [role="alert"]').text()).toMatch(/changed|unavailable/i)
    expect(button('Review results')).toBeDefined()
  })

  it.each(['poll', '409', '409 same revision', 'replacement'])('invalidates reviewed Home update details after a summary change (%s)', async change => {
    state = setupFixture({ status: ProjectSetupOutStatus.updates_available, workflows: [updateFixture('one', 'First')],
      update_count: 1, launch_preferences: { host_key: 'codex' } })
    serveSummary()
    await home()
    await button('Review updates').trigger('click'); await flushPromises()
    expect(button('Update all (1)').attributes('disabled')).toBeUndefined()
    const next = updateFixture(change === 'replacement' ? 'other' : 'one', 'New', '4.0')
    if (change === 'poll' || change === '409') next.revision++
    const conflict = change.startsWith('409')
    if (conflict) {
      const operation = vi.mocked(callOperation).getMockImplementation()!
      vi.mocked(callOperation).mockImplementation(async (name, args) => {
        if (name !== 'projectSetup.start') return operation(name, args)
        state = { ...state, workflows: [next] }
        throw new ApiError('Conflict', 409, null)
      })
      await button('Update all (1)').trigger('click')
    } else {
      state = { ...state, workflows: [next] }
      document.dispatchEvent(new Event('visibilitychange'))
    }
    await flushPromises()
    expect(writes()).toHaveLength(conflict ? 1 : 0)
    expect(wrapper!.get('[role="dialog"]').text()).toContain('2.0')
    expect(button('Update all (1)').attributes('disabled')).toBeDefined()
    expect(button('Review results')).toBeDefined()
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    expect(button('Update all (1)').attributes('disabled')).toBeDefined()
  })

  it('keeps ordinary launch pending through one final read and never sends after leaving', async () => {
    serveSummary()
    const router = await home()
    await button('Set up project').trigger('click'); await flushPromises()
    let finish!: (value: typeof state) => void
    vi.mocked(callOperation).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const start = button('Start setup')
    const reads = () => vi.mocked(callOperation).mock.calls.filter(([name]) => name === 'projectSetup.get')
    const before = reads().length
    await Promise.all([start.trigger('click'), start.trigger('click')])
    expect(reads().slice(before)).toEqual([['projectSetup.get', { project_id: 1 }]])
    expect(writes()).toHaveLength(0)
    await router.push('/projects/2'); await flushPromises()
    finish(state); await flushPromises()
    expect(writes()).toHaveLength(0)
  })

  it('keeps verified workflow evidence without claiming overall readiness on a retained attempt diagnostic', async () => {
    state = setupFixture({ status: ProjectSetupOutStatus.current, attempt_diagnostic: 'Reconcile setup attempts.',
      workflows: [{ ...updateFixture('one', 'First'), status: SetupWorkflowOutStatus.current,
        activation_status: SetupWorkflowOutActivation_status.verified, missing_activation_claims: [] }] })
    serveSummary()
    const router = await home()
    expect(wrapper!.text()).not.toContain('Project setup complete')
    await router.push('/projects/1/setup'); await flushPromises()
    expect(wrapper!.text()).not.toContain('Your project is ready')
    expect(wrapper!.text()).toContain('Reconcile setup attempts.')
    expect(wrapper!.text()).toContain('1 of 1 workflows ready')
    expect(writes()).toEqual([])
  })
})

describe('Home project setup', () => {
  it('opens the cancelled external record even when retained receipts make aggregate setup current', async () => {
    state = setupFixture({ status: ProjectSetupOutStatus.current, configured_count: 1,
      current_attempt: attemptFixture({ entry_kind: SetupAttemptEntry_kind.existing_agent, status: SetupAttemptStatus.cancelled }) })
    const router = await home()
    await button('View setup').trigger('click'); await flushPromises()
    expect(router.currentRoute.value.path).toBe('/projects/1/setup')
    expect(button('Set up again')).toBeDefined()
    expect(wrapper!.find('[role="dialog"]').exists()).toBe(false)
    expect(writes()).toHaveLength(0)
  })
  it.each(['cancelled', 'failed'] as const)('opens canonical %s recovery without a new agent picker', async status => {
    state.current_attempt = attemptFixture({ status: SetupAttemptStatus[status] })
    state.work = workFixture({ run_status: (status === 'cancelled' ? 'aborted' : 'failed') as NonNullable<typeof state.work>['run_status'], delivery_status: 'stopped' as NonNullable<typeof state.work>['delivery_status'], busy: false, can_continue: true, can_cancel: false })
    state.launch_preferences = { host_key: 'codex', model: 'newer-saved-model' }
    const router = await home()
    await button('View setup').trigger('click'); await flushPromises()
    expect(router.currentRoute.value.path).toBe('/projects/1/setup')
    expect(wrapper!.find('[role="dialog"]').exists()).toBe(false)
    expect(button(status === 'failed' ? 'Continue remaining' : 'Resume setup').attributes('disabled')).toBeUndefined()
    expect(writes()).toHaveLength(0)
  })
  it.each(['partial', 'failed', 'interrupted'] as const)('opens external %s history with an explicit fresh-launch action', async status => {
    state = setupFixture({ status: ProjectSetupOutStatus.updates_available, update_count: 1,
      current_attempt: attemptFixture({ entry_kind: SetupAttemptEntry_kind.existing_agent, status: SetupAttemptStatus[status] }) })
    const router = await home()
    await button('View setup · 1').trigger('click'); await flushPromises()
    expect(router.currentRoute.value.path).toBe('/projects/1/setup')
    expect(button('Set up again')).toBeDefined()
    expect(wrapper!.find('[role="dialog"]').exists()).toBe(false)
    expect(writes()).toHaveLength(0)
  })
  it('excludes directoryless projects, including prompts, actions and counts', async () => {
    state = setupFixture({ eligible: false, status: ProjectSetupOutStatus.ineligible, folder_status: ProjectSetupOutFolder_status.directoryless, update_count: 7 })
    await home()
    expect(wrapper!.text()).not.toContain('Set up project')
    expect(wrapper!.find('[aria-label="Project setup reminder"]').exists()).toBe(false)
    expect(wrapper!.find('[aria-label*="workflow updates"]').exists()).toBe(false)
    expect(writes()).toEqual([])
  })

  it('dismisses each reminder permanently through its server owner and retains the quiet action after reload/new versions', async () => {
    const router = await home()
    await button("Don't show again").trigger('click'); await flushPromises()
    expect(callOperation).toHaveBeenCalledWith('projectSetup.setReminders', { project_id: 1, dismiss_setup: true })
    expect(wrapper!.find('[aria-label="Project setup reminder"]').exists()).toBe(false)
    expect(button('Set up project')).toBeDefined()
    state = setupFixture({ ...state, status: ProjectSetupOutStatus.updates_available, update_count: 2 })
    await router.push('/projects/1/setup'); await router.push('/projects/1'); await flushPromises()
    expect(wrapper!.text()).toContain('Workflow updates available')
    await button("Don't show again").trigger('click'); await flushPromises()
    expect(callOperation).toHaveBeenCalledWith('projectSetup.setReminders', { project_id: 1, dismiss_updates: true })
    state = { ...state, update_count: 3 }
    await router.push('/projects/1/setup'); await router.push('/projects/1'); await flushPromises()
    expect(wrapper!.find('[aria-label="Project setup reminder"]').exists()).toBe(false)
    expect(wrapper!.get('[aria-label="3 workflow updates available"]').text()).toContain('3')
    const before = writes().length
    await button('Update workflows · 3').trigger('click'); await flushPromises()
    expect(writes()).toHaveLength(before)
  })

  it('offers detected supported choices and a recommendation, launches once and returns to the retained attempt', async () => {
    serveSummary()
    const router = await home()
    await button('Set up project').trigger('click'); await flushPromises()
    expect(wrapper!.text()).toContain('catalog-model (Recommended)')
    expect(wrapper!.get('[role="dialog"]').text()).not.toContain('Desktop app')
    const start = button('Start setup')
    await Promise.all([start.trigger('click'), start.trigger('click')]); await flushPromises()
    expect(vi.mocked(callOperation).mock.calls.filter(([name]) => name === 'projectSetup.start')).toHaveLength(1)
    expect(callOperation).toHaveBeenCalledWith('projectSetup.start', { project_id: 1, entry_kind: 'managed_ui', mode: 'setup', requested_scope: 'ready_to_use', preferences: { host_key: 'codex', model: 'catalog-model', model_reasoning_effort: null, provider: null, profile: null } })
    expect(router.currentRoute.value.path).toBe('/projects/1/setup')
    expect(wrapper!.text()).toContain('Setup is queued')
    expect(wrapper!.get('a[href="/projects/1/tasks?view=graph&task=workflow-42"]').text()).toContain('View work')
    await router.push('/projects/1'); await flushPromises()
    await button('View setup').trigger('click'); await flushPromises()
    expect(writes()).toHaveLength(1)
  })

  it('reuses saved update choices and known workflows with optional change', async () => {
    state = setupFixture({ status: ProjectSetupOutStatus.updates_available, update_count: 2, launch_preferences: { host_key: 'codex', model: 'second-model' },
      workflows: [updateFixture('one', 'First'), updateFixture('two', 'Second')] })
    await home(); await button('Review updates').trigger('click'); await flushPromises()
    expect(wrapper!.text()).toContain('Codex · Model: second-model · Reasoning: Agent default')
    expect(wrapper!.find('[role="combobox"]').exists()).toBe(false)
    expect(button('Change')).toBeDefined()
    await button('Update all (2)').trigger('click'); await flushPromises()
    expect(callOperation).toHaveBeenCalledWith('projectSetup.start', expect.objectContaining({ mode: 'update', workflow_keys: ['one', 'two'], preferences: expect.objectContaining({ model: 'second-model' }) }))
  })

  it.each([ProjectSetupOutStatus.setup_needed, ProjectSetupOutStatus.updates_available])('opens individual update review from Home without launching setup in %s', async status => {
    state = setupFixture({ status, update_count: 2, launch_preferences: { host_key: 'codex' },
      workflows: [updateFixture('one', 'First'), updateFixture('two', 'Second')] })
    const router = await home()
    const results = wrapper!.get('.home-setup-body a[href="/projects/1/setup"]')
    expect(results.isVisible()).toBe(true)
    expect(results.text()).toContain('Review 2 workflows with updates')
    await results.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/projects/1/setup')
    await wrapper!.get('button[aria-label="Update Second"]').trigger('click')
    await flushPromises()
    expect(wrapper!.get('[role="dialog"]').text()).toContain('Second')
    expect(wrapper!.get('[role="dialog"]').text()).not.toContain('First')
    expect(writes()).toEqual([])
  })

  it('offers a default model and sends an explicit clear for the saved host', async () => {
    state = setupFixture({ launch_preferences: { host_key: 'codex', model: 'second-model', provider: 'saved-provider' } })
    await home(); await button('Set up project').trigger('click'); await flushPromises()
    await button('Change').trigger('click'); await flushPromises()
    const modelSelect = wrapper!.findAllComponents({ name: 'UiSelect' })[1]!
    expect(modelSelect.props('options').some((item: { value: string }) => item.value === '')).toBe(true)
    wrapper!.findAllComponents({ name: 'UiSelect' })[0]!.vm.$emit('update:modelValue', 'codex')
    await flushPromises()
    expect(modelSelect.props('modelValue')).toBe('second-model')
    modelSelect.vm.$emit('update:modelValue', '')
    await flushPromises()
    await button('Start setup').trigger('click'); await flushPromises()
    expect(callOperation).toHaveBeenCalledWith('projectSetup.start', expect.objectContaining({ preferences: expect.objectContaining({ model: null, model_reasoning_effort: null }) }))
  })
  it('uses the ordinary setup action to finish prepared-only receipts without a separate activation control', async () => {
    state = setupFixture({ status: ProjectSetupOutStatus.current,
      current_attempt: attemptFixture({ entry_kind: SetupAttemptEntry_kind.existing_agent, status: SetupAttemptStatus.success, requested_scope: 'infrastructure_only' as NonNullable<typeof state.current_attempt>['requested_scope'] }),
    })
    await home()
    expect(wrapper!.find('[aria-label="Project setup reminder"]').exists()).toBe(true)
    await button('Set up project').trigger('click'); await flushPromises()
    expect(wrapper!.find('[role="dialog"]').exists()).toBe(true)
    expect(wrapper!.text()).toContain('verify they are ready to use')
    await button('Start setup').trigger('click'); await flushPromises()
    expect(callOperation).toHaveBeenCalledWith('projectSetup.start', expect.objectContaining({ requested_scope: 'ready_to_use' }))
    expect(vi.mocked(callOperation).mock.calls.filter(([name]) => name === 'projectSetup.start')).toHaveLength(1)
  })

  it('disables an open launch when its bound folder becomes unavailable', async () => {
    const start = vi.fn()
    wrapper = mount(ProjectSetupLaunchDialog, { props: { state: setupFixture(), pending: false, error: null, start }, global: { stubs: { teleport: true, RouterLink: true } } })
    await flushPromises()
    expect(button('Start setup').attributes('disabled')).toBeUndefined()
    await wrapper.setProps({ state: setupFixture({ folder_status: ProjectSetupOutFolder_status.unavailable }) })
    expect(button('Start setup').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('Restore access')
    expect(start).not.toHaveBeenCalled()
  })

  it('keeps an unavailable saved host and explains the prerequisite without launching', async () => {
    state = setupFixture({ launch_preferences: { host_key: 'missing-host', model: 'saved-model' } })
    await home(); await button('Set up project').trigger('click'); await flushPromises()
    expect(wrapper!.text()).toContain('missing-host · Model: saved-model')
    expect(wrapper!.text()).toContain('selected agent app is unavailable')
    expect(button('Start setup').attributes('disabled')).toBeDefined()
    expect(wrapper!.get('a[href="/projects/1/agents"]').text()).toBe('Open agent setup')
    expect(writes()).toEqual([])
  })

  it('preserves unavailable-folder history and opens repair without a launch dialog', async () => {
    state = setupFixture({ status: ProjectSetupOutStatus.folder_unavailable, folder_status: ProjectSetupOutFolder_status.unavailable, current_attempt: attemptFixture({ status: SetupAttemptStatus.success }) })
    await home()
    expect(wrapper!.text()).toContain('Setup history is retained')
    await button('View setup').trigger('click'); await flushPromises()
    expect(wrapper!.text()).toContain('Project folder unavailable')
    expect(wrapper!.text()).toContain('history and reminder choices are retained')
    expect(wrapper!.find('[role="dialog"]').exists()).toBe(false)
    expect(writes()).toEqual([])
  })

  it('routes question/running states to internal details and surfaces launch errors', async () => {
    const router = await home()
    await button('Set up project').trigger('click'); await flushPromises()
    vi.mocked(callOperation).mockResolvedValueOnce(state)
    vi.mocked(callOperation).mockRejectedValueOnce(new ApiError('Selected model needs authentication', 409, { detail: 'Selected model needs authentication', data: { next_action: 'repair_agent_auth' } }, 'request-fixture'))
    await button('Start setup').trigger('click'); await flushPromises()
    expect(writes()).toHaveLength(1)
    expect(wrapper!.get('[role="dialog"] [role="alert"]').text()).toContain('Selected model needs authentication')
    expect(wrapper!.get('[role="alert"]').text()).not.toContain('repair_agent_auth')
    expect(wrapper!.get('[role="alert"]').text()).not.toContain('request-fixture')
    state = { ...state, work: workFixture({ busy: false, can_answer: true }), current_attempt: attemptFixture({ status: SetupAttemptStatus.needs_input, question: { question_id: 'q1', revision: 1, prompt: 'What do you want to accomplish?', workflow_keys: [], response_channel: SetupQuestionResponse_channel.managed_ui, answer_state: SetupQuestionAnswer_state.pending } }) }
    await router.push('/projects/1/setup'); await router.push('/projects/1'); await flushPromises()
    await button('Answer question').trigger('click'); await flushPromises()
    expect(wrapper!.text()).toContain('What do you want to accomplish?')
    expect(wrapper!.find('a[href*="conversation"]').exists()).toBe(false)
  })

  it('ignores a stale status response after dismissal and after disposal', async () => {
    let finish!: (value: unknown) => void
    let controller!: ReturnType<typeof useProjectSetup>
    wrapper = mount(defineComponent({ setup() { controller = useProjectSetup(ref(1)); return () => null } }))
    await flushPromises()
    vi.mocked(callOperation).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const read = controller.refresh()
    await controller.dismiss('setup')
    finish(setupFixture()); await read
    expect(controller.state.value?.setup_reminder_dismissed_at).toBeTruthy()
    vi.mocked(callOperation).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const lateRead = controller.refresh()
    wrapper.unmount(); wrapper = undefined
    finish(setupFixture({ update_count: 99 })); await lateRead
    expect(controller.state.value?.update_count).toBe(0)
  })

  it.each([
    ['external queued', setupFixture({ current_attempt: attemptFixture({ entry_kind: SetupAttemptEntry_kind.existing_agent, status: SetupAttemptStatus.queued }) })],
    ['external running', setupFixture({ current_attempt: attemptFixture({ entry_kind: SetupAttemptEntry_kind.existing_agent, status: SetupAttemptStatus.running }) })],
    ['external needs input', setupFixture({ current_attempt: attemptFixture({ entry_kind: SetupAttemptEntry_kind.existing_agent, status: SetupAttemptStatus.needs_input }) })],
    ['legacy unknown owner', setupFixture({ current_attempt: attemptFixture({ status: SetupAttemptStatus.failed }) })],
    ['tracked busy terminal', setupFixture({ current_attempt: attemptFixture({ status: SetupAttemptStatus.failed }), work: workFixture({ run_status: SetupWorkOutRun_status.failed, busy: true }) })],
    ['tracked stopped but open', setupFixture({ current_attempt: attemptFixture({ status: SetupAttemptStatus.failed }), work: workFixture({ run_status: SetupWorkOutRun_status.started, busy: false, can_continue: true }) })],
    ['setup diagnostic', setupFixture({ attempt_diagnostic: 'Multiple setup owners require reconciliation.' })],
    ['unavailable folder', setupFixture({ folder_status: ProjectSetupOutFolder_status.unavailable })],
  ] as const)('refuses a fresh start for %s even if a launch dialog was already open', async (_label, blockedState) => {
    let controller!: ReturnType<typeof useProjectSetup>
    wrapper = mount(defineComponent({ setup() { controller = useProjectSetup(ref(1)); return () => null } }))
    await flushPromises()
    expect(controller.canStart.value).toBe(true)
    state = blockedState
    await controller.refresh()
    expect(controller.canStart.value).toBe(false)
    expect(await controller.start({ host_key: 'codex', model: null, model_reasoning_effort: null, provider: null, profile: null }, reviewLaunch(setupFixture(), 'setup'))).toBeNull()
    expect(writes()).toHaveLength(0)
  })

  it.each(['start', 'dismiss'] as const)('does not apply a late %s response or work controls to another project', async action => {
    const projectId = ref(1)
    let controller!: ReturnType<typeof useProjectSetup>
    wrapper = mount(defineComponent({ setup() { controller = useProjectSetup(projectId); return () => null } }))
    await flushPromises()
    let finish!: (value: unknown) => void
    if (action === 'start') vi.mocked(callOperation).mockResolvedValueOnce(state)
    vi.mocked(callOperation).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const pending = action === 'start' ? controller.start({ host_key: 'codex', model: null, model_reasoning_effort: null, provider: null, profile: null }, reviewLaunch(state, 'setup')) : controller.dismiss('setup')
    await flushPromises()
    expect(writes()).toHaveLength(1)
    projectId.value = 2
    expect(controller.state.value).toBeNull()
    state = setupFixture({ project_id: 2 })
    finish(action === 'start'
      ? { data: { attempt: attemptFixture(), run_plan_id: 42, run_id: 51, task_key: 'workflow-42' } }
      : { data: setupFixture({ setup_reminder_dismissed_at: '2026-11-23T00:00:00Z' }) })
    await pending
    await controller.refresh()
    expect(controller.state.value?.project_id).toBe(2)
    expect(controller.state.value?.setup_reminder_dismissed_at).toBeNull()
    expect(controller.workLink.value).toBeNull()
    expect(controller.attempt.value).toBeNull()
  })

  it('hides controls from a held old-project read after the project changes', async () => {
    const projectId = ref(1)
    let controller!: ReturnType<typeof useProjectSetup>
    let finish!: (value: unknown) => void
    vi.mocked(callOperation).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    wrapper = mount(defineComponent({ setup() { controller = useProjectSetup(projectId); return () => null } }))
    projectId.value = 2
    state = setupFixture({ project_id: 2 })
    // The polling owner coalesces overlapping refreshes. Complete the old read
    // before the next refresh; it must not expose the old project's controls.
    finish(setupFixture({ work: workFixture(), current_attempt: attemptFixture() }))
    await flushPromises()
    expect(controller.state.value).toBeNull()
    await controller.refresh()
    expect(controller.state.value?.project_id).toBe(2)
    expect(controller.workLink.value).toBeNull()
  })
})
