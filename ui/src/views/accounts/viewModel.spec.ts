import { describe, expect, it } from 'vitest'
import type { SchemaAuthProviderOut } from '@/api'
import { authConnection, authProvider } from '../connections/connectionsViewTestSupport'
import type { AccountRow } from './useAccountCredentials'
import { accountGroups, accountOptions, categoryOptions, currentOption, filterAccounts } from './viewModel'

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
  const options = accountOptions(groups, [], id => 'Project ' + id)

  it('keeps the initially flagged service first when testing clears the last warning', () => {
    expect(groups.map(group => group.providerKey)).toEqual(['linear', 'firecrawl'])
    expect(groups[0]?.connections.map(account => account.display_name)).toEqual(['Home', 'Team'])
    expect(categoryOptions([...providers.values()])[0]?.value).toBe('')
    const retained = filterAccounts(groups, '', '', 'attention', 'Team', options)
    expect(retained.flatMap(group => group.connections)).toEqual([rows[1]])
    expect(filterAccounts(groups, '', '', 'attention', null, options)).toEqual([])
  })

  it('matches only the account with the requested usage and respects attachment filters', () => {
    const used = new Map(options)
    used.set('Research', { ...used.get('Research')!, searchText: 'Website' })
    expect(filterAccounts(groups, ' webSite ', '', '', null, used)[0]?.connections).toEqual([rows[0]])
    expect(filterAccounts(groups, 'Website', '', 'unattached', null, used)).toHaveLength(0)
  })

  it.each([
    ['Telegram - @Studio', '@studio', ''],
    ['Telegram (@studio)', '@studio', ''],
    ['Telegram - @studio_bot', '@studio', '@studio'],
    ['person@studio', '@studio', '@studio'],
    ['Studio 1234', '123', '123'],
  ])('only omits a complete repeated identity in %s', (name, identity, shown) => {
    const item = { ...row('linear', name), account: { display_name: identity } }
    const choice = accountOptions(accountGroups([item], providers, new Set()), [], String).get(item.id)!
    expect(choice.identity).toBe(shown)
    expect(choice.details).toBe(shown ? 'API key · ' + shown : 'API key')
    expect(choice.searchText).toContain('Connected · Untested')
  })

  it('keeps duplicate labels aligned with account IDs across read order, filtering and fallback', () => {
    const a = { ...row('linear', 'first'), credential_id: 42, display_name: 'Studio' }
    const b = { ...row('linear', 'second'), credential_id: 21, display_name: 'Studio', setup_required: true }
    const all = (accounts: AccountRow[]) =>
      accountOptions(accountGroups(accounts, providers, new Set()), [], id => 'Project ' + id)
    const initial = all([a, b])
    expect(initial.get(a.id)?.label).toBe('Studio · 2')
    expect(initial.get(b.id)?.label).toBe('Studio · 1')
    expect(initial.get(a.id)?.details).toBe('API key · Connected')
    expect(initial.get(b.id)?.details).toBe('API key · Setup needed')
    expect(all([b, a]).get(a.id)?.label).toBe('Studio · 2')
    const matches = [...initial.values()]
    expect(currentOption(matches)?.row).toBe(b)
    expect(currentOption(matches, a.id)?.row).toBe(a)
    expect(currentOption(matches.filter(item => item.value !== a.id), a.id)?.row).toBe(b)
  })
})
