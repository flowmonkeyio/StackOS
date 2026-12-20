import { describe, expect, it } from 'vitest'
import { TaskDeliveryStateOutStatus as Status, TaskDeliveryStopContextOutCode as Code, TrackerItemStatus } from '@/api'
import { activeTaskFixture, stoppedDeliveryFixture } from './activeTaskFixtures'
import { emptyFilters, homeTaskState, matchesTask } from './activeTaskFilters'

describe('Home task outcomes', () => {
  it.each([
    [Status.pausing, 'Pausing', 'active'],
    [Status.paused, 'Paused', 'waiting'],
    [Status.manual, 'Manual control', 'active'],
  ] as const)('shows %s without reporting a failure or stopped task', (status, label, scope) => {
    const row = activeTaskFixture({ delivery: { status, ticketKey: 'child', reason: 'Check /tmp/private', stop_context: null } })
    expect(homeTaskState(row)).toMatchObject({ scope, badge: { label }, reason: 'Check [local path]' })
    expect(matchesTask(row, emptyFilters('failed'), '')).toBe(false)
    expect(matchesTask(row, emptyFilters('stopped'), '')).toBe(false)
  })

  it.each([['delivery', 'Delivering'], ['review', 'Reviewing'], ['worker', 'Active now']])(
    'shows a confirmed %s resume without live token counts', (agent, label) => {
      const row = activeTaskFixture({
        active_execution: { invocation_id: 'resumed', ticket_key: 'child', agent, host_key: 'codex',
          model: null, started_at: '2026-12-18T07:05:43Z', live_usage: null, resume_confirmed: true },
      })
      expect(homeTaskState(row)).toMatchObject({ scope: 'active', badge: { label } })
    },
  )

  it.each([Code.agent_failed, Code.native_failure, Code.output_validation, Code.candidate_validation, Code.repair_limit])(
    'finds the stopped parent by Failed for %s', (code) => {
      const row = activeTaskFixture({ delivery: stoppedDeliveryFixture(code) })
      expect(homeTaskState(row)).toMatchObject({ scope: 'failed', badge: { label: 'Failed', tone: 'danger' } })
      expect(matchesTask(row, emptyFilters('failed'), 'Failed')).toBe(true)
      expect(matchesTask(row, emptyFilters('stopped'), '')).toBe(false)
    },
  )

  it('uses the current task and attempt even with historical failures', () => {
    const row = activeTaskFixture({ delivery: stoppedDeliveryFixture(Code.unknown, 'Earlier check failed') })
    row.ticket_summary!.status_counts = { failed: 1 }
    expect(homeTaskState(row).scope).toBe('stopped')
    expect(matchesTask(row, emptyFilters(), 'failed')).toBe(false)
    expect(homeTaskState({ ...row, delivery: null }).scope).toBe('active')
    expect(homeTaskState({ ...row, status: TrackerItemStatus.failed, delivery: null }).scope).toBe('failed')
    const retry = activeTaskFixture({
      delivery: stoppedDeliveryFixture(Code.native_failure, 'Interrupted'),
      active_execution: { invocation_id: 'new', ticket_key: 'child', agent: 'worker', host_key: 'codex',
        model: null, started_at: row.started_at!, live_usage: null },
    })
    expect(homeTaskState(retry)).toMatchObject({ scope: 'active', badge: { label: 'Starting' }, reason: null })
  })
})
