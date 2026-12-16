import { TrackerAgentStatsOutGroup_by as Group } from '@/api'
import { calendarDate } from '@/components/ui/calendarDay'
import { exactUsage, formatTokens, groupLabel, usageFields, usageValue, type AgentStats, type UsageField } from '@/lib/agentActivity'
import { activityDayLabel } from '@/lib/deliveryTrends'
import { resolveAgentHostLogo } from '@/lib/stackos/agentIdentity'

export const usageGroups = [
  { key: Group.agent, label: 'Agent' },
  { key: Group.model, label: 'Model' },
  { key: Group.agent_model, label: 'Agent + model' },
]
const colors = { input: 'chart-ink', cache_read: 'chart-red', output: 'token-output' }
export const tokenOptions = [
  { key: 'total', label: 'All', color: '' },
  ...usageFields.map(field => ({ ...field, color: colors[field.key] })),
] as const

const presets = ['7', '30', '90', '365']

export function periodStart(endDate: string, value: string) {
  const end = calendarDate(endDate)
  if (!end || !presets.includes(value)) return null
  end.setUTCDate(end.getUTCDate() - Number(value) + 1)
  return end.getUTCFullYear() >= 1 ? end.toISOString().slice(0, 10) : null
}

export function periodOptions(endDate: string) {
  return [
    ...presets.map(value => ({ value, label: `Last ${value} days`, disabled: !periodStart(endDate, value) })),
    { value: 'custom', label: 'Custom range', disabled: false },
  ]
}

export function periodValue(startDate: string, endDate: string) {
  return presets.find(value => periodStart(endDate, value) === startDate) ?? 'custom'
}

export function rangeLabel(start: string | null, end: string | null) {
  if (!start || !end) return ''
  const label = (date: string) => start.slice(0, 4) === end.slice(0, 4)
    ? activityDayLabel(date) : `${activityDayLabel(date)}, ${date.slice(0, 4)}`
  return start === end ? label(start) : `${label(start)} – ${label(end)}`
}

function formatShare(share: number | null) {
  if (share == null) return 'N/A'
  if (share > 0 && share < 0.1) return '<0.1%'
  if (share > 99.9 && share < 100) return '>99.9%'
  return `${Number(share.toFixed(1))}%`
}

export function usageRanks(summary: AgentStats, field: UsageField, global: boolean) {
  const total = usageValue(summary.totals, field)
  return summary.rows.map(row => {
    const value = usageValue(row, field)
    const share = value !== null && total ? value * 100 / total : null
    return {
      key: row.group_key, label: groupLabel(row, summary.group_by, global),
      logo: row.host_key ? resolveAgentHostLogo(row.host_key) : null,
      value, detail: exactUsage(row, field), share, percent: formatShare(share),
    }
  }).sort((a, b) => (b.value ?? -1) - (a.value ?? -1))
}

// Delivery is dated by event and work intervals. Token measurements are dated
// by launch. A missing token record must not hide a completion on that day.
export function reportDays(summary: AgentStats) {
  const delivery = new Map(summary.delivery_trends.daily.map(day => [day.date, day]))
  const tokens = new Map(summary.daily.map(day => [day.date, day]))
  return [...new Set([...delivery.keys(), ...tokens.keys()])].sort().map(date => ({
    date, label: activityDayLabel(date), delivery: delivery.get(date), tokens: tokens.get(date),
  }))
}

export function usageNotes(summary: AgentStats): string[] {
  const notes = []
  const missing = summary.totals.coverage.usage_unavailable_attempts
  const unknown = summary.totals.reported_usage.input_with_unknown_cache
  const undated = summary.undated.launch_attempts
  if (missing) notes.push(`Usage missing for ${missing} ${missing === 1 ? 'attempt' : 'attempts'}.`)
  if (unknown) notes.push(`All includes ${formatTokens(unknown, false)} input tokens with unknown cache split. The chart shows available splits.`)
  if (undated) notes.push(`${undated} ${undated === 1 ? 'attempt has' : 'attempts have'} no recorded start date and ${undated === 1 ? 'is' : 'are'} excluded from this range.`)
  return notes
}
