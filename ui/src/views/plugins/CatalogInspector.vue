<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import ProviderMark from '@/components/domain/ProviderMark.vue'
import { UiBadge, UiButton, UiCallout, UiDescriptionList, UiIcon, UiSidePanel } from '@/components/ui'
import { formatAuthType } from '@/lib/stackos/providerPresentation'
import { isProjectPluginEnabled } from '@/lib/stackos/pluginPage'
import IntegrationAvailability from './IntegrationAvailability.vue'
import { pluginEnablement, pluginHref, type PluginDirectoryItem, type ProviderDirectoryItem } from './viewModel'

const props = defineProps<{
  projectId: number
  item: PluginDirectoryItem
  providers: ProviderDirectoryItem[]
  provider?: ProviderDirectoryItem
  checking: boolean
  availabilityError: boolean
  readAt: Date | null
  connectionsHref: string
  restoreScroll?: number
}>()
const emit = defineEmits<{ close: []; showServices: []; retry: []; open: [event: MouseEvent, href: string] }>()
const panel = ref<InstanceType<typeof UiSidePanel>>()
defineExpose({ scroll: () => panel.value?.body?.scrollTop ?? 0 })
onMounted(() => {
  if (props.restoreScroll != null && panel.value?.body) panel.value.body.scrollTop = props.restoreScroll
})
const plugin = computed(() => props.item.plugin)
const status = computed(() => pluginEnablement(plugin.value))
const href = computed(() => pluginHref(props.projectId, plugin.value))
const nested = ref('')
const service = computed(() => props.provider ?? props.providers.find(row => row.provider.key === nested.value))
const subtitle = computed(() => service.value
  ? `${plugin.value.name} · ${formatAuthType(service.value.provider.auth_type)}`
  : `${plugin.value.source === 'builtin' ? 'Built-in' : plugin.value.source} · v${plugin.value.version}`)
const back = ref<HTMLElement>()
let scroll = 0

async function inspect(key: string) {
  scroll = panel.value?.body?.scrollTop ?? 0
  nested.value = key
  await nextTick()
  if (panel.value?.body) panel.value.body.scrollTop = 0
  back.value?.querySelector('button')?.focus({ preventScroll: true })
}
async function returnToPlugin() {
  const key = nested.value
  nested.value = ''
  await nextTick()
  const body = panel.value?.body
  if (!body) return
  body.scrollTop = scroll
  const target = [...body.querySelectorAll<HTMLButtonElement>('[data-service]')].find(node => node.dataset.service === key)
  target?.focus({ preventScroll: true })
}
</script>

<template>
  <UiSidePanel
    ref="panel"
    :model-value="true"
    :title="service?.provider.name ?? plugin.name"
    :description="subtitle"
    :back="nested ? returnToPlugin : undefined"
    @close="emit('close')"
  >
    <div class="grid gap-5 text-base [overflow-wrap:anywhere]">
      <div
        v-if="nested"
        ref="back"
      >
        <UiButton
          icon-left="chevron-left"
          variant="link"
          @click="returnToPlugin"
        >
          Back to {{ plugin.name }}
        </UiButton>
      </div>
      <UiCallout
        v-if="availabilityError"
        tone="warning"
      >
        Availability unavailable. <span v-if="readAt">Showing results from {{ readAt.toLocaleString() }}.</span>
        <UiButton
          size="sm"
          :loading="checking"
          @click="emit('retry')"
        >
          Retry availability
        </UiButton>
      </UiCallout>
      <p
        v-else-if="checking"
        role="status"
        class="text-fg-muted"
      >
        Checking availability…
      </p>

      <template v-if="service">
        <div class="flex gap-3 items-center">
          <ProviderMark
            :name="service.provider.name"
            :provider-key="service.provider.key"
            :plugin-slug="plugin.slug"
          />
          <p>{{ service.provider.description || `Service supplied by ${plugin.name}.` }}</p>
        </div>
        <UiDescriptionList
          :items="[
            { label: 'Plugin', value: plugin.name },
            { label: 'Service key', value: plugin.slug + '.' + service.provider.key, mono: true },
            { label: 'Capabilities', value: service.capabilityNames.join(', ') || 'None declared' },
            { label: 'Catalog actions', value: service.actions.length },
          ]"
        />
        <IntegrationAvailability
          :availability="service.availability"
          :loading="checking"
          :connections-href="connectionsHref"
        />
        <details v-if="service.actions.length">
          <summary class="focus-ring cursor-pointer rounded-sm">
            Catalog actions
          </summary>
          <ul class="mt-2 space-y-3">
            <li
              v-for="action in service.actions"
              :key="action.key"
            >
              <span>{{ action.name }}</span>
              <code class="block text-sm text-fg-muted">{{ action.key }}</code>
            </li>
          </ul>
        </details>
      </template>

      <template v-else>
        <div>
          <UiBadge
            :tone="status.tone"
            :dot="status.dot"
          >
            {{ status.label }}
          </UiBadge>
        </div>
        <p>{{ plugin.description }}</p>
        <UiDescriptionList
          :items="[
            { label: 'Plugin key', value: plugin.slug, mono: true },
            { label: 'Catalog actions', value: item.actions.length },
            { label: 'Capabilities', value: item.capabilities.map(row => row.name).join(', ') || 'None declared' },
          ]"
        />
        <section class="grid gap-2.5">
          <div class="flex flex-wrap justify-between gap-2 items-center">
            <h3 class="t-h3">
              Service availability
            </h3>
            <UiButton
              v-if="providers.length"
              variant="link"
              @click="emit('showServices')"
            >
              View services
            </UiButton>
          </div>
          <p
            v-if="!isProjectPluginEnabled(plugin)"
            class="text-fg-muted"
          >
            {{ plugin.enabled_for_project === false ? 'Services are unavailable while this plugin is disabled.' : 'Services are unavailable until setup is complete.' }}
          </p>
          <p
            v-else-if="!providers.length"
            class="text-fg-muted"
          >
            No services required.
          </p>
          <ul
            v-if="providers.length"
            aria-label="Service availability"
          >
            <li
              v-for="row in providers"
              :key="row.provider.key"
            >
              <button
                class="service-row focus-ring"
                type="button"
                :data-service="row.provider.key"
                @click="inspect(row.provider.key)"
              >
                <ProviderMark
                  :name="row.provider.name"
                  :provider-key="row.provider.key"
                  :plugin-slug="plugin.slug"
                  size="xs"
                />
                <span class="grow basis-24">{{ row.provider.name }}</span>
                <IntegrationAvailability
                  compact
                  :availability="row.availability"
                  :loading="checking"
                  :connections-href="connectionsHref"
                />
                <UiIcon
                  name="chevron-right"
                  class="size-4"
                />
              </button>
            </li>
          </ul>
        </section>
        <div class="flex flex-wrap gap-3">
          <UiButton
            v-if="providers.length"
            variant="link"
            :href="connectionsHref"
          >
            Review connections
          </UiButton>
          <UiButton
            variant="link"
            :href="`/projects/${projectId}/library?tab=saved&plugin=${encodeURIComponent(plugin.slug)}`"
          >
            Saved information
          </UiButton>
          <UiButton
            variant="link"
            :href="`/projects/${projectId}/library?tab=files&plugin=${encodeURIComponent(plugin.slug)}`"
          >
            Files
          </UiButton>
        </div>
      </template>
    </div>
    <template #footer>
      <UiButton
        v-if="nested"
        @click="returnToPlugin"
      >
        Back
      </UiButton>
      <UiButton
        v-else
        @click="emit('close')"
      >
        Close
      </UiButton>
      <UiButton
        v-if="!service && href"
        variant="primary"
        :href="href"
        :data-autofocus="restoreScroll != null ? '' : undefined"
        @click="emit('open', $event, href)"
      >
        Open {{ plugin.slug === 'finance' ? 'Finance' : plugin.name }}
      </UiButton>
      <UiButton
        v-if="service && service.provider.auth_type !== 'none' && service.availability?.state !== 'repair_required'"
        variant="primary"
        :href="connectionsHref"
      >
        Review connections
      </UiButton>
    </template>
  </UiSidePanel>
</template>

<style scoped>
.service-row {
  width: 100%;
  min-height: 43px;
  display: flex;
  gap: 12px;
  align-items: center;
  flex-wrap: wrap;
  text-align: left;
  font-size: 13px;
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
  cursor: pointer;
}
.service-row:hover .grow { text-decoration: underline; text-underline-offset: 3px; }
.service-row :deep(.ui-badge) { white-space: normal; }
</style>
