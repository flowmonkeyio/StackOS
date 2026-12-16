import type { SchemaAuthProviderOut } from '@/api'
import { resolveStatus } from '@/design/status'
import { parseStackOsDate } from '@/lib/stackos/time'
import {
  accountLabel,
  accountRowNeedsAttention,
  connectionStatusKey,
  credentialVerificationMessage,
  formatAuthType,
  methodLabel,
  providerGroupLabel,
  providerLabel,
  serviceName,
} from '../connections/formatters'
import type { MessageMap, ServiceGroup } from '../connections/types'
import type { AccountRow, CommunicationAccountUse } from './useAccountCredentials'

export type AccountTest = {
  confirmed?: { ok: boolean; checked: string; detail: string; identity?: string }
  interruption?: { checked: string; detail: string }
}

// An inventory read can lag the test response. Only a newer server verdict
// supersedes an interruption. Its local display time is not evidence of order.
export function latestAccountTest(row: AccountRow, retained: AccountTest = {}): AccountTest {
  const result = row.last_test
  if (!result) return retained
  const checked = row.last_tested_at ?? result.checked_at
  if (retained.confirmed && !(parseStackOsDate(checked) > parseStackOsDate(retained.confirmed.checked))) return retained
  return { confirmed: { ok: result.ok, checked, detail: credentialVerificationMessage(result) } }
}

export function accountCheck(row: AccountRow, message?: MessageMap[string], retained?: AccountTest) {
  const { confirmed, interruption } = latestAccountTest(row, retained)
  const detail = interruption?.detail ?? confirmed?.detail ?? ''
  return {
    confirmed, detail, ok: interruption ? null : confirmed?.ok,
    checked: interruption?.checked ?? confirmed?.checked ?? row.last_tested_at,
    identity: interruption ? undefined : confirmed?.identity,
    notice: message?.text !== detail ? message : undefined,
  }
}

export function accountGroups(
  accounts: AccountRow[],
  providers: Map<string, SchemaAuthProviderOut>,
  attention: Set<string>,
): ServiceGroup[] {
  const groups = new Map<string, ServiceGroup>()
  for (const row of accounts) {
    const key = row.provider_key
    const group = groups.get(key) ?? {
      providerKey: key,
      provider: providers.get(key) ?? null,
      connections: [] as AccountRow[],
    }
    group.connections.push(row)
    groups.set(key, group)
  }
  for (const group of groups.values()) {
    group.connections.sort((a, b) => a.display_name.localeCompare(b.display_name))
  }
  // Keep position after a test, including one that clears the last warning.
  return [...groups.values()].sort((a, b) =>
    Number(attention.has(b.providerKey)) - Number(attention.has(a.providerKey)) ||
    serviceName(a).localeCompare(serviceName(b)))
}

export function categoryOptions(providers: SchemaAuthProviderOut[]) {
  const names = new Set(providers.map(providerGroupLabel))
  return [
    { value: '', label: 'All categories' },
    ...[...names].sort().map(label => ({ value: label, label })),
  ]
}

export type AccountOption = {
  row: AccountRow
  label: string
  value: string
  method: string
  icon: 'chip' | 'user' | 'key'
  identity: string
  details: string
  spokenState: string
  needsAttention: boolean
  check: ReturnType<typeof accountCheck>
  untested: boolean
  searchText: string
  projects: { id: number; name: string }[]
  uses: CommunicationAccountUse[]
}

function distinctIdentity(row: AccountRow) {
  const identity = accountLabel(row).trim()
  const name = row.display_name.trim()
  if (identity === name) return ''
  // Match a whole handle, never a prefix of another handle or part of an email.
  if (identity.startsWith('@') && name.toLowerCase().split(/[\s(),;:·|]+/).includes(identity.toLowerCase())) return ''
  return identity
}

// Assign duplicate names a stable local number across filtering and reordering.
// Opaque IDs stay internal. Only the display identity reaches the card or menu.
export function accountOptions(
  groups: ServiceGroup[],
  usages: CommunicationAccountUse[],
  projectName: (id: number) => string,
  messages: MessageMap = {},
  tests: Record<string, AccountTest> = {},
): Map<string, AccountOption> {
  const profiles = new Map<string, CommunicationAccountUse[]>()
  for (const use of usages) {
    if (!use.credential_ref) continue
    const items = profiles.get(use.credential_ref) ?? []
    items.push(use)
    profiles.set(use.credential_ref, items)
  }
  const options = new Map<string, AccountOption>()
  for (const group of groups) {
    const names = new Map<string, AccountRow[]>()
    for (const row of group.connections) {
      const key = row.display_name.trim().toLocaleLowerCase()
      const matches = names.get(key) ?? []
      matches.push(row)
      names.set(key, matches)
    }
    for (const matches of names.values()) {
      matches.sort((a, b) => a.credential_id - b.credential_id || a.id.localeCompare(b.id))
      const differentStatuses = new Set(matches.map(connectionStatusKey)).size > 1
      const checks = matches.map(row => accountCheck(row, messages[row.id], tests[row.id]))
      const differentResults = new Set(checks.map(check => check.ok)).size > 1
      matches.forEach((row, index) => {
        const check = checks[index]!
        const label = matches.length > 1 ? row.display_name + ' · ' + (index + 1) : row.display_name
        const method = group.provider ? methodLabel(group.provider, row.auth_method_key) : formatAuthType(row.auth_type)
        const kind = group.provider?.auth_methods?.find(item => item.key === row.auth_method_key)?.config?.account_kind
        const icon = kind === 'bot' ? 'chip' : kind === 'user' ? 'user' : 'key'
        const identity = distinctIdentity(row)
        const projects = row.project_ids.map(id => ({ id, name: projectName(id) }))
        const uses = profiles.get(row.id) ?? []
        // A network error is not evidence that the credential is invalid.
        const lastTest = check.confirmed
        const needsAttention = accountRowNeedsAttention({ ...row, last_test: lastTest }) ||
          uses.some(item => item.attention_required || item.profile_enabled && item.binding_state !== 'ready')
        const statusKey = connectionStatusKey(row)
        const status = resolveStatus('connection', statusKey).label
        const result = check.ok === null ? 'Test error' : check.ok === undefined ? 'Untested' : check.ok ? 'Test passed' : 'Test failed'
        // The card shows both states. Repeat only exceptions or differences between namesakes.
        const showStatus = differentStatuses || statusKey !== 'connected'
        const showResult = differentResults || check.ok === false || check.ok === null
        const showMethod = !row.display_name.split(/\s+[-–—·|]\s+/).includes(method) && method !== identity
        const details = [showMethod && method, identity, showStatus && status, showResult && result].filter(Boolean).join(' · ')
        const spokenState = [!showStatus && status, !showResult && result].filter(Boolean).join(' · ')
        const searchText = [
          [identity, method, status, result].filter(Boolean).join(' · '), needsAttention && 'Needs attention',
          ...projects.map(project => project.name), ...uses.map(item => item.profile_display_name),
        ].filter(Boolean).join(' ')
        options.set(row.id, {
          row, label, value: row.id, method, icon, identity, details, spokenState, needsAttention,
          searchText, projects, uses, check, untested: !lastTest,
        })
      })
    }
  }
  return options
}

export function currentOption(matches: AccountOption[], preferred?: string | null) {
  return matches.find(option => option.value === preferred) ??
    matches.find(option => option.needsAttention) ?? matches[0]
}

export function filterAccounts(
  groups: ServiceGroup[],
  search: string,
  category: string,
  status: string,
  keepVisible: string | null,
  options: ReadonlyMap<string, AccountOption>,
): ServiceGroup[] {
  const term = search.trim().toLocaleLowerCase()
  return groups.map(group => {
    const label = group.provider ? providerGroupLabel(group.provider) : 'Other'
    const connections = group.connections.filter(account => {
      if (account.credential_ref === keepVisible) return true
      if (category && category !== label) return false
      const option = options.get(account.id)
      if (!option || (status === 'attention' && !option.needsAttention)) return false
      if (status === 'untested' && !option.untested) return false
      if (status === 'unattached' && account.project_ids.length) return false
      // Keep full pasted references and exact duplicate labels searchable,
      // without leaking unrelated records through an opaque ID fragment.
      if (!term || account.credential_ref.toLocaleLowerCase() === term || option.label.toLocaleLowerCase() === term) return true
      return [
        group.provider?.name ?? providerLabel(group.providerKey), group.provider?.description,
        label, account.display_name, option.searchText,
      ].join(' ').toLocaleLowerCase().includes(term)
    })
    return { ...group, connections }
  }).filter(group => group.connections.length)
}
