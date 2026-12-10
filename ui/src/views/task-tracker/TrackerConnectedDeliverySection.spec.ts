import { mount } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { TaskDeliveryStateOutStatus } from '@/api'
import type { TrackerTask } from '@/lib/task-tracker/types'
import TrackerConnectedDeliverySection from './TrackerConnectedDeliverySection.vue'
import type { ConnectedComputer } from './useServerWorkControls'

const CONN_ID = '11111111-1111-4111-8111-111111111111'

function makeTask(overrides: Partial<TrackerTask> = {}): TrackerTask {
  return {
    id: 1,
    project_id: 7,
    tracker_id: 1,
    key: 'manual-1',
    title: 'Manual task',
    goal: 'Goal',
    description: 'Description',
    status: 'not-started',
    board_column: 'todo',
    priority_key: 'p2',
    lane_key: 'implementation',
    owner: null,
    task_type: 'task',
    order_index: 0,
    source_kind: 'manual',
    source_json: null,
    definition_of_done_json: [],
    constraints_json: [],
    expected_outcomes_json: [],
    completion_evidence_json: null,
    context_json: null,
    metadata_json: null,
    created_by: null,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    started_at: null,
    completed_at: null,
    ...overrides,
  }
}

const authorizedComputer: ConnectedComputer = {
  project_id: 7,
  connection_id: CONN_ID,
  status: 'authorized',
  connection_state: 'connected',
  unresolved_tasks: [],
}

function mountSection(overrides: Record<string, unknown> = {}) {
  return mount(TrackerConnectedDeliverySection, {
    props: {
      task: makeTask(),
      tickets: [],
      computers: [authorizedComputer],
      computerOptions: [
        { value: '', label: 'Choose a computer', disabled: false },
        { value: CONN_ID, label: `${CONN_ID} · Connected`, disabled: false },
      ],
      selectedConnectionId: CONN_ID,
      computersLoading: false,
      computersError: null,
      startingDelivery: false,
      deliveryError: null,
      deliveryNotice: null,
      unresolvedTargets: [],
      reconciling: false,
      reconcileError: null,
      reconcileNotice: null,
      catalogueMode: true,
      sessionKey: 'session-a',
      ...overrides,
    },
  })
}

describe('TrackerConnectedDeliverySection inline Codex agent entry', () => {
  it('shows inline agent fields on fresh ordinary tasks in catalogueMode, including empty delivery stubs', () => {
    for (const metadata of [
      null,
      {},
      { delivery: {} },
      { delivery: { agents: {} } },
      { delivery: { delivery_agent: null, review_agent: null } },
      { delivery: { delivery_agent: {}, review_agent: {} } },
    ]) {
      const wrapper = mountSection({ task: makeTask({ metadata_json: metadata }) })
      expect(wrapper.find('[data-inline-delivery-agents]').exists()).toBe(true)
      expect(wrapper.find('[data-delivery-agent-name]').exists()).toBe(true)
      expect(wrapper.find('[data-delivery-agent-instructions]').exists()).toBe(true)
      expect(wrapper.find('[data-review-agent-name]').exists()).toBe(true)
      expect(wrapper.find('[data-review-agent-instructions]').exists()).toBe(true)
      expect(wrapper.get('[data-start-delivery]').attributes('disabled')).toBeUndefined()
      wrapper.unmount()
    }
  })

  it('hides inline agent fields outside catalogueMode, on workflow tasks, and on tasks with retained agents or resume state', () => {
    const cases: Array<{ label: string; props: Record<string, unknown> }> = [
      { label: 'non-catalogue mode', props: { catalogueMode: false } },
      {
        label: 'workflow task',
        props: {
          task: makeTask({
            key: 'workflow-10',
            source_kind: 'workflow',
            source_json: { run_plan_id: 10 },
          }),
        },
      },
      {
        label: 'retained delivery.agents',
        props: {
          task: makeTask({
            metadata_json: {
              delivery: {
                status: 'stopped',
                agents: {
                  delivery_agent: { name: 'builder', instructions: 'Build', host_key: 'codex' },
                  review_agent: { name: 'reviewer', instructions: 'Review', host_key: 'codex' },
                },
              },
            },
          }),
        },
      },
      {
        label: 'legacy retained delivery.delivery_agent',
        props: {
          task: makeTask({
            metadata_json: {
              delivery: {
                delivery_agent: { name: 'legacy-builder', instructions: 'Build' },
              },
            },
          }),
        },
      },
      {
        label: 'legacy retained delivery.review_agent',
        props: {
          task: makeTask({
            metadata_json: {
              delivery: {
                review_agent: { name: 'legacy-reviewer', instructions: 'Review' },
              },
            },
          }),
        },
      },
      {
        label: 'resumed stopped delivery projection',
        props: {
          task: makeTask({
            status: 'in-progress',
            board_column: 'stopped',
            delivery: {
              status: TaskDeliveryStateOutStatus.stopped,
              ticketKey: null,
              reason: 'Paused',
              stop_context: null,
              needs_attention: false,
              stop_unconfirmed: false,
            },
          }),
        },
      },
    ]

    for (const item of cases) {
      const wrapper = mountSection(item.props)
      expect(wrapper.find('[data-inline-delivery-agents]').exists(), item.label).toBe(false)
      expect(wrapper.get('[data-start-delivery]').attributes('disabled'), item.label).toBeUndefined()
      awaitableEmitCheck(wrapper)
      wrapper.unmount()
    }
  })

  it('keeps all 4 fields optional when blank and strictly validates partial, whitespace, and duplicate names', async () => {
    const wrapper = mountSection()
    const startBtn = () => wrapper.get('[data-start-delivery]')

    // All 4 blank -> 1-click start enabled.
    expect(startBtn().attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-inline-agents-error]').exists()).toBe(false)

    // Whitespace in one field activates strict group validation.
    await wrapper.get('[data-delivery-agent-name]').setValue('   ')
    expect(startBtn().attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-inline-agents-error]').text()).toContain('both delivery and review')

    // Clearing back to blank restores optional 1-click start.
    await wrapper.get('[data-delivery-agent-name]').setValue('')
    expect(startBtn().attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-inline-agents-error]').exists()).toBe(false)

    // Partial entry (3 of 4 fields filled) disables submit and blocks emission.
    await wrapper.get('[data-delivery-agent-name]').setValue('codex-delivery')
    await wrapper.get('[data-delivery-agent-instructions]').setValue('Implement the task')
    await wrapper.get('[data-review-agent-name]').setValue('codex-review')
    expect(startBtn().attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-inline-agents-error]').text()).toContain('both delivery and review')
    await startBtn().trigger('click')
    expect(wrapper.emitted('startDelivery')).toBeUndefined()

    // Whitespace-only 4th field remains invalid.
    await wrapper.get('[data-review-agent-instructions]').setValue('   ')
    expect(startBtn().attributes('disabled')).toBeDefined()

    // Duplicate trimmed names disable submit with independence feedback.
    await wrapper.get('[data-review-agent-name]').setValue('  codex-delivery  ')
    await wrapper.get('[data-review-agent-instructions]').setValue('Review independently')
    expect(startBtn().attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-inline-agents-error]').text()).toContain('distinct')

    // Distinct trimmed names and all 4 non-empty enable submit and emit the draft.
    await wrapper.get('[data-review-agent-name]').setValue('  codex-review  ')
    expect(startBtn().attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-inline-agents-error]').exists()).toBe(false)

    await startBtn().trigger('click')
    expect(wrapper.emitted('startDelivery')).toEqual([
      [
        {
          deliveryName: 'codex-delivery',
          deliveryInstructions: 'Implement the task',
          reviewName: '  codex-review  ',
          reviewInstructions: 'Review independently',
        },
      ],
    ])
    wrapper.unmount()
  })

  it('resets inline agent drafts on task, project, session, and retained-agent changes without Vue watchers', async () => {
    const wrapper = mountSection()

    async function fillDraft() {
      await wrapper.get('[data-delivery-agent-name]').setValue('builder')
      await wrapper.get('[data-delivery-agent-instructions]').setValue('Build it')
      await wrapper.get('[data-review-agent-name]').setValue('reviewer')
      await wrapper.get('[data-review-agent-instructions]').setValue('Review it')
    }

    function expectEmptyDraft() {
      expect((wrapper.get('[data-delivery-agent-name]').element as HTMLInputElement).value).toBe('')
      expect((wrapper.get('[data-delivery-agent-instructions]').element as HTMLTextAreaElement).value).toBe('')
      expect((wrapper.get('[data-review-agent-name]').element as HTMLInputElement).value).toBe('')
      expect((wrapper.get('[data-review-agent-instructions]').element as HTMLTextAreaElement).value).toBe('')
    }

    // 1. Task key change resets drafts.
    await fillDraft()
    await wrapper.setProps({ task: makeTask({ id: 2, key: 'manual-2' }) })
    expectEmptyDraft()

    // 2. Project ID change (even with identical task key) resets drafts.
    await fillDraft()
    await wrapper.setProps({ task: makeTask({ id: 2, project_id: 8, key: 'manual-2' }) })
    expectEmptyDraft()

    // 3. Session identity change resets drafts.
    await fillDraft()
    await wrapper.setProps({ sessionKey: 'session-b' })
    expectEmptyDraft()

    // 4. Transition to retained agents hides fields and clears prior draft.
    await fillDraft()
    await wrapper.setProps({
      task: makeTask({
        id: 2,
        project_id: 8,
        key: 'manual-2',
        metadata_json: {
          delivery: {
            agents: { delivery_agent: { name: 'saved', instructions: 'Saved' } },
          },
        },
      }),
    })
    expect(wrapper.find('[data-inline-delivery-agents]').exists()).toBe(false)
    await wrapper.setProps({
      task: makeTask({ id: 2, project_id: 8, key: 'manual-2', metadata_json: null }),
    })
    expectEmptyDraft()

    // Source remains watcher-free.
    const sourcePath = join(dirname(fileURLToPath(import.meta.url)), 'TrackerConnectedDeliverySection.vue')
    const source = readFileSync(sourcePath, 'utf8')
    expect(source).not.toMatch(/\b(?:watch|watchEffect|watchPostEffect|watchSyncEffect)\s*\(/)
    wrapper.unmount()
  })

  it('enables inline agents in serverMode, keeps Refresh computers label stable while loading, and confirms Stop delivery for active ordinary tasks', async () => {
    const runningTask = makeTask({
      status: 'in-progress',
      delivery: {
        status: TaskDeliveryStateOutStatus.running,
        needs_attention: false,
      } as TrackerTask['delivery'],
    })
    const wrapper = mountSection({
      task: makeTask({ metadata_json: null }),
      catalogueMode: false,
      serverMode: true,
      computersLoading: true,
    })

    // Server browser mode (serverMode=true, catalogueMode=false) enables inline Codex agents.
    expect(wrapper.find('[data-inline-delivery-agents]').exists()).toBe(true)
    // Refresh computers keeps stable label while :loading=true (pattern:5).
    const refreshBtn = wrapper.findAll('button').find((b) => b.text() === 'Refresh computers')
    expect(refreshBtn).toBeDefined()
    expect(refreshBtn!.attributes('aria-busy')).toBe('true')
    expect(wrapper.text()).not.toContain('Refreshing computers')

    // Active ordinary connected task renders Stop delivery with UiConfirmDialog confirmation.
    await wrapper.setProps({ task: runningTask, computersLoading: false })
    const stopBtn = wrapper.get('[data-stop-delivery]')
    expect(stopBtn.text()).toBe('Stop delivery')
    await stopBtn.trigger('click')

    const confirmDialog = document.querySelector('[role="alertdialog"], [role="dialog"]')
    expect(confirmDialog?.textContent).toContain('Stop connected delivery?')
    const confirmBtn = Array.from(confirmDialog!.querySelectorAll<HTMLButtonElement>('button')).find(
      (b) => b.textContent?.trim() === 'Stop delivery',
    )!
    confirmBtn.click()
    await wrapper.vm.$nextTick()
    expect(wrapper.emitted('stopDelivery')).toHaveLength(1)

    // Workflow tasks do not render the ordinary Stop delivery button (they use RunAbortAction).
    await wrapper.setProps({
      task: makeTask({
        status: 'in-progress',
        source_kind: 'workflow',
        source_json: { run_plan_id: 99 },
        delivery: { status: TaskDeliveryStateOutStatus.running } as TrackerTask['delivery'],
      }),
    })
    expect(wrapper.find('[data-stop-delivery]').exists()).toBe(false)
    wrapper.unmount()
  })
})

function awaitableEmitCheck(wrapper: ReturnType<typeof mountSection>) {
  wrapper.get('[data-start-delivery]').element.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  const emitted = wrapper.emitted('startDelivery')
  expect(emitted).toEqual([[undefined]])
}
