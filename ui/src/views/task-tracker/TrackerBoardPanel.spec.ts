import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { TaskDeliveryStateOutStatus, WorkDurationOutCoverage } from '@/api'
import type { BoardColumn, TrackerStatus, TrackerTask } from '@/lib/task-tracker/types'
import { boardColumnStatus, trackerStatus } from '@/design/status'
import { UiIcon } from '@/components/ui'
import { agentStatsFixture } from '@/views/home/agentStatsFixtures'
import { buildTaskProgressRows } from './viewModel'
import TrackerBoardPanel from './TrackerBoardPanel.vue'
import TaskTrackerCommandPanel from './TaskTrackerCommandPanel.vue'
import RunAbortAction from '@/components/domain/RunAbortAction.vue'
import { taskPriorities } from './taskPriority'

enableAutoUnmount(afterEach)

const automaticDelivery = { status: TaskDeliveryStateOutStatus.running, ticketKey: null, reason: null, stop_context: null }

const headerStates = [
  ...Object.entries(trackerStatus).map(([status, { label }]) => ({ status: status as TrackerStatus, label })),
  ...['Starting', 'Reviewing', 'Delivering', 'Active now', 'Stopped', 'Queued'].map(label => ({ status: 'in-progress' as const, label })),
]

describe('Board header labels and counts', () => {
  it.each(headerStates)('preserves the full $label header across priorities, counts and run controls', ({ status, label }) => {
    const counts = [0, 15, 999999, Number.MAX_SAFE_INTEGER]
    const records = taskPriorities.flatMap(priority => counts.flatMap((total, index) => [false, true].map(linked => {
      const record = task(status)
      record.key = `${priority}-${total}-${linked}`
      record.id = taskPriorities.indexOf(priority) * 8 + index * 2 + Number(linked) + 1
      record.priority_key = priority
      record.delivery = automaticDelivery
      if (label === 'Stopped' || label === 'Queued') record.delivery = { ...automaticDelivery, status: label.toLowerCase() as TaskDeliveryStateOutStatus }
      if (['Starting', 'Reviewing', 'Delivering', 'Active now'].includes(label)) record.active_execution = {
        invocation_id: record.key, ticket_key: record.key, agent: label === 'Reviewing' ? 'sdlc_delivery_reviewer' : label === 'Delivering' ? 'sdlc_delivery' : 'worker',
        host_key: 'codex', model: 'recorded-model', started_at: '2026-11-13T00:00:00Z',
        live_usage: label === 'Starting' ? null : { measured_at: '2026-11-13T00:00:00Z', usage: { unit: 'tokens', status: 'measured', measured: agentStatsFixture().totals.reported_usage } },
      }
      record.source_kind = linked ? 'workflow' : 'manual'
      record.source_json = linked ? { run_plan_id: 123 } : null
      record.ticket_summary = { ...record.ticket_summary!, total_count: total, terminal_count: total ? total - 1 : 0, status_counts: { complete: total ? total - 1 : 0 } }
      return record
    })))
    const rows = buildTaskProgressRows(records, new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows } })
    for (const card of wrapper.findAll('.tracker-board__card')) {
      const row = rows.find(row => card.get('.tracker-board__open').attributes('aria-label')?.startsWith(`Open graph for task #${row.id}:`))!
      expect(card.get('.tracker-board__automated').text()).toBe('Auto')
      expect(card.get('.tracker-board__automated').attributes('aria-label')).toBe('Automated task delivery')
      expect(card.get('.tracker-board__state').text()).toBe(label)
      expect(card.get('.tracker-board__priority').text()).toBe(row.task.priority_key.toUpperCase())
      expect(card.find('.tracker-board__progress').exists()).toBe(row.totalCount > 0)
      if (row.totalCount) expect(card.get('.tracker-board__progress').text()).toBe(`${row.completedCount}/${row.totalCount}`)
      expect(card.find('.tracker-board__actions').exists()).toBe(true)
      const bars = card.findAll('[role="progressbar"][aria-label="Tickets complete"]')
      expect(bars).toHaveLength(row.totalCount ? 1 : 0)
      if (row.totalCount) {
        expect(bars[0]!.attributes('aria-valuetext')).toBe(`${row.completedCount} of ${row.totalCount}`)
        expect(bars[0]!.element.childElementCount).toBe(1)
      }
      expect(card.getComponent(RunAbortAction).props('target')?.runPlanId ?? null).toBe(row.task.source_json ? 123 : null)
      expect(card.find('button button').exists()).toBe(false)
    }
    wrapper.unmount()
  })
})

describe('Work board presentation', () => {
  it('offers explicit placement only for eligible cards through the existing menu', async () => {
    const rows = buildTaskProgressRows([task('not-started')], new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows } })
    await wrapper.get('.tracker-board__priority').trigger('click')
    const action = wrapper.findAll('[role="menuitem"]').find(item => item.text() === 'Move to Backlog')!
    await action.trigger('click')
    expect(wrapper.emitted('place')).toEqual([[{ taskKey: 'board-task', boardColumn: 'backlog' }]])
    expect(wrapper.emitted('openTask')).toBeUndefined()
    await wrapper.setProps({ rows: rows.map(row => ({ ...row, task: { ...row.task, status: 'deferred', board_column: 'backlog' } })) })
    await wrapper.get('.tracker-board__priority').trigger('click')
    expect(wrapper.text()).not.toContain('Move to Todo')
    wrapper.unmount()
  })
  it('uses producer membership and counts through queue, stop, terminal and reopened states', async () => {
    const columns = Object.keys(boardColumnStatus) as BoardColumn[]
    const records: TrackerTask[] = columns.map((board_column, id) => ({ ...task('in-progress'), id, key: board_column, board_column }))
    records.push({ ...task('deferred'), id: 9, key: 'deferred', board_column: 'backlog', metadata_json: { delivery_scope: { resume_condition: 'After operator review' } } })
    const rows = () => buildTaskProgressRows(records, new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows: rows() } })
    expect(wrapper.findAll('.tracker-board__heading h2').map(item => item.text())).toEqual(['Backlog', 'Todo', 'In progress', 'Stopped', 'Done', 'Aborted', 'Failed', 'Skipped'])
    expect(wrapper.findAll('.tracker-board__column').map(column => column.findAll('.tracker-board__card').length)).toEqual([2, 1, 1, 1, 1, 1, 1, 1])
    expect(wrapper.get('[data-task-key="deferred"] .tracker-board__subtitle').attributes('title')).toBe('Resume when: After operator review')
    records[4] = { ...task('not-started'), id: 4, key: 'done', board_column: 'todo' }
    await wrapper.setProps({ rows: rows() })
    expect(wrapper.get('[aria-label="Todo"]').findAll('.tracker-board__card')).toHaveLength(2)
    expect(wrapper.get('[aria-label="Done"]').text()).toContain('No tasks')
    wrapper.unmount()
  })
  it('limits pending edit controls to the conflicting column and keeps task inspection usable', async () => {
    const records = [task('in-progress'), { ...task('complete'), key: 'other', id: 2 }]
    const rows = buildTaskProgressRows(records, new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows, editPending: true, editPendingColumns: ['in-progress'] } })
    const busy = wrapper.get('[aria-label="In progress"]')
    const other = wrapper.get('[aria-label="Done"]')
    expect(busy.get('[data-reorder-handle]').attributes('disabled')).toBeDefined()
    expect(other.get('[data-reorder-handle]').attributes('disabled')).toBeUndefined()
    expect(other.get('.tracker-board__priority').attributes('disabled')).toBeUndefined()
    await busy.get('.tracker-board__open').trigger('click')
    expect(wrapper.emitted('openGraph')).toEqual([['board-task']])
    await wrapper.setProps({ editPending: false, editPendingColumns: [] })
    expect(busy.get('[data-reorder-handle]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })
  it('respects restored opener focus without forcing a new scroll', () => {
    const rows = buildTaskProgressRows([task('in-progress')], new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { attachTo: document.body, props: { rows } })
    const card = wrapper.get<HTMLButtonElement>('.tracker-board__open').element
    const forcedScroll = vi.fn()
    card.scrollIntoView = forcedScroll
    card.focus({ preventScroll: true })
    expect(document.activeElement).toBe(card)
    expect(forcedScroll).not.toHaveBeenCalled()
    wrapper.unmount()
  })
  it('hides only empty projected columns when requested and restores all columns when cleared', async () => {
    const rows = buildTaskProgressRows([task('in-progress')], new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows } })
    expect(wrapper.findAll('.tracker-board__column')).toHaveLength(8)
    await wrapper.setProps({ hideEmptyColumns: true })
    expect(wrapper.findAll('.tracker-board__column')).toHaveLength(1)
    expect(wrapper.get('.tracker-board__column').attributes('aria-label')).toBe('In progress')
    await wrapper.setProps({ rows: [] })
    expect(wrapper.findAll('.tracker-board__column')).toHaveLength(0)
    await wrapper.setProps({ hideEmptyColumns: false })
    expect(wrapper.findAll('.tracker-board__column')).toHaveLength(8)
    wrapper.unmount()
  })
  it('shows recorded work for completed manual cards without an owner or token eligibility', () => {
    const record = { ...task('complete'), owner: null, started_at: '2026-11-01T01:00:00', completed_at: '2026-11-09T05:00:00', work_duration: { coverage: WorkDurationOutCoverage.complete, total_seconds: 100800, observed_at: null, endpoint_at: null, recorded_intervals: 3, unavailable_intervals: 0 } }
    const rows = buildTaskProgressRows([record], new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows } })
    expect(wrapper.get('[aria-label="Work time: 1d 4h"]').text()).toBe('1d 4h')
    expect(wrapper.find('.agent-usage-summary').exists()).toBe(false)
    wrapper.unmount()
  })
  it('uses the shared abort action only for recorded workflow links, beside the card button', async () => {
    const record = { ...task('in-progress'), source_kind: 'workflow', source_json: { run_plan_id: 123 } }
    const rows = buildTaskProgressRows([record], new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows } })
    expect(wrapper.getComponent(RunAbortAction).props('target')).toMatchObject({ projectId: record.project_id, runPlanId: 123, title: record.title })
    expect(wrapper.find('button button').exists()).toBe(false)
    expect(wrapper.get('button.tracker-board__open').attributes('type')).toBe('button')
    expect(wrapper.get('.tracker-board__actions').element.parentElement).toBe(wrapper.get('.tracker-board__identity--header').element)
    await wrapper.get('.tracker-board__actions button').trigger('click')
    expect(wrapper.text()).toContain('Abort run')
    await wrapper.findAll('[role="menuitem"]').find(item => item.text() === 'Task details')!.trigger('click')
    expect(wrapper.emitted('openTask')).toEqual([['board-task']])
    await wrapper.setProps({ rows: rows.map(row => ({ ...row, task: { ...row.task, status: 'complete' as const } })) })
    await wrapper.get('.tracker-board__actions button').trigger('click')
    expect(wrapper.text()).toContain('Task details')
    expect(wrapper.text()).not.toContain('Abort run')
    wrapper.unmount()
  })
  it('retains last actual execution and suppresses task-level blocking while a sibling executes', async () => {
    const metrics = agentStatsFixture().totals
    const execution = { invocation_id: 'actual-call', ticket_key: 'child', agent: 'sdlc_delivery_reviewer', host_key: 'claude-code', model: 'recorded-model', started_at: '2026-11-08T01:00:00Z', live_usage: null }
    metrics.last_execution = execution
    const record = { ...task('in-progress'), delivery: automaticDelivery, agent_stats: metrics, active_execution: execution }
    record.ticket_summary = { ...record.ticket_summary!, blocked_by_titles: ['Actual prerequisite title'] }
    const rows = () => buildTaskProgressRows([structuredClone(record)], new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows: rows() } })
    expect(wrapper.find('.tracker-board__blocked').exists()).toBe(false)
    expect(wrapper.get('[data-active-execution] img').attributes('src')).toBe('/images/claude-code.webp')
    await wrapper.setProps({ rows: rows().map(row => ({ ...row, task: { ...row.task, active_execution: null } })) })
    expect(wrapper.get('[data-last-execution]').text()).toContain('Last: Delivery reviewer')
    expect(wrapper.get('.tracker-board__blocked').attributes('title')).toBe('Blocked by: Actual prerequisite title')
    expect(wrapper.find('.vue-flow__handle').exists()).toBe(false)
  })
  it('shows stopped delivery in its projected column and clears it after resume', async () => {
    const delivery = { ...automaticDelivery, status: TaskDeliveryStateOutStatus.stopped, ticketKey: 'fix-chart', reason: 'Browser access denied.' }
    const record = { ...task('in-progress'), board_column: 'stopped' as BoardColumn, delivery }
    const rows = () => buildTaskProgressRows([structuredClone(record)], new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows: rows() } })
    const card = wrapper.get('[aria-label="Stopped"] .tracker-board__card')
    expect(card.get('.tracker-board__automated').text()).toBe('Auto')
    expect(card.text()).toContain('Stopped')
    expect(card.get('.tracker-board__subtitle').attributes('title')).toBe('Browser access denied.')
    expect(card.text()).not.toContain('Blocked by:')
    record.delivery.status = TaskDeliveryStateOutStatus.running
    record.board_column = 'in-progress'
    await wrapper.setProps({ rows: rows() })
    expect(wrapper.get('[aria-label="In progress"] .tracker-board__card').text()).not.toContain('Delivery stopped')
    expect(wrapper.find('.task-delivery-stop').exists()).toBe(false)
  })
  it('retains terminal lifecycle truth over old delivery metadata', () => {
    const record = { ...task('complete'), delivery: { ...automaticDelivery, status: TaskDeliveryStateOutStatus.stopped, reason: 'Historical stop' } }
    const rows = buildTaskProgressRows([record], new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows } })
    expect(wrapper.get('[aria-label="Done"] .tracker-board__state').text()).toBe('Complete')
    expect(wrapper.get('.tracker-board__subtitle').text()).not.toContain('Historical stop')
    wrapper.unmount()
  })
  it('indicates server-projected automatic delivery and removes the badge when its projection changes', async () => {
    const record = task('in-progress')
    const rows = () => buildTaskProgressRows([structuredClone(record)], new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows: rows() } })
    expect(wrapper.find('.tracker-board__automated').exists()).toBe(false)
    for (const status of Object.values(TaskDeliveryStateOutStatus)) {
      record.delivery = { ...automaticDelivery, status }
      await wrapper.setProps({ rows: rows() })
      if (status === 'pausing' || status === 'paused' || status === 'manual') {
        expect(wrapper.find('.tracker-board__automated').exists()).toBe(false)
        expect(wrapper.get('.tracker-board__state').text()).toBe({ pausing: 'Pausing', paused: 'Paused', manual: 'Manual control' }[status])
        expect(wrapper.find('.tracker-board__usage').exists()).toBe(true)
        continue
      }
      const badge = wrapper.get('.tracker-board__automated')
      expect(badge.text()).toBe('Auto')
      expect(badge.element.parentElement?.classList.contains('tracker-board__identity')).toBe(true)
      expect(badge.classes()).toContain('text-info-fg')
      expect(badge.element.tagName).toBe('SPAN')
    }
    record.delivery = null
    await wrapper.setProps({ rows: rows() })
    expect(wrapper.find('.tracker-board__automated').exists()).toBe(false)
  })

  it('renders all three projected fields with exact values, independent missing data and zero', async () => {
    const metrics = agentStatsFixture().totals
    const record = { ...task('in-progress'), delivery: automaticDelivery, agent_stats: metrics }
    const rows = () => buildTaskProgressRows([{ ...record, agent_stats: structuredClone(metrics) }], new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows: rows() } })
    expect(wrapper.findAll('dt').map(label => label.text())).toEqual(['Input', 'Cache', 'Output'])
    expect(wrapper.get('[data-usage-field="input"] dd').attributes('aria-label')).toContain('30 tokens')
    metrics.reported_usage.input = 0
    metrics.reported_usage.remaining_input = 0
    await wrapper.setProps({ rows: rows() })
    expect(wrapper.get('[data-usage-field="input"] dd').text()).toBe('0')
    metrics.coverage.usage_status = 'partial' as never
    metrics.reported_usage.cache_read = null
    metrics.reported_usage.remaining_input = null
    await wrapper.setProps({ rows: rows() })
    expect(wrapper.get('[data-usage-field="cache_read"] dd').text()).toBe('N/A')
    expect(wrapper.get('[data-usage-field="output"] dd').text()).toBe('30')
    expect(wrapper.text()).not.toContain('Partial')
    metrics.reported_usage.input = null
    metrics.reported_usage.output = null
    await wrapper.setProps({ rows: rows() })
    expect(wrapper.findAll('dd[tabindex]').map(item => item.text())).toEqual(['N/A', 'N/A', 'N/A'])
    metrics.launch_attempts = 0
    await wrapper.setProps({ rows: rows() })
    expect(wrapper.get('button').text()).not.toContain('No recorded usage')
  })

  it('omits usage for manual workflow tasks despite measured tokens and shows non-engineering automation', async () => {
    const record = { ...task('in-progress'), task_type: 'workflow', source_kind: 'workflow', source_json: { template_key: 'seo.content-refresh' }, agent_stats: agentStatsFixture().totals }
    const rows = () => buildTaskProgressRows([structuredClone(record)], new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows: rows() } })
    expect(wrapper.find('.agent-usage-summary').exists()).toBe(false)
    expect(wrapper.text()).not.toMatch(/Input|Cache|Output|No recorded usage/)
    record.delivery = automaticDelivery
    await wrapper.setProps({ rows: rows() })
    expect(wrapper.get('.agent-usage-summary').classes()).toContain('agent-usage-summary--compact')
    record.agent_stats.reported_usage.input = null
    record.agent_stats.reported_usage.remaining_input = null
    record.agent_stats.reported_usage.cache_read = null
    record.agent_stats.reported_usage.output = null
    await wrapper.setProps({ rows: rows() })
    expect(wrapper.findAll('.agent-usage-summary dd').map(item => item.text())).toEqual(['N/A', 'N/A', 'N/A'])
  })

  it('keeps all eight columns and an explicit open target separate from edit controls', async () => {
    const rows = buildTaskProgressRows([task('in-progress')], new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows } })
    expect(wrapper.findAll('.tracker-board__column').map(column => column.attributes('aria-label'))).toEqual(Object.values(boardColumnStatus).map(status => status.label))
    expect(wrapper.findAll('.tracker-board__empty')).toHaveLength(7)
    expect(wrapper.get('[aria-label="Task board"]').attributes('tabindex')).toBe('0')
    expect(wrapper.findAll('.tracker-board__heading h2').map(heading => heading.text())).toEqual(Object.values(boardColumnStatus).map(status => status.label))
    expect(wrapper.findAll('.tracker-board__heading').map(heading => heading.findComponent(UiIcon).props('name'))).toEqual(Object.values(boardColumnStatus).map(status => status.icon))
    expect(wrapper.findAll('[draggable="true"]')).toHaveLength(1)
    expect(wrapper.text()).toContain('0/2')
    const card = wrapper.get('.tracker-board__open')
    expect(card.attributes('aria-label')).toBe('Open graph for task #1: Build task board')
    expect(card.findAll('button, a, input, select, [role="button"]')).toHaveLength(0)
    await card.trigger('click')
    expect(wrapper.emitted('openGraph')).toEqual([['board-task']])
  })

  it('shows ordinary assignment and counts only complete tickets without labeling the task blocked', () => {
    const record = { ...task('in-progress'), owner: 'delivery.agent', source_kind: 'workflow', source_json: { template_key: 'engineering.tracked-delivery' } }
    record.ticket_summary = { ...record.ticket_summary!, total_count: 3, terminal_count: 3, blocked_count: 1, status_counts: { complete: 1, failed: 1, skipped: 1 } }
    const rows = buildTaskProgressRows([record], new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows } })
    const card = wrapper.get('.tracker-board__card')
    expect(card.get('.active-execution-line__agent').text()).toBe('Assigned: delivery.agent')
    expect(card.get('.tracker-board__subtitle').text()).toBe('Tracked delivery')
    expect(card.get('.active-execution-line__elapsed').text()).toBe('N/A')
    expect(card.find('.tracker-board__source').exists()).toBe(false)
    expect(card.text()).not.toContain('engineering.tracked-delivery')
    expect(card.find('time').exists()).toBe(false)
    expect(card.find('[data-active-execution]').exists()).toBe(false)
    expect(card.text()).not.toContain('Blocked')
    expect(card.get('[title="1 of 3 tickets complete"]').text()).toBe('1/3')
    const progress = card.get('[role="progressbar"]')
    expect(progress.attributes('aria-valuenow')).toBe('1')
    expect(progress.attributes('aria-valuemax')).toBe('3')
    expect(parseFloat(progress.get<HTMLElement>('.ticket-progress__fill').element.style.width)).toBeCloseTo(100 / 3)
    expect(card.text()).not.toContain('3/3')
  })

  it('omits empty checklist, blocker and owner decorations without losing the accessible task title', () => {
    const record = { ...task('not-started'), owner: null, ticket_summary: null, title: 'Long task title '.repeat(20), goal: 'Check service token=private-value' }
    const rows = buildTaskProgressRows([record], new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows } })
    const card = wrapper.get('.tracker-board__card')
    expect(card.get('.tracker-board__open').attributes('aria-label')).toBe(`Open graph for task #1: ${record.title}`)
    expect(card.get('.tracker-board__title').attributes('title')).toBe(record.title)
    expect(card.get('.tracker-board__subtitle').attributes('title')).toBe('Check service token=[redacted]')
    expect(card.text()).not.toContain('private-value')
    expect(card.find('.tracker-board__owner').exists()).toBe(false)
    expect(card.text()).not.toContain('0/0')
    expect(card.text()).not.toContain('Blocked')
    expect(card.text()).not.toContain('manual')
    expect(card.get('[aria-label="Work time: N/A · Unavailable"]').text()).toBe('N/A')
    expect(card.text()).not.toMatch(/tokens/i)
  })

  it.each([
    ['Codex', '/images/openai.webp'],
    ['codex-main', '/images/openai.webp'],
    ['Claude', '/images/claude.webp'],
    ['Claude Code', '/images/claude-code.webp'],
    ['Gemini', '/images/gemini.webp'],
    ['Hermes', '/images/hermes.webp'],
    ['Grok', '/images/grok.png'],
    ['Grok Build', '/images/grok.png'],
  ])('uses the shared Overview logo for %s owners', (owner, logo) => {
    const record = { ...task('in-progress'), owner }
    const rows = buildTaskProgressRows([record], new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows } })
    const mark = wrapper.get('.active-execution-line img')
    expect(mark.attributes('src')).toBe(logo)
    expect(mark.attributes('alt')).toBe(owner)
    expect(wrapper.get('.active-execution-line').attributes('title')).toBe(`Assigned: ${owner}`)
  })

  it('keeps a human assignment instead of guessing an agent brand', () => {
    const record = { ...task('in-progress'), owner: 'Claude Monet' }
    record.ticket_summary = { ...record.ticket_summary!, blocked_count: 1 }
    const rows = buildTaskProgressRows([record], new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    const wrapper = mount(TrackerBoardPanel, { props: { rows } })
    expect(wrapper.get('.active-execution-line__agent').text()).toBe('Assigned: Claude Monet')
    expect(wrapper.find('.active-execution-line img').exists()).toBe(false)
    expect(wrapper.get('button').text()).not.toMatch(/manual|Blocked/)
  })

  it('renders only Board and Graph, with the task picker exclusive to the graph', async () => {
    const wrapper = mount(TaskTrackerCommandPanel, { props: {
      viewMode: 'board', activeTaskKey: 'board-task', taskOptions: [], boardFilters: { clauses: [], completed: 'all', hideEmptyColumns: false }, workflowOptions: [],
      assigneeOptions: [], taskRowsCount: 1, tasksCount: 1, indexAvailable: true, taskAvailable: true, taskId: 1, completedCount: 12, totalCount: 20,
    } })
    expect(wrapper.find('[aria-label="Board filters"]').exists()).toBe(true)
    expect(wrapper.find('[aria-label="Selected task"]').exists()).toBe(false)
    expect(wrapper.find('input[type="search"]').exists()).toBe(false)
    await wrapper.setProps({ viewMode: 'graph' })
    expect(wrapper.find('[aria-label="Selected task"]').exists()).toBe(true)
    expect(wrapper.find('[aria-label="Board filters"]').exists()).toBe(false)
    const metrics = agentStatsFixture().totals
    await wrapper.setProps({ taskAgentStats: metrics })
    expect(wrapper.find('.tracker-command-panel__usage').exists()).toBe(false)
    await wrapper.setProps({ taskAutomated: true })
    expect(wrapper.get('.tracker-command-panel__usage').findAll('dt').map(label => label.text())).toEqual(['Input', 'Cache', 'Output'])
    expect(wrapper.get('[data-usage-field="cache_read"] dd').text()).toBe('40')
    await wrapper.setProps({ taskAgentStats: null, taskAutomated: true })
    expect(wrapper.findAll('.tracker-command-panel__usage dd').map(item => item.text())).toEqual(['N/A', 'N/A', 'N/A'])
    expect(wrapper.get('.ui-badge').text()).toBe('Automated')
    expect(wrapper.get('.ui-badge').classes()).toContain('text-info-fg')
    await wrapper.setProps({ taskDelivery: { status: 'stopped', ticketKey: 'fix-chart', reason: 'Browser access denied.' } })
    expect(wrapper.get('.tracker-command-panel__progress').text()).toContain('Stopped')
    expect(wrapper.get('.tracker-command-panel__progress').attributes('title')).toBe('Browser access denied.')
    expect(wrapper.text()).toContain('12/20 complete')
    expect(wrapper.text()).not.toContain('dependencies')
    expect(wrapper.find('.tracker-command-panel__graph-count').exists()).toBe(false)
    await wrapper.setProps({ taskAvailable: false })
    expect(wrapper.find('.tracker-command-panel__usage').exists()).toBe(false)
    expect(wrapper.find('.task-delivery-stop').exists()).toBe(false)
  })
})

describe('Board card controls', () => {
  function setup() {
    const records = ['first', 'second', 'third'].map((key, i) => ({ ...task('in-progress'), key, id: i + 1 }))
    const rows = buildTaskProgressRows(records, new Map(), { search: '', status: 'all', workflow: '', assignee: '' })
    // The Board projection supplies saved order; the card consumes it directly.
    rows.sort((a, b) => a.id - b.id)
    const wrapper = mount(TrackerBoardPanel, { attachTo: document.body, props: { rows, interactionKey: 'filters-1' } })
    wrapper.findAll('[data-reorder-key]').forEach((node, index) => {
      vi.spyOn(node.element, 'getBoundingClientRect').mockReturnValue({ top: 40 + index * 248, bottom: 264 + index * 248, height: 224, left: 0, right: 300, width: 300 } as DOMRect)
    })
    return wrapper
  }
  const transfer = () => ({ setData: vi.fn(), setDragImage: vi.fn(), effectAllowed: '', dropEffect: '' })

  it('edits priority without opening or moving the card and preserves ID in its open label', async () => {
    const wrapper = setup()
    await wrapper.get('.tracker-board__priority').trigger('click')
    await wrapper.get('[role="menuitem"]').trigger('click')
    expect(wrapper.emitted('priority')).toEqual([[{ taskKey: 'first', priority: 'p0' }]])
    expect(wrapper.emitted('openTask')).toBeUndefined()
    expect(wrapper.emitted('move')).toBeUndefined()
    expect(wrapper.get('.tracker-board__open').attributes('aria-label')).toContain('#1')
    expect(wrapper.get('[aria-label="Priority P2"]').classes()).toContain('text-info-fg')
    expect(wrapper.find('button button').exists()).toBe(false)
    wrapper.unmount()
  })
  it('offers keyboard Move up/down through the same neighbor intent and disables boundary moves', async () => {
    const wrapper = setup()
    await wrapper.get('[data-reorder-handle]').trigger('click')
    expect(wrapper.get('[role="menuitem"]').attributes('disabled')).toBeDefined()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    expect(wrapper.emitted('move')).toEqual([[{ taskKey: 'first', anchorKey: 'second', placement: 'after' }]])
    expect(wrapper.emitted('openTask')).toBeUndefined()
    wrapper.unmount()
  })
  it('lifts only by the grip and drops before/after a same-column neighbor', async () => {
    const wrapper = setup()
    const dataTransfer = transfer()
    await wrapper.get('[data-reorder-handle]').trigger('dragstart', { dataTransfer })
    expect(dataTransfer.setDragImage).toHaveBeenCalled()
    expect(wrapper.find('.ui-reorder-list__placeholder').exists()).toBe(true)
    await wrapper.findAll('.tracker-board__card-wrap')[1]!.trigger('dragover', { dataTransfer, clientY: 500 })
    expect(wrapper.find('.ui-reorder-list__before').exists()).toBe(true)
    await wrapper.get('[aria-label="In progress"] .tracker-board__cards').trigger('drop', { dataTransfer, clientY: 500 })
    expect(wrapper.emitted('move')).toEqual([[{ taskKey: 'first', anchorKey: 'third', placement: 'before' }]])
    expect(wrapper.find('.ui-reorder-list__placeholder').exists()).toBe(false)
    wrapper.unmount()
  })
  it('keeps a lift across title and usage refreshes but treats the same visible position as a no-op', async () => {
    const wrapper = setup()
    const dataTransfer = transfer()
    await wrapper.get('[data-reorder-handle]').trigger('dragstart', { dataTransfer })
    await wrapper.setProps({ rows: wrapper.props('rows').map(row => ({ ...row, task: { ...row.task, title: 'Updated title', updated_at: '2026-11-11T00:00:00Z' } })) })
    expect(wrapper.find('.ui-reorder-list__placeholder').exists()).toBe(true)
    // Before the next visible item is still the source's current position.
    await wrapper.findAll('.tracker-board__card-wrap')[1]!.trigger('dragover', { dataTransfer, clientY: 300 })
    await wrapper.get('[aria-label="In progress"] .tracker-board__cards').trigger('drop', { dataTransfer, clientY: 300 })
    expect(wrapper.emitted('move')).toBeUndefined()
    wrapper.unmount()
  })
  it.each(['escape', 'outside', 'status', 'filters', 'hidden', 'project', 'source-rank', 'target-status', 'target-removal'])('cancels a %s gesture without a write', async (change) => {
    const wrapper = setup()
    const dataTransfer = transfer()
    await wrapper.get('[data-reorder-handle]').trigger('dragstart', { dataTransfer })
    await wrapper.findAll('.tracker-board__card-wrap')[1]!.trigger('dragover', { dataTransfer, clientY: 500 })
    if (change === 'escape') document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    if (change === 'outside') await wrapper.get('[aria-label="Done"]').trigger('drop', { dataTransfer })
    if (change === 'status') await wrapper.setProps({ rows: wrapper.props('rows').map(row => row.key === 'first' ? { ...row, task: { ...row.task, status: 'complete' as const } } : row) })
    if (change === 'filters') await wrapper.setProps({ interactionKey: 'filters-2' })
    if (change === 'hidden') await wrapper.setProps({ rows: wrapper.props('rows').slice(1) })
    if (change === 'project') await wrapper.setProps({ rows: wrapper.props('rows').map(row => ({ ...row, task: { ...row.task, project_id: 2 } })) })
    if (change === 'source-rank') await wrapper.setProps({ rows: wrapper.props('rows').map(row => row.key === 'first' ? { ...row, task: { ...row.task, order_index: 7 } } : row) })
    if (change === 'target-status') await wrapper.setProps({ rows: wrapper.props('rows').map(row => row.key === 'third' ? { ...row, task: { ...row.task, status: 'complete' as const } } : row) })
    if (change === 'target-removal') await wrapper.setProps({ rows: wrapper.props('rows').filter(row => row.key !== 'third') })
    await wrapper.get('[aria-label="In progress"] .tracker-board__cards').trigger('drop', { dataTransfer, clientY: 500 })
    expect(wrapper.emitted('move')).toBeUndefined()
    expect(wrapper.find('.ui-reorder-list__placeholder').exists()).toBe(false)
    wrapper.unmount()
  })
})

function task(status: TrackerStatus): TrackerTask {
  return {
    id: 1, project_id: 1, tracker_id: 1, key: 'board-task', title: 'Build task board', goal: '', description: '', status,
    board_column: status === 'complete' ? 'done' : status === 'deferred' ? 'backlog' : status === 'not-started' ? 'todo' : status,
    priority_key: 'p2', lane_key: 'implementation', owner: 'Codex', task_type: 'manual', order_index: 1, source_kind: 'manual', source_json: null,
    definition_of_done_json: [], constraints_json: [], expected_outcomes_json: [], completion_evidence_json: null, context_json: null,
    metadata_json: null, created_by: 'codex', created_at: '2026-10-28T00:00:00Z', updated_at: '2026-10-28T00:00:00Z', started_at: null, completed_at: null,
    ticket_summary: { total_count: 2, terminal_count: 2, in_progress_count: 0, blocked_count: 0, status_counts: { failed: 1, skipped: 1 }, assignees: [], search_text: '' },
  }
}
