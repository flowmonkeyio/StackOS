import type { SchemaDesiredAccount, SchemaHostSubscription, SchemaHostSubscriptionsOut, SchemaSubscriptionMeter } from '@/api'
import { sanitizeForDisplay } from '@/lib/stackos/json'
import { knownAgentHosts } from './agentHostPresentation'
import type { HomeSubscriptions } from './useHomeSubscriptions'

// One installation-wide record for both dashboards. Never persist inventory,
// plans, diagnostics or the operation response itself.
const key = 'stackos:home-subscriptions'
const hosts = Object.keys(knownAgentHosts)
const maxLength = 64 * 1024
type Measurement = SchemaDesiredAccount & Pick<SchemaHostSubscription, 'meters'> & { checked_at: string }

export function validInstant(value: unknown): value is string {
  if (typeof value !== 'string'
    || !/^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)$/.test(value)
    || !Number.isFinite(Date.parse(value))) return false
  // Date.parse silently normalizes impossible days such as February 30.
  const day = value.slice(0, 10)
  return new Date(day).toISOString().slice(0, 10) === day
}

export function validMeter(meter: SchemaSubscriptionMeter) {
  return !!meter && typeof meter.scope === 'string' && !!meter.scope.trim()
    && sanitizeForDisplay(meter.scope) === meter.scope
    && Number.isFinite(meter.remaining_percent) && meter.remaining_percent >= 0 && meter.remaining_percent <= 100
    && (meter.resets_at === null || typeof meter.resets_at === 'string')
}

// Project the same allowlist in both directions. A null account with a
// revision is the daemon's explicit native selection, unlike a missing one.
function measurement(
  checked_at: string | null, selection?: SchemaDesiredAccount, windows?: SchemaHostSubscription['meters'],
): Measurement | undefined {
  if (!selection || !validInstant(checked_at) || !Array.isArray(windows) || !windows.length) return
  const { account_ref, revision } = selection
  if (!Number.isSafeInteger(revision) || revision < 0 || (account_ref !== null
    && (typeof account_ref !== 'string' || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(account_ref)))) return
  const meters: Measurement['meters'] = []
  for (const meter of windows) {
    if (!validMeter(meter)) return
    const { scope, remaining_percent, resets_at } = meter
    // Native window names can combine three 120-character labels.
    if (scope.length > 400 || /[@\p{C}]/u.test(scope)
      || (resets_at !== null && !validInstant(resets_at))) return
    meters.push({ scope, remaining_percent, resets_at })
  }
  return { checked_at, account_ref, revision, meters }
}

export function readSubscriptionCache() {
  const selections: SchemaHostSubscriptionsOut['selections'] = {}
  const readings: HomeSubscriptions['readings'] = {}
  const previousAt: Record<string, string> = {}
  let checked_at: string | null = null
  try {
    const raw = window.localStorage.getItem(key)
    const saved = raw && raw.length <= maxLength ? JSON.parse(raw) : null
    if (saved?.version === 1) {
      for (const host of hosts) {
        const item = saved.hosts?.[host]
        const value = measurement(item?.checked_at, item, item?.meters)
        if (!value) continue
        selections[host] = { account_ref: value.account_ref, revision: value.revision }
        readings[host] = { plan: null, meters: value.meters }
        previousAt[host] = value.checked_at
        if (!checked_at || Date.parse(value.checked_at) > Date.parse(checked_at)) checked_at = value.checked_at
      }
    }
  } catch { /* Missing or unreadable local storage is a cold start. */ }
  return { selections, readings, checked_at, ...(checked_at && { previousAt }) }
}

export function clearSubscriptionCache() {
  try { window.localStorage.removeItem(key) } catch { /* Storage may be disabled. */ }
}

export function saveSubscriptionCache(state: HomeSubscriptions, selections: SchemaHostSubscriptionsOut['selections']) {
  const saved: Record<string, Measurement> = {}
  for (const host of hosts) {
    const value = measurement(state.previousAt?.[host] ?? state.checked_at, selections[host], state.readings[host]?.meters)
    if (value) saved[host] = value
  }
  if (!Object.keys(saved).length) return clearSubscriptionCache()
  try {
    const raw = JSON.stringify({ version: 1, hosts: saved })
    if (raw.length > maxLength) return clearSubscriptionCache()
    window.localStorage.setItem(key, raw)
  } catch {
    // A full store must not leave a superseded account available on restart.
    clearSubscriptionCache()
  }
}
