import { describe, expect, it } from 'vitest'
import { agentStatsFixture, groupedAgentStatsFixture } from './agentStatsFixtures'
import { periodOptions, periodStart, periodValue, rangeLabel, reportDays, usageNotes, usageRanks } from './usageViewModel'

describe('Usage display data', () => {
  it('anchors presets on the inclusive Through date even across leap days and calendar years', () => {
    expect(periodStart('2024-03-01', '7')).toBe('2024-02-24')
    expect(periodStart('2025-02-29', '7')).toBeNull()
    expect(periodStart('0001-01-06', '7')).toBeNull()
    expect(periodOptions('0001-01-07').map(item => item.disabled)).toEqual([false, true, true, true, false])
    expect(periodValue('2025-12-03', '2026-01-01')).toBe('30')
    expect(periodValue('2025-12-02', '2026-01-01')).toBe('custom')
    expect(rangeLabel('2025-12-02', '2026-01-01')).toBe('Dec 2, 2025 – Jan 1, 2026')
  })

  it('joins available dates without inventing a token count or dropping a completion', () => {
    const summary = agentStatsFixture()
    const { totals } = summary.delivery_trends
    summary.delivery_trends.daily = ['2026-11-07', '2026-11-01'].map(date => ({ ...totals, date }))
    expect(reportDays(summary).map(day => [day.date, !!day.delivery, !!day.tokens])).toEqual([
      ['2026-11-01', true, false], ['2026-11-06', false, true], ['2026-11-07', true, false],
    ])
  })

  it('ranks the selected field by its own total, with measured zero and missing values kept separate', () => {
    const summary = groupedAgentStatsFixture('agent_model')
    expect(usageRanks(summary, 'output', true).every(row => row.value === 0 && row.percent === 'N/A')).toBe(true)
    summary.totals.reported_usage.output = 20_000
    summary.rows[0]!.reported_usage.output = 1
    summary.rows[1]!.reported_usage.output = 19_999
    summary.rows[2]!.coverage.fields!.output!.measured_attempts = 0
    const rows = usageRanks(summary, 'output', true)
    expect(rows.map(row => [row.key, row.value, row.percent])).toEqual([
      ['a-6', 19_999, '>99.9%'], ['a-61', 1, '<0.1%'], ['b-61', null, 'N/A'],
    ])
    expect(rows[0]!.detail).toContain('19,999 tokens')
    expect(rows[0]!.label).toContain('Fixture project')
  })

  it('discloses missing receipts, undated attempts and unknown cache splits only when applicable', () => {
    const summary = agentStatsFixture()
    expect(usageNotes(summary)).toEqual([])
    summary.undated.launch_attempts = 2
    summary.totals.coverage.usage_unavailable_attempts = 1
    summary.totals.reported_usage.input_with_unknown_cache = 1_234
    expect(usageNotes(summary)).toEqual([
      'Usage missing for 1 attempt.',
      'All includes 1,234 input tokens with unknown cache split. The chart shows available splits.',
      '2 attempts have no recorded start date and are excluded from this range.',
    ])
  })
})
