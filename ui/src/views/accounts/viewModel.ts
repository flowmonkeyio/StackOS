import type { SchemaAuthProviderOut } from '@/api'
import {
  accountLabel,
  accountRowNeedsAttention,
  providerGroupLabel,
  providerLabel,
  serviceName,
} from '../connections/formatters'
import type { ServiceGroup } from '../connections/types'
import type { AccountRow } from './useAccountCredentials'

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

export function filterAccounts(
  groups: ServiceGroup[],
  search: string,
  category: string,
  status: string,
  keepVisible: string | null,
  additionalTerms: (row: AccountRow) => string[],
): ServiceGroup[] {
  const term = search.trim().toLocaleLowerCase()
  return groups.map(group => {
    const label = group.provider ? providerGroupLabel(group.provider) : 'Other'
    const connections = group.connections.filter(account => {
      if (account.credential_ref === keepVisible) return true
      if (category && category !== label) return false
      if (status === 'attention' && !accountRowNeedsAttention(account)) return false
      if (status === 'untested' && account.last_test) return false
      if (status === 'unattached' && account.project_ids.length) return false
      return !term || [
        group.provider?.name ?? providerLabel(group.providerKey), group.provider?.description,
        label, account.display_name, accountLabel(account), account.credential_ref, ...additionalTerms(account),
      ].join(' ').toLocaleLowerCase().includes(term)
    })
    return { ...group, connections }
  }).filter(group => group.connections.length)
}
