<script setup lang="ts">
import { computed, ref } from 'vue'
import ProviderMark from '@/components/domain/ProviderMark.vue'
import { UiBadge, UiButton, UiIcon } from '@/components/ui'
import { pluginSectionIcon } from '@/lib/stackos/nav'
import { formatAuthType } from '@/lib/stackos/providerPresentation'
import { isProjectPluginEnabled } from '@/lib/stackos/pluginPage'
import CatalogInspector from './CatalogInspector.vue'
import IntegrationAvailability from './IntegrationAvailability.vue'
import { pluginEnablement, pluginHref, type PluginDirectoryItem, type ProviderDirectoryItem, type CatalogVisit } from './viewModel'

const props = defineProps<{
  projectId: number
  services: boolean
  plugins: PluginDirectoryItem[]
  providers: ProviderDirectoryItem[]
  connectionsHref: string
  checking: boolean
  availabilityError: boolean
  readAt: Date | null
}>()
const emit = defineEmits<{
  showServices: [slug: string, trigger: string, scroll: number]
  retry: []
  open: [event: MouseEvent, href: string]
}>()
const viewport = ref<HTMLElement>()
const inspector = ref<InstanceType<typeof CatalogInspector>>()
const picked = ref<{ slug: string; id: number; enabled: boolean; trigger: string; key?: string; drawer?: number }>()
const plugin = computed(() => props.plugins.find(row => row.plugin.slug === picked.value?.slug && row.plugin.id === picked.value.id
  && isProjectPluginEnabled(row.plugin) === picked.value.enabled))
const related = computed(() => props.providers.filter(row => row.plugin.slug === picked.value?.slug))
const provider = computed(() => related.value.find(row => row.provider.key === picked.value?.key))
const pluginRows = computed(() => props.plugins.map(item => ({
  ...item,
  status: pluginEnablement(item.plugin),
  href: pluginHref(props.projectId, item.plugin),
  repair: item.integrations.some(entry => entry.state === 'repair_required'),
})))

function choose(item: PluginDirectoryItem['plugin'], trigger: string, key?: string) {
  picked.value = { slug: item.slug, id: item.id, enabled: isProjectPluginEnabled(item), trigger, key }
}
function inspect(item: ProviderDirectoryItem) {
  choose(item.plugin, 'service', item.provider.key)
}
function showServices(slug: string) {
  const trigger = picked.value?.trigger ?? 'services'
  picked.value = undefined
  emit('showServices', slug, trigger, viewport.value?.scrollTop ?? 0)
}
function resetScroll() {
  if (viewport.value) viewport.value.scrollTop = 0
}
function opener(slug: string, trigger: string) {
  return [...viewport.value?.querySelectorAll<HTMLElement>('[data-trigger]') ?? []]
    .find(node => node.dataset.slug === slug && node.dataset.trigger === trigger)
}
function capture(slug: string) {
  if (!viewport.value || props.services) return
  const trigger = picked.value?.slug === slug ? picked.value.trigger : 'open'
  const target = opener(slug, trigger)
  if (!target) return
  return { trigger, scroll: viewport.value.scrollTop, top: target.getBoundingClientRect().top, drawer: inspector.value?.scroll() }
}
function restore(context: Pick<CatalogVisit, 'slug' | 'scroll' | 'trigger'> | CatalogVisit) {
  const list = viewport.value
  if (!list) return
  list.scrollTop = context.scroll
  const target = opener(context.slug, context.trigger)
  ;(target ?? list).focus({ preventScroll: true })
  if (!target || !('pluginId' in context)) return
  const delta = target.getBoundingClientRect().top - context.top
  if (delta) window.scrollBy({ top: delta, behavior: 'instant' })
  if (context.trigger !== 'open') {
    picked.value = { slug: context.slug, id: context.pluginId, enabled: true, trigger: context.trigger, drawer: context.drawer }
  }
}
defineExpose({ capture, restore, resetScroll })
</script>

<template>
  <div
    ref="viewport"
    class="catalog focus-ring"
    tabindex="0"
    role="region"
    :aria-label="services ? 'Service catalog' : 'Plugin catalog'"
  >
    <table v-if="!services">
      <thead>
        <tr>
          <th scope="col">
            Plugin
          </th>
          <th scope="col">
            Status
          </th>
          <th scope="col">
            Services
          </th>
          <th scope="col">
            Actions
          </th>
          <th scope="col">
            <span class="sr-only">Destination</span>
          </th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="{ plugin: item, providers: rows, actions, status, href, repair } in pluginRows"
          :key="item.slug"
        >
          <td class="main">
            <button
              type="button"
              class="identity focus-ring"
              data-trigger="identity"
              :data-slug="item.slug"
              @click="choose(item, 'identity')"
            >
              <span class="plugin-icon"><UiIcon
                :name="pluginSectionIcon(item.slug)"
                class="size-5"
              /></span>
              <span>
                <strong>{{ item.name }}</strong>
                <small :title="item.description">{{ item.description }}</small>
              </span>
            </button>
          </td>
          <td class="status">
            <UiBadge
              :tone="status.tone"
              :dot="status.dot"
            >
              {{ status.label }}
            </UiBadge>
          </td>
          <td class="services">
            <button
              v-if="rows.length"
              type="button"
              class="service-stack focus-ring"
              :aria-label="`View ${rows.length} ${rows.length === 1 ? 'service' : 'services'} for ${item.name}`"
              data-trigger="services"
              :data-slug="item.slug"
              @click="showServices(item.slug)"
            >
              <span
                class="logos"
                aria-hidden="true"
              >
                <ProviderMark
                  v-for="row in rows.slice(0, 3)"
                  :key="row.key"
                  :name="row.name"
                  :provider-key="row.key"
                  :plugin-slug="item.slug"
                  size="xs"
                >
                  <template #fallback>
                    <UiIcon
                      name="cube"
                      class="size-4"
                      aria-hidden="true"
                    />
                  </template>
                </ProviderMark>
              </span>
              <span>{{ rows.length }} {{ rows.length === 1 ? 'service' : 'services' }}</span>
            </button>
            <span
              v-else
              class="text-fg-muted"
            >{{ isProjectPluginEnabled(item) ? 'None required' : 'Unavailable' }}</span>
            <a
              v-if="repair"
              :href="connectionsHref"
              class="repair focus-ring"
            >
              <UiIcon
                name="alert-triangle"
                class="size-4"
              /> Account repair required
            </a>
          </td>
          <td class="count">
            {{ actions.length }}<span> {{ actions.length === 1 ? 'action' : 'actions' }}</span>
          </td>
          <td class="routes">
            <div class="route-group">
              <UiButton
                v-if="href"
                size="sm"
                icon-right="arrow-up-right"
                :href="href"
                data-trigger="open"
                :data-slug="item.slug"
                @click="emit('open', $event, href)"
              >
                {{ item.slug === 'finance' ? 'Open Finance' : 'Open' }}
                <span
                  v-if="item.slug !== 'finance'"
                  class="sr-only"
                > {{ item.name }}</span>
              </UiButton>
              <UiButton
                icon-only
                icon-left="chevron-right"
                :aria-label="'Details for ' + item.name"
                data-trigger="details"
                :data-slug="item.slug"
                @click="choose(item, 'details')"
              />
            </div>
          </td>
        </tr>
      </tbody>
    </table>
    <table v-else>
      <thead>
        <tr>
          <th scope="col">
            Service
          </th>
          <th scope="col">
            Authentication
          </th>
          <th scope="col">
            Availability
          </th>
          <th scope="col">
            Actions
          </th>
          <th scope="col">
            <span class="sr-only">Details</span>
          </th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="item in providers"
          :key="item.provider.id"
          @click="inspect(item)"
        >
          <td class="main">
            <button
              type="button"
              class="identity focus-ring"
              @click.stop="inspect(item)"
            >
              <span class="plugin-icon">
                <ProviderMark
                  :name="item.provider.name"
                  :provider-key="item.provider.key"
                  :plugin-slug="item.plugin.slug"
                  size="sm"
                />
              </span>
              <span><strong>{{ item.provider.name }}</strong><small>{{ item.plugin.name }}</small></span>
            </button>
          </td>
          <td class="services">
            {{ formatAuthType(item.provider.auth_type) }}
          </td>
          <td class="status">
            <IntegrationAvailability
              compact
              :availability="item.availability"
              :loading="checking"
              :connections-href="connectionsHref"
            />
          </td>
          <td class="count">
            {{ item.actions.length }}<span> {{ item.actions.length === 1 ? 'action' : 'actions' }}</span>
          </td>
          <td class="routes">
            <UiButton
              icon-only
              icon-left="chevron-right"
              :aria-label="'Inspect ' + item.provider.name"
              @click.stop="inspect(item)"
            />
          </td>
        </tr>
      </tbody>
    </table>
  </div>
  <CatalogInspector
    v-if="picked && plugin && (!picked.key || provider)"
    ref="inspector"
    :restore-scroll="picked.drawer"
    :item="plugin"
    :provider="provider"
    :providers="related"
    :project-id="projectId"
    :connections-href="connectionsHref"
    :checking="checking"
    :availability-error="availabilityError"
    :read-at="readAt"
    @vue:before-unmount="picked = undefined"
    @open="(event, href) => emit('open', event, href)"
    @close="picked = undefined"
    @show-services="showServices(plugin.plugin.slug)"
    @retry="emit('retry')"
  />
</template>

<style scoped>
.catalog { max-height: clamp(370px, calc(100dvh - 388px), 825px); overflow: auto; overscroll-behavior: contain; scroll-padding-block-start: 42px; }
.catalog:focus-visible { outline-offset: -2px; }
table { width: 100%; text-align: left; border-collapse: collapse; }
td, th { padding: 11px 18px; border-bottom: 1px solid var(--line); vertical-align: middle; overflow-wrap: anywhere; }
th { position: sticky; top: 0; z-index: 1; background: var(--soft); color: var(--muted); font-size: 12px; font-weight: 500; }
tr:last-child td { border-bottom: 0; }
tbody tr:hover { background: var(--hover); }
td.main { width: 42%; }
.identity, .service-stack, .repair { display: flex; gap: 12px; align-items: center; text-align: left; cursor: pointer; border-radius: 6px; }
.identity { width: 100%; min-height: 41px; overflow-wrap: anywhere; }
.identity:hover strong, .service-stack:hover { text-decoration: underline; text-underline-offset: 3px; }
.identity strong { font-size: 14px; font-weight: 575; }
.identity small { margin-top: 3px; line-height: 1.4; font-size: 13px; color: var(--muted); display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; }
.plugin-icon { width: 35px; height: 35px; border-radius: 50%; flex: none; display: grid; place-items: center; background: var(--soft); }
.logos { display: flex; align-items: center; gap: 3px; }
.services, .count { font-size: 13px; }
.service-stack { font-size: 12px; min-height: 32px; gap: 10px; white-space: nowrap; }
.repair { color: var(--red); font-weight: 490; font-size: 12px; gap: 5px; min-height: 26px; }
.count { font-variant-numeric: tabular-nums; }
.count span { display: none; }
.route-group { display: flex; align-items: center; gap: 4px; justify-content: flex-end; white-space: nowrap; }
.routes { text-align: right; }
.status :deep(.ui-badge) { white-space: normal; }
@container (max-width: 1000px) {
  td, th { padding-inline: 11px; }
  .logos { display: none; }
  td.main { width: 37%; }
}
@container (max-width: 785px) {
  .catalog { max-height: min(65dvh, 640px); scroll-padding-block-start: 0; }
  table, tbody { display: block; }
  thead { position: absolute; width: 1px; height: 1px; clip-path: inset(50%); overflow: hidden; }
  tbody tr { display: flex; flex-wrap: wrap; gap: 6px 13px; padding: 14px 17px; align-items: center; border-top: 1px solid var(--line); }
  td, td.main { display: block; padding: 0; border: 0; max-width: 100%; }
  td.main { width: 100%; }
  .status { order: 1; }
  .count { order: 2; }
  .count span { display: inline; }
  .services { order: 3; }
  .routes { order: 4; margin-left: auto; }
  .count, .services { font-size: 12px; color: var(--muted); }
}
</style>
