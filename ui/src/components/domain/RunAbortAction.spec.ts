import { afterEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { defineComponent, ref } from 'vue'
import RunAbortAction from './RunAbortAction.vue'
import RunAbortDialog from './RunAbortDialog.vue'
import { taskRunAbortTarget, useRunAbort, type RunAbortTarget } from '@/composables/useRunAbort'
import type { TrackerTask } from '@/lib/task-tracker/types'
import { ApiError } from '@/lib/client'
import type { UiDropdownMenuProps } from '@/components/ui/UiDropdownMenu.vue'

const call = vi.hoisted(() => vi.fn())
vi.mock('@/lib/operations', () => ({ callOperation: call }))
const target: RunAbortTarget = { projectId: 7, runPlanId: 123, title: 'A very long selected workflow title', status: 'in-progress', automated: false }
const popup = () => new DOMWrapper(document.body)
let dispose = () => {}
afterEach(() => { dispose(); useRunAbort().close(); document.body.innerHTML = ''; call.mockReset() })

async function render(automated = false, placement?: UiDropdownMenuProps['placement'], keyboard = false, refreshAfterAbort?: () => Promise<boolean>) {
  const selected = ref<RunAbortTarget | null>({ ...target, automated })
  const refresh = vi.fn(() => { if (selected.value) selected.value.status = 'aborted' })
  const wrapper = mount(defineComponent({
    components: { RunAbortAction, RunAbortDialog },
    setup: () => ({ selected, refresh, placement, refreshAfterAbort }),
    template: '<RunAbortAction :target="selected" :placement="placement" :refresh-after-abort="refreshAfterAbort" @refresh="refresh" /><RunAbortDialog />',
  }), { attachTo: document.body })
  dispose = () => wrapper.unmount()
  await wrapper.get('button[aria-label^="Run actions"]').trigger('click')
  if (keyboard) await wrapper.get('[role="menu"]').trigger('keydown', { key: 'Enter' })
  else await wrapper.get('[role="menuitem"]').trigger('click')
  return { wrapper, selected, refresh }
}

function confirm() { return popup().findAll('button').find(button => button.text() === 'Abort run')! }

describe('shared Abort run action', () => {
  it.each([null, { ...target, runPlanId: 456 }, { ...target, projectId: 8 }, { ...target, status: 'completed' }])(
    'retires an open prompt when its owning action changes to %j', async replacement => {
      const { selected } = await render()
      selected.value = replacement
      await flushPromises()
      expect(popup().find('[role="dialog"]').exists()).toBe(false)
      expect(useRunAbort().selected.value).toBeNull()
      await useRunAbort().abort()
      expect(call).not.toHaveBeenCalled()
    },
  )

  it('ignores a late submission failure after the selected run disappears', async () => {
    let reject!: (error: Error) => void
    call.mockReturnValueOnce(new Promise((_, fail) => { reject = fail }))
    const { selected, refresh } = await render()
    await confirm().trigger('click')
    selected.value = null
    await flushPromises()
    const retired = !popup().find('[role="dialog"]').exists()
    reject(new Error('Late failure'))
    await flushPromises()
    expect(retired).toBe(true)
    expect(useRunAbort().open.value).toBe(false)
    expect(useRunAbort().error.value).toBeNull()
    expect(refresh).not.toHaveBeenCalled()
  })

  it('retires a pending prompt on unmount without publishing its late success', async () => {
    let finish!: (reply: unknown) => void
    call.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    const { wrapper, refresh } = await render()
    await confirm().trigger('click')
    wrapper.unmount()
    dispose = () => {}
    finish({ data: { cancellation: { status: 'state_only' } } })
    await flushPromises()
    expect(useRunAbort().open.value).toBe(false)
    expect(useRunAbort().selected.value).toBeNull()
    expect(useRunAbort().outcome.value).toBeNull()
    expect(refresh).not.toHaveBeenCalled()
  })

  it.each([undefined, 'top-end'] as const)('retains the canonical confirmation and keyboard selection for placement %s', async (placement) => {
    const { wrapper } = await render(false, placement, true)
    expect(wrapper.getComponent(RunAbortAction).props('placement')).toBe(placement ?? 'bottom-end')
    expect(popup().get('[role="dialog"]').text()).toContain('Abort run?')
    expect(useRunAbort().selected.value).toMatchObject(target)
    await popup().get('[role="dialog"]').trigger('keydown', { key: 'Escape' })
    expect(useRunAbort().open.value).toBe(false)
    expect(call).not.toHaveBeenCalled()
  })

  it.each([true, false])('names the selected run, prevents repeat/close while pending and retains the truthful result after refresh (automated=%s)', async (automated) => {
    let resolve!: (value: unknown) => void
    call.mockImplementation(() => new Promise(done => { resolve = done }))
    const { wrapper, refresh } = await render(automated)
    await flushPromises()
    expect(popup().text()).toContain(target.title)
    expect(popup().text()).toContain(automated ? 'Stops only StackOS-owned automated invocations' : 'Changes run status only')
    expect(popup().text()).toContain('Future schedules stay enabled')
    const action = confirm()
    const actionButton = action.element as HTMLButtonElement
    actionButton.focus()
    await action.trigger('click')
    await flushPromises()
    expect(popup().text()).toContain('Aborting…')
    const frame = popup().get('[role="dialog"]').element
    expect(frame.contains(document.activeElement)).toBe(true)
    expect(document.activeElement?.matches(':disabled')).toBe(false)
    for (const shiftKey of [false, true]) {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', shiftKey, bubbles: true, cancelable: true }))
      expect(frame.contains(document.activeElement)).toBe(true)
    }
    expect(wrapper.get('button[aria-label^="Run actions"]').attributes('disabled')).toBeDefined()
    await popup().get('[role="dialog"]').trigger('keydown', { key: 'Escape' })
    expect(popup().find('[role="dialog"]').exists()).toBe(true)
    await useRunAbort().abort()
    expect(call).toHaveBeenCalledTimes(1)
    expect(call).toHaveBeenCalledWith('runPlan.abort', expect.objectContaining({ project_id: 7, run_plan_id: 123 }))
    resolve({ data: { cancellation: { status: automated ? 'managed_stopped' : 'state_only' } } })
    await flushPromises()
    expect(refresh).toHaveBeenCalledTimes(1)
    expect(wrapper.find('button[aria-label^="Run actions"]').exists()).toBe(false)
    expect(popup().text()).toContain(automated ? 'automated work stopped' : 'No managed invocation was stopped')
  })

  it.each([true, false])('requires an accepted row refresh before retry, even after an earlier abort event (accepted=%s)', async accepted => {
    let release!: (accepted: boolean) => void
    const read = vi.fn(() => new Promise<boolean>(resolve => { release = resolve }))
    const { selected, refresh } = await render(true, undefined, false, read)
    call.mockRejectedValueOnce(new ApiError('Conflict', 409, {
      detail: 'Stop not confirmed',
      data: { run_plan_id: 123, status: 'aborted', cancellation: { status: 'stop_unconfirmed' } },
    }))
    await confirm().trigger('click')
    selected.value!.status = 'aborted'
    await flushPromises()
    expect(read).toHaveBeenCalledTimes(1)
    expect(refresh).not.toHaveBeenCalled()
    expect(popup().text()).toContain('Aborting…')
    await useRunAbort().abort()
    expect(call).toHaveBeenCalledTimes(1)
    release(accepted)
    await flushPromises()
    expect(useRunAbort().open.value).toBe(accepted)
    expect(popup().text().includes('Retry abort')).toBe(accepted)
    if (accepted) {
      // A stale DOM click must still check the current row before Vue updates.
      selected.value!.status = 'in-progress'
      await useRunAbort().abort()
      expect(useRunAbort().open.value).toBe(false)
      expect(call).toHaveBeenCalledTimes(1)
    }
  })

  it('discards an accepted stop when the row refresh rejects', async () => {
    const read = vi.fn().mockRejectedValueOnce(new ApiError('Revoked', 403, null))
    const { refresh } = await render(true, undefined, false, read)
    call.mockResolvedValueOnce({ data: { id: 123, project_id: 7, status: 'aborted', cancellation: { status: 'managed_stopped' } } })
    await confirm().trigger('click')
    await flushPromises()
    expect(useRunAbort().open.value).toBe(false)
    expect(useRunAbort().outcome.value).toBeNull()
    expect(read).toHaveBeenCalledTimes(1)
    expect(refresh).not.toHaveBeenCalled()
    expect(call).toHaveBeenCalledTimes(1)
  })

  it('keeps an ordinary failed abort retryable only while a fresh read still shows live work', async () => {
    const read = vi.fn().mockResolvedValueOnce(true).mockResolvedValueOnce(true).mockResolvedValueOnce(false)
    const { refresh } = await render(true, undefined, false, read)
    call.mockRejectedValue(new ApiError('Service unavailable', 503, { detail: 'Service unavailable' }))
    await confirm().trigger('click')
    await flushPromises()
    expect(popup().text()).toContain('Service unavailable')
    await popup().findAll('button').find(button => button.text() === 'Retry abort')!.trigger('click')
    await flushPromises()
    expect(useRunAbort().open.value).toBe(false)
    expect(call).toHaveBeenCalledTimes(2)
    expect(read).toHaveBeenCalledTimes(3)
    expect(refresh).not.toHaveBeenCalled()
  })

  it.each(['rejected', 'changed', 'same'])('checks a held row before retrying an ordinary error (%s)', async phase => {
    let release!: (ok: boolean) => void
    const read = vi.fn().mockResolvedValueOnce(true).mockReturnValueOnce(new Promise<boolean>(resolve => { release = resolve })).mockResolvedValueOnce(true)
    const { selected, refresh } = await render(true, undefined, false, read)
    call.mockRejectedValue(new ApiError('Failed', 503, null))
    await confirm().trigger('click')
    await flushPromises()
    const retry = popup().findAll('button').find(button => button.text() === 'Retry abort')!
    await retry.trigger('click')
    await flushPromises()
    const beforeRead = call.mock.calls.length
    if (phase === 'changed') selected.value!.status = 'queued'
    release(phase !== 'rejected')
    await flushPromises()
    expect(beforeRead).toBe(1)
    expect(call).toHaveBeenCalledTimes(phase === 'same' ? 2 : 1)
    expect(useRunAbort().open.value).toBe(phase === 'same')
    expect(refresh).not.toHaveBeenCalled()
  })

  it('shows unconfirmed-stop errors after the canonical abort and can retry the same identity', async () => {
    call.mockRejectedValueOnce(new ApiError('unconfirmed', 409, {
      detail: 'Run aborted; managed stop could not be confirmed.',
      data: { run_plan_id: 123, status: 'aborted', cancellation: { status: 'stop_unconfirmed' } },
    }))
      .mockResolvedValueOnce({ data: { cancellation: { status: 'state_only' } } })
    await render(true)
    await confirm().trigger('click')
    await flushPromises()
    expect(popup().text()).toContain('managed stop could not be confirmed')
    expect(popup().find('[role="dialog"]').exists()).toBe(true)
    await popup().findAll('button').find(button => button.text() === 'Retry abort')!.trigger('click')
    await flushPromises()
    expect(call).toHaveBeenCalledTimes(2)
    expect(popup().text()).toContain('No managed invocation was stopped')
  })

  it.each([{}, { run_plan_id: 456, status: 'aborted', cancellation: { status: 'stop_unconfirmed' } },
    { run_plan_id: 123, status: 'aborted', cancellation: { status: 'state_only' } }])(
    'does not grant a retry for an already aborted target after unrelated conflict %j', async data => {
      call.mockRejectedValueOnce(new ApiError('Conflict', 409, { detail: 'Unrelated conflict', data }))
      await render(true)
      await confirm().trigger('click')
      await flushPromises()
      expect(popup().text()).not.toContain('Retry abort')
      await useRunAbort().abort()
      expect(call).toHaveBeenCalledTimes(1)
    },
  )

  it('requires a real workflow source link and omits completed, skipped and aborted actions', () => {
    expect(taskRunAbortTarget({ source_kind: 'manual', source_json: null } as TrackerTask)).toBeNull()
    expect(taskRunAbortTarget({ source_kind: 'workflow', source_json: { run_plan_id: '123' } } as unknown as TrackerTask)).toBeNull()
    const linked = { source_kind: 'workflow', source_json: { run_plan_id: 123 }, project_id: 7, title: 'Actual' } as unknown as TrackerTask
    expect(taskRunAbortTarget(linked)).toMatchObject({ projectId: 7, runPlanId: 123, title: 'Actual' })
    for (const status of ['complete', 'completed', 'aborted', 'skipped']) {
      const wrapper = mount(RunAbortAction, { props: { target: { ...target, status } } })
      expect(wrapper.find('button').exists()).toBe(false)
      wrapper.unmount()
    }
  })
})
