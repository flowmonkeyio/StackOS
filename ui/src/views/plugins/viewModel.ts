import type {
  SchemaActionListItemOut,
  SchemaCapabilityOut,
  SchemaPluginOut,
  SchemaProviderOut,
  SchemaIntegrationListItemOut,
} from '@/api'

import { resolveStatus } from '@/design/status'
import { domainPage, isProjectPluginEnabled } from '@/lib/stackos/pluginPage'
import { domainLocation } from '../plugin-domain/viewModel'

export function pluginEnablement(plugin: SchemaPluginOut) {
  return resolveStatus('plugin', isProjectPluginEnabled(plugin) ? 'enabled' : plugin.enabled_for_project === false ? 'disabled' : 'setup_required')
}
export function pluginHref(projectId: number, plugin: SchemaPluginOut) {
  if (plugin.slug === 'finance') return `/projects/${projectId}/finance`
  return isProjectPluginEnabled(plugin) && domainPage(plugin).sections.length ? domainLocation(projectId, plugin.slug) : undefined
}

/** The fields this view consumes from the canonical integration.list operation. */
export type IntegrationAvailability = Pick<SchemaIntegrationListItemOut,
  'plugin_slug' | 'provider_key' | 'state' | 'total_action_count'
  | 'executable_action_count' | 'hidden_action_count'>
  & Partial<Pick<SchemaIntegrationListItemOut, 'next_action'>>

export interface PluginDirectoryItem {
  plugin: SchemaPluginOut
  providers: SchemaProviderOut[]
  actions: SchemaActionListItemOut[]
  capabilities: SchemaCapabilityOut[]
  searchText: string
  integrations: IntegrationAvailability[]
}

export interface ProviderDirectoryItem {
  provider: SchemaProviderOut
  plugin: SchemaPluginOut
  actions: SchemaActionListItemOut[]
  capabilityNames: string[]
  searchText: string
  availability?: IntegrationAvailability
}

export type CatalogSort = 'name' | 'actions'

export type CatalogVisit = {
  projectId: number
  pluginId: number
  scopeId: string
  path: string
  href: string
  slug: string
  search: string
  sort: CatalogSort
  only: boolean
  trigger: string
  scroll: number
  top: number
  drawer?: number
}

export function catalogVisit(value: unknown, projectId: number, slug?: string) {
  const visit = value as CatalogVisit | undefined
  if (!visit || visit.projectId !== projectId || typeof visit.slug !== 'string' || !visit.slug || (slug && visit.slug !== slug)
    || typeof visit.scopeId !== 'string' || !visit.scopeId
    || !Number.isSafeInteger(visit.pluginId) || visit.href !== domainLocation(projectId, visit.slug) || typeof visit.path !== 'string'
    || visit.path.split(/[?#]/)[0] !== `/projects/${projectId}/plugins`
    || !['open', 'identity', 'details'].includes(visit.trigger)
    || typeof visit.search !== 'string' || !['name', 'actions'].includes(visit.sort) || typeof visit.only !== 'boolean'
    || !Number.isFinite(visit.scroll) || !Number.isFinite(visit.top)
    || (visit.trigger !== 'open' && !Number.isFinite(visit.drawer))) return
  return visit
}

export function buildPluginDirectory(
  plugins: SchemaPluginOut[],
  providers: SchemaProviderOut[],
  actions: SchemaActionListItemOut[],
  capabilities: SchemaCapabilityOut[],
  integrations: IntegrationAvailability[] = [],
): PluginDirectoryItem[] {
  return plugins.map((plugin) => {
    const pluginProviders = providers.filter((provider) => provider.plugin_slug === plugin.slug)
    const pluginActions = actions.filter((action) => action.plugin_slug === plugin.slug)
    const pluginCapabilities = capabilities.filter(
      (capability) => capability.plugin_slug === plugin.slug,
    )
    return {
      plugin,
      providers: pluginProviders,
      actions: pluginActions,
      capabilities: pluginCapabilities,
      integrations: integrations.filter((integration) => integration.plugin_slug === plugin.slug),
      searchText: searchableText([
        plugin.name,
        plugin.slug,
        plugin.description,
        ...pluginProviders.flatMap((provider) => [
          provider.name,
          provider.key,
          provider.description,
          provider.auth_type,
        ]),
        ...pluginActions.flatMap((action) => [
          action.name,
          action.key,
          action.description,
          action.operation,
        ]),
        ...pluginCapabilities.flatMap((capability) => [
          capability.name,
          capability.key,
          capability.description,
        ]),
      ]),
    }
  })
}

export function buildProviderDirectory(
  pluginItems: PluginDirectoryItem[],
): ProviderDirectoryItem[] {
  return pluginItems.flatMap((item) =>
    item.providers.map((provider) => {
      const providerActions = item.actions.filter(
        (action) => action.provider_key === provider.key,
      )
      const capabilityKeys = new Set(
        providerActions.map((action) => action.capability_key).filter(Boolean),
      )
      const capabilityNames = item.capabilities
        .filter((capability) => capabilityKeys.has(capability.key))
        .map((capability) => capability.name)
        .sort((left, right) => left.localeCompare(right))
      return {
        provider,
        plugin: item.plugin,
        actions: providerActions,
        capabilityNames,
        availability: item.integrations.find((integration) =>
          integration.plugin_slug === provider.plugin_slug && integration.provider_key === provider.key,
        ),
        searchText: searchableText([
          provider.name,
          provider.key,
          provider.description,
          provider.auth_type,
          item.plugin.name,
          item.plugin.slug,
          ...providerActions.flatMap((action) => [
            action.name,
            action.key,
            action.description,
            action.operation,
          ]),
          ...capabilityNames,
        ]),
      }
    }),
  )
}

export function filterAndSortPlugins(
  items: PluginDirectoryItem[],
  query: string,
  sort: CatalogSort,
): PluginDirectoryItem[] {
  const normalized = normalizeQuery(query)
  const filtered = items.filter((item) => !normalized || item.searchText.includes(normalized))
  return [...filtered].sort((left, right) =>
    compareCatalogItems(
      left.plugin.name,
      left.actions.length,
      right.plugin.name,
      right.actions.length,
      sort,
    ),
  )
}

export function filterAndSortProviders(
  items: ProviderDirectoryItem[],
  query: string,
  sort: CatalogSort,
): ProviderDirectoryItem[] {
  const normalized = normalizeQuery(query)
  const filtered = items.filter((item) => !normalized || item.searchText.includes(normalized))
  return [...filtered].sort((left, right) =>
    compareCatalogItems(
      left.provider.name,
      left.actions.length,
      right.provider.name,
      right.actions.length,
      sort,
    ),
  )
}

function compareCatalogItems(
  leftName: string,
  leftActionCount: number,
  rightName: string,
  rightActionCount: number,
  sort: CatalogSort,
): number {
  if (sort === 'actions' && leftActionCount !== rightActionCount) {
    return rightActionCount - leftActionCount
  }
  return leftName.localeCompare(rightName)
}

function searchableText(values: Array<string | null | undefined>): string {
  return values.filter(Boolean).join(' ').toLowerCase()
}

function normalizeQuery(value: string): string {
  return value.trim().toLowerCase()
}
