import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { defineComponent, ref } from 'vue'
import type { SchemaSetupAttempt, SchemaSetupWorkflowOut } from '@/api'
import { ProjectSetupOutStatus, SetupAttemptEntry_kind, SetupAttemptRequested_scope, SetupAttemptStatus, SetupManagedExecutionPhase, SetupQuestionAnswer_state, SetupQuestionResponse_channel, SetupWorkOutDelivery_statusAnyOf0 as SetupWorkOutDelivery_status, SetupWorkOutRun_status } from '@/api'
import { ApiError, apiFetch } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import ProjectSetupView from './ProjectSetupView.vue'
import { useProjectSetup } from './useProjectSetup'
import { attemptFixture, setupFixture, setupHosts, updateFixture, workFixture } from './setupFixtures'

vi.mock('@/lib/operations', () => ({ callOperation: vi.fn() }))
vi.mock('@/lib/client', async original => ({ ...await original<object>(), apiFetch: vi.fn() }))
let state = setupFixture()
let wrapper: VueWrapper | undefined
const managed = { settings: { model: 'selected-model' }, slot_reserved: false, cancel_requested: false, callback_started: true, binding_id: 1, admission_id: 'fixture', job_ref: 'fixture', diagnostic: null, resume_thread_id: null, coordinator_thread_id: null, role_check: null, phase: SetupManagedExecutionPhase.preparation, adoption_authorized: false, adopted_delivery_digest: null, verification_request_id: null, preflight_failed: false }
const question = { question_id: 'market', revision: 3, prompt: 'Which market should the project use?', workflow_keys: ['fixture.second'], answer_state: SetupQuestionAnswer_state.pending, response_channel: SetupQuestionResponse_channel.managed_ui }
function asking() { return attemptFixture({ status: SetupAttemptStatus.needs_input, revision: 7, thread_id: 'native-exact', managed, question: { ...question, workflow_keys: [...question.workflow_keys] } }) }
function workflow(key: string, patch: Partial<SchemaSetupWorkflowOut> = {}): SchemaSetupWorkflowOut {
  return { workflow_key: key, status: 'current', requested_scope: 'ready_to_use', activation_status: 'verified', missing_activation_claims: [], receipt_id: 1, revision: 1, successful: { verification: { sources: [{ kind: 'template', version: 'v1' }] } }, latest_result: { changes: ['Compatible local instructions kept.'] }, latest_status: 'success', partial_changes: false, diagnostic: null, attempt_ref: null, result_ref: null, ...patch } as SchemaSetupWorkflowOut
}
beforeEach(() => {
  state = setupFixture({ current_attempt: asking(), work: workFixture({ delivery_status: SetupWorkOutDelivery_status.stopped, busy: false, can_continue: true, can_answer: true }) })
  vi.mocked(apiFetch).mockResolvedValue({ items: [] })
  vi.mocked(callOperation).mockReset()
  vi.mocked(callOperation).mockImplementation(async (name, args) => {
    if (name === 'projectSetup.get') return args.resolve_launch_preferences
      ? { ...state, launch_preferences: { host_key: 'codex', ...state.launch_preferences } } : state
    if (name === 'hostMcp.status') return setupHosts
    if (name === 'projectSetup.start') {
      state = { ...state, current_attempt: attemptFixture(), work: workFixture() }
      return { data: { attempt: state.current_attempt, attached: false, run_plan_id: 42, run_id: 51, task_key: 'workflow-42' }, project_id: 1 }
    }
    if (name === 'projectSetup.answer' || name === 'projectSetup.continue') {
      state = { ...state, current_attempt: attemptFixture({ revision: 8, thread_id: 'native-exact' }), work: workFixture() }
      return { data: { attempt: state.current_attempt, attached: false, run_plan_id: 42, run_id: 51, task_key: 'workflow-42' }, project_id: 1 }
    }
    if (name === 'projectSetup.cancel') {
      state = { ...state, current_attempt: attemptFixture({ managed, status: SetupAttemptStatus.cancelled }) }
      return { data: state.current_attempt, project_id: 1 }
    }
    if (name === 'runPlan.abort') {
      setAbortedProjection(false)
      return stopped
    }
    return {}
  })
})
afterEach(() => { wrapper?.unmount(); wrapper = undefined; document.body.innerHTML = '' })
async function panel() {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/projects/:id/setup', component: ProjectSetupView },
    { path: '/projects/:id', component: { template: '<p>Home</p>' } },
  ] })
  await router.push('/projects/1/setup'); await router.isReady()
  wrapper = mount({ template: '<RouterView />' }, { attachTo: document.body, global: { plugins: [router, createPinia()], stubs: { teleport: true } } })
  await flushPromises()
  return router
}
function button(label: string) { return wrapper!.findAll('button').find(item => item.text() === label)! }
const writes = () => vi.mocked(callOperation).mock.calls.filter(([name]) => ['projectSetup.start', 'projectSetup.answer', 'projectSetup.continue', 'projectSetup.cancel', 'runPlan.abort'].includes(name))

const stopped = { data: { id: 42, project_id: 1, status: 'aborted', cancellation: { status: 'managed_stopped' } } }
const unconfirmed = () => new ApiError('Stop not confirmed', 409, {
  detail: 'Managed process termination could not be confirmed.',
  data: { run_plan_id: 42, status: 'aborted', cancellation: { status: 'stop_unconfirmed' } },
})
function setAbortedProjection(busy: boolean) {
  state = {
    ...state,
    current_attempt: { ...state.current_attempt!, status: SetupAttemptStatus.cancelled, question: null },
    work: workFixture({ run_status: SetupWorkOutRun_status.aborted, delivery_status: SetupWorkOutDelivery_status.stopped,
      busy, can_cancel: false, can_continue: !busy }),
  }
}

describe('setup abort projection', () => {
  const trigger = 'button[aria-label="Run actions for Project setup"]'
  const dialog = () => wrapper!.find('[role="dialog"]')
  async function openAbortConfirmation() {
    await panel()
    await wrapper!.get(trigger).trigger('click')
    await button('Abort run').trigger('click')
    await flushPromises()
    expect(dialog().text()).toContain('Abort run?')
    expect(writes()).toHaveLength(0)
  }
  async function submitAbort() {
    await openAbortConfirmation()
    let finish!: (result: ApiError | typeof stopped) => void
    vi.mocked(callOperation).mockReturnValueOnce(new Promise((resolve, reject) => {
      finish = result => result instanceof ApiError ? reject(result) : resolve(result)
    }))
    const action = button('Abort run')
    action.element.focus()
    await action.trigger('click')
    await flushPromises()
    expect(dialog().text()).toContain('Aborting…')
    expect(writes()).toHaveLength(1)
    return finish
  }

  it.each(['response', 'refresh'])('retains a submitted stop and retries the same run when %s arrives first', async first => {
    const finish = await submitAbort()
    setAbortedProjection(true)
    if (first === 'refresh') {
      await button('Refresh').trigger('click')
      await flushPromises()
      expect.soft(dialog().exists() && dialog().text().includes('Aborting…')).toBe(true)
      expect.soft(dialog().exists() && dialog().element.contains(document.activeElement)).toBe(true)
    }
    finish(unconfirmed())
    await flushPromises()
    expect(wrapper!.find(trigger).exists()).toBe(false)
    expect(button('Resume setup').attributes('disabled')).toBeDefined()
    expect(dialog().text()).toContain('Stop not confirmed')
    expect(dialog().element.contains(document.activeElement)).toBe(true)
    expect(writes()).toHaveLength(1)
    await button('Retry abort').trigger('click')
    await flushPromises()
    const expected = ['runPlan.abort', expect.objectContaining({ project_id: 1, run_plan_id: 42 })]
    expect(writes()).toEqual([expected, expected])
    expect(dialog().text()).toContain('StackOS-owned automated work stopped.')
    expect(dialog().element.contains(document.activeElement)).toBe(true)
    await button('Done').trigger('click')
    await flushPromises()
    expect(dialog().exists()).toBe(false)
    expect(wrapper!.find(trigger).exists()).toBe(false)
    expect(document.activeElement).toBe(wrapper!.get('#setup-state-heading').element)
  })

  it.each(['retry', 'success', 'late conflict'])('retires the %s when the same attempt resumes with its original plan', async phase => {
    const finish = await submitAbort()
    setAbortedProjection(false)
    await button('Refresh').trigger('click')
    await flushPromises()
    if (phase !== 'late conflict') {
      finish(phase === 'retry' ? unconfirmed() : stopped)
      await flushPromises()
    }
    expect(dialog().text()).toContain(phase === 'late conflict' ? 'Aborting…' : phase === 'retry' ? 'Retry abort' : 'automated work stopped')
    state = { ...state, current_attempt: attemptFixture({ revision: 8 }), work: workFixture() }
    await button('Refresh').trigger('click')
    await flushPromises()
    if (phase === 'late conflict') {
      finish(unconfirmed())
      await flushPromises()
    }
    await button('Retry abort')?.trigger('click')
    expect(writes()).toHaveLength(1)
    expect(dialog().exists()).toBe(false)
    expect(wrapper!.text()).toContain('Setup is queued')
    expect(wrapper!.find(trigger).exists()).toBe(true)
  })

  it.each(['retry', 'success'])('supersedes an older visibility poll before showing %s', async phase => {
    const finish = await submitAbort()
    const prior = state
    let release!: () => void
    vi.mocked(callOperation).mockReturnValueOnce(new Promise(resolve => { release = () => resolve(prior) }))
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    const calls = vi.mocked(callOperation).mock.calls.length
    setAbortedProjection(false)
    state.current_attempt = { ...state.current_attempt!, revision: 9 }
    finish(phase === 'retry' ? unconfirmed() : stopped)
    await flushPromises()
    release()
    await flushPromises()
    expect(vi.mocked(callOperation).mock.calls.slice(calls)).toEqual([['projectSetup.get', { project_id: 1 }]])
    expect(wrapper!.text()).toContain('Setup was cancelled')
    expect(wrapper!.find(trigger).exists()).toBe(false)
    expect(dialog().text()).toContain(phase === 'retry' ? 'Retry abort' : 'automated work stopped')
  })

  it.each(['retry', 'success'])('keeps %s pending until the first post-abort read, then discards it for resumed work', async phase => {
    const finish = await submitAbort()
    let release!: () => void
    vi.mocked(callOperation).mockReturnValueOnce(new Promise(resolve => { release = () => resolve(state) }))
    finish(phase === 'retry' ? unconfirmed() : stopped)
    await flushPromises()
    const pending = dialog().text().includes('Aborting…')
    await button('Retry abort')?.trigger('click')
    state = { ...state, current_attempt: attemptFixture({ revision: 8 }), work: workFixture() }
    release()
    await flushPromises()
    expect(writes()).toHaveLength(1)
    expect(pending).toBe(true)
    expect(dialog().exists()).toBe(false)
    expect(wrapper!.find(trigger).exists()).toBe(true)
  })

  it('continues observing resumed setup while an obsolete poll is still outstanding', async () => {
    const finish = await submitAbort()
    const prior = state
    let release!: () => void
    vi.mocked(callOperation).mockReturnValueOnce(new Promise(resolve => { release = () => resolve(prior) }))
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    setAbortedProjection(false)
    finish(unconfirmed())
    await flushPromises()
    expect(dialog().text()).toContain('Retry abort')
    state = { ...state, current_attempt: attemptFixture({ revision: 8 }), work: workFixture() }
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    release()
    await flushPromises()
    expect(dialog().exists()).toBe(false)
    expect(wrapper!.text()).toContain('Setup is queued')
    expect(writes()).toHaveLength(1)
  })

  it.each(['resumed', 'denied', 'same'])('observes a visibility change during the post-abort check (%s)', async phase => {
    const finish = await submitAbort()
    setAbortedProjection(false)
    const captured = state
    let release!: () => void
    vi.mocked(callOperation).mockReturnValueOnce(new Promise(resolve => { release = () => resolve(captured) }))
    finish(unconfirmed())
    await flushPromises()
    expect(dialog().text()).toContain('Aborting…')
    const before = vi.mocked(callOperation).mock.calls.length
    if (phase === 'resumed') state = { ...state, current_attempt: attemptFixture({ revision: 8 }), work: workFixture() }
    if (phase === 'denied') vi.mocked(callOperation).mockRejectedValueOnce(new ApiError('Revoked', 403, null))
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    release()
    await flushPromises()
    expect(vi.mocked(callOperation).mock.calls.slice(before)).toEqual([['projectSetup.get', { project_id: 1 }]])
    expect(dialog().exists()).toBe(phase === 'same')
    if (phase === 'same') expect(button('Retry abort').attributes('disabled')).toBeUndefined()
    expect(writes()).toHaveLength(1)
  })

  it.each(['same', 'resumed', 'other attempt', 'denied', 'failed', 'left page'])('locks retry until a fresh setup check resolves (%s)', async phase => {
    const finish = await submitAbort()
    setAbortedProjection(true)
    finish(unconfirmed())
    await flushPromises()
    const retry = button('Retry abort')
    const before = vi.mocked(callOperation).mock.calls.length
    let release!: () => void
    vi.mocked(callOperation).mockReturnValueOnce(new Promise((resolve, reject) => {
      release = () => phase === 'denied' || phase === 'failed' ? reject(new ApiError('Unavailable', phase === 'denied' ? 403 : 503, null)) : resolve(state)
    }))
    await Promise.all([retry.trigger('click'), retry.trigger('click')])
    await flushPromises()
    const during = vi.mocked(callOperation).mock.calls.slice(before)
    state = { ...state, current_attempt: { ...state.current_attempt!, revision: 8 } }
    if (phase === 'resumed') state = { ...state, current_attempt: attemptFixture({ revision: 8 }), work: workFixture() }
    if (phase === 'other attempt') state.current_attempt = { ...state.current_attempt!, request_id: 11, attempt_ref: 'setup-attempt:1:11' }
    if (phase === 'left page') { wrapper!.unmount(); wrapper = undefined }
    release()
    await flushPromises()
    expect(during).toEqual([['projectSetup.get', { project_id: 1 }]])
    expect(writes()).toHaveLength(phase === 'same' ? 2 : 1)
    if (phase === 'same') expect(dialog().text()).toContain('automated work stopped')
    else if (wrapper) expect(dialog().exists()).toBe(false)
  })

  it('keeps retry disabled while visibility is being checked and rechecks before a later click', async () => {
    const finish = await submitAbort()
    setAbortedProjection(false)
    finish(unconfirmed())
    await flushPromises()
    let release!: () => void
    vi.mocked(callOperation).mockReturnValueOnce(new Promise(resolve => { release = () => resolve(state) }))
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    const disabled = button('Retry abort').attributes('disabled')
    release()
    await flushPromises()
    expect(disabled).toBeDefined()
    expect(button('Retry abort').attributes('disabled')).toBeUndefined()
    const before = vi.mocked(callOperation).mock.calls.length
    await button('Retry abort').trigger('click')
    await flushPromises()
    expect(vi.mocked(callOperation).mock.calls.slice(before).map(([name]) => name)).toEqual(['projectSetup.get', 'runPlan.abort', 'projectSetup.get'])
  })

  it('consumes a newer visibility change before the held retry can write', async () => {
    const finish = await submitAbort()
    setAbortedProjection(false)
    finish(unconfirmed())
    await flushPromises()
    const captured = state
    const before = vi.mocked(callOperation).mock.calls.length
    let release!: () => void
    vi.mocked(callOperation).mockReturnValueOnce(new Promise(resolve => { release = () => resolve(captured) }))
    await button('Retry abort').trigger('click')
    await flushPromises()
    state = { ...state, current_attempt: attemptFixture({ revision: 8 }), work: workFixture() }
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    release()
    await flushPromises()
    expect(vi.mocked(callOperation).mock.calls.slice(before).map(([name]) => name)).toEqual(['projectSetup.get', 'projectSetup.get'])
    expect(writes()).toHaveLength(1)
    expect(dialog().exists()).toBe(false)
    expect(wrapper!.text()).toContain('Setup is queued')
  })

  it('does not retain a retry for an unconfirmed stop in another project', async () => {
    const finish = await submitAbort()
    setAbortedProjection(true)
    finish(new ApiError('Conflict', 409, {
      detail: 'Managed process termination could not be confirmed.',
      data: { project_id: 2, run_plan_id: 42, status: 'aborted', cancellation: { status: 'stop_unconfirmed' } },
    }))
    await flushPromises()
    expect(dialog().exists()).toBe(false)
    expect(wrapper!.find(trigger).exists()).toBe(false)
    expect(writes()).toHaveLength(1)
  })

  it('retires an unsubmitted confirmation on an aborted projection without offering a new one', async () => {
    await openAbortConfirmation()
    setAbortedProjection(false)
    await button('Refresh').trigger('click')
    await flushPromises()
    expect(dialog().exists()).toBe(false)
    expect(wrapper!.find(trigger).exists()).toBe(false)
    expect(writes()).toHaveLength(0)
  })

  it.each(['denied', 'missing work', 'lost capability', 'completed', 'run', 'attempt', 'project', 'task'])(
    'ignores a late success after setup changes (%s)', async change => {
      const finish = await submitAbort()
      state = { ...state }
      if (change === 'denied') vi.mocked(callOperation).mockRejectedValueOnce(new ApiError('Access revoked', 403, null))
      if (change === 'missing work') state.work = null
      if (change === 'lost capability') state.work = workFixture({ can_cancel: false })
      if (change === 'completed') state.work = workFixture({ run_status: SetupWorkOutRun_status.completed, can_cancel: false })
      if (change === 'run') state.work = workFixture({ run_plan_id: 43, task_key: 'workflow-43' })
      if (change === 'attempt') state.current_attempt = attemptFixture({ request_id: 11, attempt_ref: 'setup-attempt:1:11' })
      if (change === 'project') state.current_attempt = attemptFixture({ project_id: 2 })
      if (change === 'task') state.work = workFixture({ task_key: 'workflow-43' })
      await button('Refresh').trigger('click')
      await flushPromises()
      const retired = !dialog().exists()
      const calls = vi.mocked(callOperation).mock.calls.length
      finish(stopped)
      await flushPromises()
      expect(retired).toBe(true)
      expect(dialog().exists()).toBe(false)
      expect(callOperation).toHaveBeenCalledTimes(calls)
      expect(writes()).toHaveLength(1)
    },
  )
})

describe('setup detail questions and recovery', () => {
  it.each(['partial', 'failed', 'interrupted', 'cancelled'] as const)('offers a separate fresh update after a terminal external %s attempt', async status => {
    state = setupFixture({ status: ProjectSetupOutStatus.updates_available, update_count: 1,
      launch_preferences: { host_key: 'codex', model: 'second-model' },
      current_attempt: attemptFixture({ entry_kind: SetupAttemptEntry_kind.existing_agent, status: SetupAttemptStatus[status], question: { ...question, response_channel: SetupQuestionResponse_channel.existing_agent } }),
      workflows: [updateFixture('fixture.first', 'First workflow')],
    })
    const previousAttempt = state.current_attempt
    await panel()
    expect(wrapper!.text()).toContain('Compatible local instructions kept.')
    expect(wrapper!.text()).not.toContain('in the agent session where you started setup.')
    expect(button('Cancel setup')).toBeUndefined()
    await button('Set up again').trigger('click'); await flushPromises()
    expect(wrapper!.find('[role="dialog"]').exists()).toBe(true)
    expect(state.current_attempt).toBe(previousAttempt)
    expect(writes()).toHaveLength(0)
    const launch = wrapper!.get('[role="dialog"]').findAll('button').find(item => item.text() === 'Update all (1)')!
    await Promise.all([launch.trigger('click'), launch.trigger('click')]); await flushPromises()
    expect(writes()).toHaveLength(1)
    expect(callOperation).toHaveBeenCalledWith('projectSetup.start', expect.objectContaining({ mode: 'update', workflow_keys: ['fixture.first'], preferences: expect.objectContaining({ host_key: 'codex', model: 'second-model' }) }))
    expect(wrapper!.text()).toContain('Compatible local instructions kept.')
  })
  it.each(['failed', 'aborted', 'completed'] as const)('allows a fresh setup after quiescent %s tracked work', async runStatus => {
    state.current_attempt = attemptFixture({ status: SetupAttemptStatus.partial })
    state.work = workFixture({ run_status: SetupWorkOutRun_status[runStatus], delivery_status: SetupWorkOutDelivery_status.stopped, busy: false, can_continue: runStatus !== 'completed', can_cancel: false })
    await panel()
    await button('Set up again').trigger('click'); await flushPromises()
    expect(wrapper!.find('[role="dialog"]').exists()).toBe(true)
    expect(writes()).toHaveLength(0)
    await button('Start setup').trigger('click'); await flushPromises()
    expect(callOperation).toHaveBeenCalledWith('projectSetup.start', expect.objectContaining({ mode: 'setup' }))
  })
  it('keeps a fresh launch available after exact-session continuation fails', async () => {
    state.current_attempt = attemptFixture({ status: SetupAttemptStatus.failed })
    state.work = workFixture({ run_status: SetupWorkOutRun_status.failed, delivery_status: SetupWorkOutDelivery_status.stopped, busy: false, can_continue: true, can_cancel: false })
    await panel()
    vi.mocked(callOperation).mockRejectedValueOnce(new ApiError('Exact agent-session recovery is unavailable.', 409, null))
    await button('Continue remaining').trigger('click'); await flushPromises()
    expect(wrapper!.get('[role="alert"]').text()).toContain('Exact agent-session recovery is unavailable.')
    await button('Set up again').trigger('click'); await flushPromises()
    expect(wrapper!.find('[role="dialog"]').exists()).toBe(true)
    expect(writes()).toHaveLength(1)
  })
  it.each([null, SetupAttemptStatus.success])('allows setup directly from detail with attempt %s', async status => {
    state = setupFixture({ current_attempt: status ? attemptFixture({ entry_kind: SetupAttemptEntry_kind.existing_agent, status }) : null })
    await panel()
    await button('Set up project').trigger('click'); await flushPromises()
    expect(wrapper!.find('[role="dialog"]').exists()).toBe(true)
    expect(writes()).toHaveLength(0)
  })
  it.each(['cancelled', 'failed'] as const)('continues the same %s work using backend recovery authority without native-thread inference', async status => {
    state.current_attempt = attemptFixture({ status: SetupAttemptStatus[status], thread_id: null })
    state.work = workFixture({ run_status: status === 'cancelled' ? SetupWorkOutRun_status.aborted : SetupWorkOutRun_status.failed, delivery_status: SetupWorkOutDelivery_status.stopped, busy: false, can_continue: true, can_cancel: false })
    await panel()
    const retry = button(status === 'failed' ? 'Continue remaining' : 'Resume setup')
    expect(retry.attributes('disabled')).toBeUndefined()
    expect(wrapper!.text()).toContain('Continue only remaining work')
    await Promise.all([retry.trigger('click'), retry.trigger('click')]); await flushPromises()
    expect(writes()).toHaveLength(1)
    expect(callOperation).toHaveBeenCalledWith('projectSetup.continue', { project_id: 1, request_id: 10, expected_revision: 1 })
  })
  it('does not enable recovery from historical native fields when the work owner denies it', async () => {
    state.current_attempt = attemptFixture({ status: SetupAttemptStatus.cancelled, thread_id: 'old-session', managed })
    state.work = workFixture({ run_status: SetupWorkOutRun_status.aborted, delivery_status: SetupWorkOutDelivery_status.stopped, can_cancel: false })
    await panel()
    expect(button('Resume setup').attributes('disabled')).toBeDefined()
    expect(button('Set up again')).toBeUndefined()
    expect(writes()).toHaveLength(0)
  })
  it('keeps a terminal legacy managed owner fenced until retirement is explicit', async () => {
    state.work = null
    state.current_attempt = attemptFixture({ status: SetupAttemptStatus.failed, managed: { ...managed, slot_reserved: true } })
    await panel()
    expect(button('Set up again')).toBeUndefined()
    expect(button('Cancel setup')).toBeDefined()
    state = { ...state, current_attempt: { ...state.current_attempt!, managed } }
    await button('Refresh').trigger('click'); await flushPromises()
    expect(button('Set up again')).toBeDefined()
    expect(writes()).toHaveLength(0)
  })
  it('focuses the concrete question and sends the rendered identity once through the typed envelope', async () => {
    state.workflows = [workflow('fixture.first'), workflow('fixture.second')]
    await panel()
    expect(wrapper!.get('form').element.compareDocumentPosition(wrapper!.get('section[aria-label="Workflow setup results"]').element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(document.activeElement?.tagName).toBe('TEXTAREA')
    expect(button('Send answer').attributes('disabled')).toBeDefined()
    await wrapper!.get('textarea').setValue('United Kingdom')
    await Promise.all([wrapper!.get('form').trigger('submit'), wrapper!.get('form').trigger('submit')]); await flushPromises()
    expect(writes()).toHaveLength(1)
    expect(callOperation).toHaveBeenCalledWith('projectSetup.answer', { project_id: 1, request_id: 10, expected_revision: 7, question_id: 'market', question_revision: 3, answer: 'United Kingdom' })
    expect(wrapper!.find('textarea').exists()).toBe(false)
    expect(wrapper!.text()).toContain('Setup is queued')
  })
  it('keeps the draft and readable error after failure and polling, supports keyboard retry', async () => {
    await panel(); await wrapper!.get('textarea').setValue('United Kingdom')
    vi.mocked(callOperation).mockRejectedValueOnce(new ApiError('Previous turn is still retiring. Check again.', 409, null))
    await wrapper!.get('form').trigger('submit'); await flushPromises()
    expect(wrapper!.get('textarea').element.value).toBe('United Kingdom')
    expect(wrapper!.get('[role="alert"]').text()).toContain('Previous turn is still retiring')
    await button('Refresh').trigger('click'); await flushPromises()
    expect(wrapper!.get('[role="alert"]').text()).toContain('Previous turn is still retiring')
    await wrapper!.get('textarea').trigger('keydown', { key: 'Enter', ctrlKey: true }); await flushPromises()
    expect(writes()).toHaveLength(2)
    expect(wrapper!.find('textarea').exists()).toBe(false)
  })
  it('replaces a stale question draft after conflict without replaying it to the new question', async () => {
    await panel(); await wrapper!.get('textarea').setValue('Old answer')
    state = { ...state, current_attempt: asking() }
    state.current_attempt!.question = { ...state.current_attempt!.question!, revision: 4, prompt: 'Which audience needs this?' }
    vi.mocked(callOperation).mockRejectedValueOnce(new ApiError('Question changed. Review the current question.', 409, null))
    await wrapper!.get('form').trigger('submit'); await flushPromises()
    expect(wrapper!.text()).toContain('Which audience needs this?')
    expect(wrapper!.get('textarea').element.value).toBe('')
    expect(writes()).toHaveLength(1)
  })
  it('explains existing-session answers without a form or unsupported host link', async () => {
    state.work = null
    state.current_attempt = { ...asking(), entry_kind: 'existing_agent', managed: null, question: { ...asking().question!, response_channel: 'existing_agent' } } as SchemaSetupAttempt
    await panel()
    expect(wrapper!.text()).toContain('Answer in the agent session where you started setup.')
    expect(wrapper!.find('textarea').exists()).toBe(false)
    expect(wrapper!.find('a[href*="conversation"]').exists()).toBe(false)
    expect(button('Cancel setup')).toBeDefined()
  })
  it('keeps legacy questions readable without offering the removed managed continuation', async () => {
    state.work = null
    await panel()
    expect(wrapper!.text()).toContain(question.prompt)
    expect(wrapper!.text()).toContain('This earlier setup cannot continue here.')
    expect(wrapper!.find('textarea').exists()).toBe(false)
    expect(button('Continue remaining')).toBeUndefined()
    expect(button('Cancel setup')).toBeDefined()
    expect(writes()).toHaveLength(0)
  })
  it('requires a stopped-work acknowledgement for the captured external revision, then offers a separate launch', async () => {
    state.work = null
    state.current_attempt = { ...asking(), entry_kind: 'existing_agent', managed: null, question: null } as SchemaSetupAttempt
    await panel()
    await button('Cancel setup').trigger('click'); await flushPromises()
    expect(button('Stop setup').attributes('disabled')).toBeDefined()
    expect(wrapper!.text()).toContain('Stop the previous setup work in your agent app first.')
    await button('Keep working').trigger('click'); await flushPromises()
    expect(writes()).toHaveLength(0)
    await button('Cancel setup').trigger('click'); await flushPromises()
    expect(wrapper!.get('input[type="checkbox"]').element).toHaveProperty('checked', false)
    await wrapper!.get('input[type="checkbox"]').setValue(true)
    vi.mocked(callOperation).mockImplementationOnce(async (_name, args) => {
      state = { ...state, current_attempt: { ...state.current_attempt!, status: SetupAttemptStatus.cancelled, revision: 8 } }
      expect(args).toEqual({ project_id: 1, request_id: 10, expected_revision: 7, external_work_stopped: true })
      return { data: state.current_attempt }
    })
    await button('Stop setup').trigger('click'); await flushPromises()
    expect(button('Set up again')).toBeDefined()
    expect(wrapper!.find('[role="dialog"]').exists()).toBe(false)
    expect(vi.mocked(callOperation).mock.calls.some(([name]) => name === 'projectSetup.start')).toBe(false)
    await button('Set up again').trigger('click'); await flushPromises()
    expect(wrapper!.find('[role="dialog"]').exists()).toBe(true)
    expect(vi.mocked(callOperation).mock.calls.some(([name]) => name === 'projectSetup.start')).toBe(false)
  })
  it('sends the captured external revision after polling advances, refreshes on 409 and requires a fresh decision', async () => {
    state.work = null
    let controller!: ReturnType<typeof useProjectSetup>
    state.current_attempt = { ...asking(), entry_kind: 'existing_agent', managed: null } as SchemaSetupAttempt
    wrapper = mount(defineComponent({ setup() { controller = useProjectSetup(ref(1)); return () => null } }))
    await flushPromises()
    const snapshot = { ...controller.attempt.value! }
    state = { ...state, current_attempt: { ...snapshot, revision: 8 } }
    await controller.refresh()
    vi.mocked(callOperation).mockRejectedValueOnce(new ApiError('Review the current revision', 409, null))
    expect(await controller.cancel(snapshot, true)).toBe(false)
    expect(callOperation).toHaveBeenCalledWith('projectSetup.cancel', { project_id: 1, request_id: 10, expected_revision: 7, external_work_stopped: true })
    expect(controller.error.value).toBe('Review the current revision')
    expect(controller.attempt.value?.revision).toBe(8)
  })
  it('retains a cancelled external question as history without asking for an answer on its revoked session', async () => {
    state.work = null
    state.current_attempt = { ...asking(), entry_kind: 'existing_agent', status: SetupAttemptStatus.cancelled, managed: null } as SchemaSetupAttempt
    await panel()
    expect(wrapper!.text()).not.toContain('Answer in the agent session where you started setup.')
    expect(wrapper!.find('textarea').exists()).toBe(false)
    expect(button('Set up again')).toBeDefined()
    expect(writes()).toHaveLength(0)
    expect(state.current_attempt?.question?.prompt).toBe(question.prompt)
  })
  it.each(['queued', 'running', 'needs_input', 'success', 'partial', 'failed', 'interrupted', 'cancelled'] as const)('retains one shell and completed results in %s', async status => {
    state.work = null // Historical records remain readable without invented tracker work.
    state.current_attempt = attemptFixture({ status: SetupAttemptStatus[status], thread_id: 'native-exact', managed, ...(status === 'needs_input' ? { question: asking().question } : {}) })
    state.workflows = [workflow('fixture.first')]
    await panel()
    expect(wrapper!.text()).toContain('Compatible local instructions kept.')
    expect(wrapper!.findAll('h1')).toHaveLength(1)
    expect(writes()).toHaveLength(0)
    expect(wrapper!.text().includes('Closing it does not stop setup.')).toBe(['queued', 'running'].includes(status))
    if (['partial', 'failed', 'interrupted', 'cancelled'].includes(status)) {
      expect(button('Continue remaining')).toBeUndefined()
      expect(button('Set up again')).toBeDefined()
      expect(wrapper!.text()).not.toContain('Your project is ready')
    } else if (['queued', 'running', 'needs_input'].includes(status)) {
      expect(button('Set up again')).toBeUndefined()
    }
  })
  it('reports mixed outcomes and old verified versions without global readiness or invented override questions', async () => {
    state.current_attempt = attemptFixture({ status: SetupAttemptStatus.partial, managed: { ...managed, diagnostic: 'Native request invocation cancelled' }, thread_id: 'native-exact', partial_changes_possible: true,
      progress: { message: 'VERIFIED: No local build was attempted.', evidence_ref: 'fixture/no-build-attempt' } })
    state.work = workFixture({ delivery_status: SetupWorkOutDelivery_status.stopped, busy: false, can_continue: true, reason: 'Required verification is incomplete.' })
    state.workflows = [workflow('fixture.first'), workflow('fixture.second', { latest_status: 'failed', status: 'update_available' as SchemaSetupWorkflowOut['status'], partial_changes: true, latest_result: { diagnostics: ['Check conflicting instruction.'], changes: ['Edited local guidance.'] } })]
    await panel()
    expect(wrapper!.text()).toContain('This is a precaution, not confirmation that files changed.')
    expect(wrapper!.get('[role="status"]').text()).toContain('Agent report')
    expect(wrapper!.text()).toContain('Required verification is incomplete.')
    expect(wrapper!.text()).not.toContain('Native request invocation cancelled')
    expect(wrapper!.text()).toContain('Last verified setup: v1')
    expect(wrapper!.text()).toContain('Check conflicting instruction.')
    expect(wrapper!.text()).not.toContain('Your project is ready')
    expect(wrapper!.find('textarea').exists()).toBe(false)
    await button('Continue remaining').trigger('click'); await flushPromises()
    expect(callOperation).toHaveBeenCalledWith('projectSetup.continue', { project_id: 1, request_id: 10, expected_revision: 1 })
    expect(wrapper!.text()).toContain('Compatible local instructions kept.')
  })
  it('dismisses the page without mutation; cancellation is separately confirmed', async () => {
    state.current_attempt = attemptFixture({ managed, status: SetupAttemptStatus.running })
    state.work = workFixture({ delivery_status: SetupWorkOutDelivery_status.running })
    const router = await panel()
    await wrapper!.get('button[aria-label="Run actions for Project setup"]').trigger('click'); await flushPromises()
    await button('Abort run').trigger('click'); await flushPromises()
    expect(writes()).toHaveLength(0)
    expect(wrapper!.get('[role="dialog"]').text()).toContain('Completed work is kept')
    await button('Cancel').trigger('click'); await flushPromises()
    expect(writes()).toHaveLength(0)
    await wrapper!.get('a[href="/projects/1"]').trigger('click'); await flushPromises()
    expect(router.currentRoute.value.path).toBe('/projects/1'); expect(writes()).toHaveLength(0)
    await router.push('/projects/1/setup'); await flushPromises()
    await wrapper!.get('button[aria-label="Run actions for Project setup"]').trigger('click'); await flushPromises()
    await button('Abort run').trigger('click'); await flushPromises()
    await button('Abort run').trigger('click'); await flushPromises()
    expect(writes()).toHaveLength(1)
    expect(callOperation).toHaveBeenCalledWith('runPlan.abort', { project_id: 1, run_plan_id: 42, reason: 'Aborted by operator from the local console.', actor: 'local-console' })
    expect(wrapper!.text()).toContain('Setup was cancelled')
    expect(wrapper!.get('[role="dialog"]').text()).toContain('StackOS-owned automated work stopped.')
    await button('Done').trigger('click')
    expect(wrapper!.find('[role="dialog"]').exists()).toBe(false)
  })
  it('does not claim ready while activation/updates remain or a failed attempt exists', async () => {
    state.work = workFixture({ run_status: SetupWorkOutRun_status.completed, delivery_status: SetupWorkOutDelivery_status.complete, busy: false, can_cancel: false })
    state.current_attempt = attemptFixture({ status: SetupAttemptStatus.success })
    await panel()
    expect(wrapper!.text()).not.toContain('Your project is ready')
    state = setupFixture({ ...state, status: 'current' as typeof state.status, workflows: [workflow('fixture.first')] })
    await button('Refresh').trigger('click'); await flushPromises()
    expect(wrapper!.text()).toContain('Your project is ready')
    expect(wrapper!.text()).toContain("Your agent will use the project's configured workflows automatically.")
  })
  it('requires current readiness proof even when Work is complete, and completed work before readiness', async () => {
    state = setupFixture({ status: 'current' as typeof state.status,
      current_attempt: attemptFixture({ status: SetupAttemptStatus.success }), workflows: [workflow('fixture.first')],
      work: workFixture({ delivery_status: SetupWorkOutDelivery_status.running }),
    })
    await panel()
    expect(wrapper!.text()).toContain('Setup is running')
    expect(wrapper!.text()).not.toContain('Your project is ready')
    state = { ...state,
      work: workFixture({ run_status: SetupWorkOutRun_status.completed, delivery_status: SetupWorkOutDelivery_status.complete, busy: false, can_cancel: false }),
      workflows: [workflow('fixture.first', { activation_status: 'pending' as SchemaSetupWorkflowOut['activation_status'] })],
    }
    await button('Refresh').trigger('click'); await flushPromises()
    expect(wrapper!.text()).not.toContain('Your project is ready')
    expect(wrapper!.text()).toContain('Workflow readiness needs attention')
  })
  it('keeps completed copy concise and retains paths and the agent report in details', async () => {
    state = setupFixture({ status: 'current' as typeof state.status,
      current_attempt: attemptFixture({ status: SetupAttemptStatus.success, partial_changes_possible: true, progress: { message: 'Checked /private/fixture/guide.md; verbose evidence retained.', evidence_ref: 'fixture/checked' } }),
      workflows: [workflow('fixture.first', { latest_result: { changes: ['/private/fixture/guide.md'] } })],
    })
    await panel()
    expect(wrapper!.get('table tbody tr:first-child td:nth-child(2) > p').text()).toBe('Workflow setup and activation are verified.')
    expect(wrapper!.text()).not.toContain('check for partial file changes')
    expect(wrapper!.get('section[aria-labelledby="setup-state-heading"]').find('[role="status"]').exists()).toBe(false)
    expect(wrapper!.findAll('details').some(item => item.text().includes('Agent result') && item.text().includes('/private/fixture/guide.md'))).toBe(true)
  })
  it('does not turn a retained input-needed result into a new unanswered question', async () => {
    state.current_attempt = attemptFixture({ status: SetupAttemptStatus.cancelled, managed, thread_id: 'native-exact', question: null })
    state.work = workFixture({ run_status: SetupWorkOutRun_status.aborted, delivery_status: SetupWorkOutDelivery_status.stopped, busy: false, can_continue: true, can_cancel: false })
    state.workflows = [workflow('fixture.second', { latest_status: 'needs_input', status: 'update_available' as SchemaSetupWorkflowOut['status'] })]
    await panel()
    expect(wrapper!.text()).not.toContain('waiting for your answer')
    expect(wrapper!.find('textarea').exists()).toBe(false)
    expect(button('Resume setup')).toBeDefined()
  })
  it.each(['pending', 'blocked', 'unknown'] as const)('never labels %s activation ready and shows the missing coverage', async activation => {
    state = setupFixture({ status: 'current' as typeof state.status,
      current_attempt: attemptFixture({ status: SetupAttemptStatus.success }),
      workflows: [workflow('fixture.first'), workflow('fixture.second', {
        activation_status: activation as SchemaSetupWorkflowOut['activation_status'],
        missing_activation_claims: ['native_consumption'], diagnostic: 'Agent loading still needs verification.',
      })],
    })
    await panel()
    expect(wrapper!.text()).not.toContain('Your project is ready')
    expect(wrapper!.text()).toContain('1 of 2 workflows ready')
    expect(wrapper!.text()).toContain('Agent loading still needs verification.')
    expect(wrapper!.text()).toContain('Verify that the agent loaded the saved setup.')
    expect(wrapper!.findAll('button').some(item => /activate/i.test(item.text()))).toBe(false)
  })
  it('labels explicit infrastructure-only completion as preparation', async () => {
    state = setupFixture({ status: 'current' as typeof state.status,
      current_attempt: attemptFixture({ status: SetupAttemptStatus.success, requested_scope: SetupAttemptRequested_scope.infrastructure_only }),
      workflows: [workflow('fixture.first', { requested_scope: 'infrastructure_only' as SchemaSetupWorkflowOut['requested_scope'], activation_status: 'unknown' as SchemaSetupWorkflowOut['activation_status'] })],
    })
    await panel()
    expect(wrapper!.text()).toContain('Project preparation is complete')
    expect(wrapper!.text()).toContain('Prepared')
    expect(wrapper!.text()).not.toContain('Your project is ready')
  })
  it('does not infer readiness from legacy receipts or a missing selected workflow', async () => {
    const legacy = workflow('fixture.first')
    // Historical API responses omitted scope and activation fields.
    delete (legacy as Partial<SchemaSetupWorkflowOut>).requested_scope
    delete (legacy as Partial<SchemaSetupWorkflowOut>).activation_status
    state = setupFixture({ status: 'current' as typeof state.status,
      current_attempt: attemptFixture({ status: SetupAttemptStatus.success }), workflows: [legacy],
    })
    await panel()
    expect(wrapper!.text()).not.toContain('Your project is ready')
    expect(wrapper!.text()).toContain('Prepared')
    state = { ...state, workflows: [workflow('fixture.first')],
      current_attempt: attemptFixture({ status: SetupAttemptStatus.success, workflow_keys: ['fixture.first', 'fixture.missing'] }),
    }
    await button('Refresh').trigger('click'); await flushPromises()
    expect(wrapper!.text()).not.toContain('Your project is ready')
    expect(wrapper!.text()).toContain('fixture.missing')
  })
  it('uses work state while preparation is accepted and verification still runs', async () => {
    state.current_attempt = attemptFixture({ status: SetupAttemptStatus.running, managed, requested_scope: SetupAttemptRequested_scope.ready_to_use })
    state.work = workFixture({ delivery_status: SetupWorkOutDelivery_status.running })
    state.workflows = [workflow('fixture.first')]
    await panel()
    expect(wrapper!.text()).toContain('Setup is running')
    let finish!: (value: unknown) => void
    vi.mocked(callOperation).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    await button('Refresh').trigger('click')
    expect(wrapper!.text()).toContain('Compatible local instructions kept.')
    expect(wrapper!.text()).not.toContain('Loading project setup')
    finish({ ...state, current_attempt: { ...state.current_attempt, status: SetupAttemptStatus.partial, revision: 2, managed: null } })
    await flushPromises()
    expect(wrapper!.text()).toContain('Setup is running')
    expect(wrapper!.text()).not.toContain('Setup is partly complete')
    expect(button('Continue remaining')).toBeUndefined()
    expect(wrapper!.find('button[aria-label="Run actions for Project setup"]').exists()).toBe(true)
    expect(writes()).toHaveLength(0)
  })
  it('blocks competing actions and ignores a late continuation after disposal', async () => {
    let controller!: ReturnType<typeof useProjectSetup>
    wrapper = mount(defineComponent({ setup() { controller = useProjectSetup(ref(1)); return () => null } }))
    await flushPromises()
    const snapshot = controller.attempt.value!
    let finish!: (value: unknown) => void
    vi.mocked(callOperation).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const submission = controller.answer(snapshot, 'One answer')
    expect(await controller.cancel(snapshot)).toBe(false)
    wrapper.unmount(); wrapper = undefined
    finish({ data: { attempt: attemptFixture({ request_id: 12 }) } }); await submission
    expect(controller.attempt.value?.request_id).toBe(10)
  })
  it('keeps cancellation bound to the confirmed invocation when progress advances, never its successor', async () => {
    let controller!: ReturnType<typeof useProjectSetup>
    wrapper = mount(defineComponent({ setup() { controller = useProjectSetup(ref(1)); return () => null } }))
    await flushPromises()
    const snapshot = controller.attempt.value!
    expect(await controller.cancel({ ...snapshot, project_id: 2 })).toBe(false)
    expect(writes()).toHaveLength(0)
    state.current_attempt = { ...snapshot, revision: snapshot.revision + 1 }
    await controller.refresh()
    expect(await controller.cancel(snapshot)).toBe(true)
    state.current_attempt = attemptFixture({ request_id: 11, managed })
    await controller.refresh()
    expect(await controller.cancel(snapshot)).toBe(false)
    expect(writes()).toHaveLength(1)
  })
})
