import { describe, expect, it } from 'vitest'
import type { SchemaAuthProviderOut } from '@/api'
import { authConnection, authProvider } from '../connections/connectionsViewTestSupport'
import type { AccountRow } from './useAccountCredentials'
import { accountGroups, categoryOptions, filterAccounts } from './viewModel'

function row(key: string, label: string): AccountRow {
  return {
    ...authConnection({ providerKey: key, credentialRef: label, label, revokedAt: null }),
    id: label,
  } as AccountRow
}

describe('Account inventory', () => {
  const providers = new Map(['firecrawl', 'linear'].map(key => [
    key, authProvider(key, key, 'api-key') as SchemaAuthProviderOut,
  ]))
  const rows = [row('firecrawl', 'Research'), row('linear', 'Team'), row('linear', 'Home')]
  const groups = accountGroups(rows, providers, new Set(['linear']))

  it('keeps the initially flagged service first when testing clears the last warning', () => {
    expect(groups.map(group => group.providerKey)).toEqual(['linear', 'firecrawl'])
    expect(groups[0]?.connections.map(account => account.display_name)).toEqual(['Home', 'Team'])
    expect(categoryOptions([...providers.values()])[0]?.value).toBe('')
    const retained = filterAccounts(groups, '', '', 'attention', 'Team', () => [])
    expect(retained.flatMap(group => group.connections)).toEqual([rows[1]])
    expect(filterAccounts(groups, '', '', 'attention', null, () => [])).toEqual([])
  })

  it('matches only the account with the requested usage and respects attachment filters', () => {
    const terms = (account: AccountRow) => account.id === 'Research' ? ['Website'] : []
    expect(filterAccounts(groups, ' webSite ', '', '', null, terms)[0]?.connections).toEqual([rows[0]])
    expect(filterAccounts(groups, 'Website', '', 'unattached', null, terms)).toHaveLength(0)
  })
})
