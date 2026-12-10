<script setup lang="ts">
import { computed, ref } from 'vue'
import ProviderMark from '@/components/domain/ProviderMark.vue'
import { UiBadge, UiButton, UiCard, UiIcon, UiMedallion } from '@/components/ui'
import { resolveStatus } from '@/design/status'
import { pluginSectionIcon } from '@/lib/stackos/nav'
import { isProjectPluginEnabled } from '@/lib/stackos/pluginPage'
import { providerLogo } from '@/lib/stackos/providerPresentation'

import IntegrationAvailability from './IntegrationAvailability.vue'
import type { PluginDirectoryItem } from './viewModel'

const props = defineProps<{
  item: PluginDirectoryItem
  projectId?: number
  availabilityLoading?: boolean
  availabilityError?: boolean
  connectionsHref: string
  serverMode?: boolean
  toggling?: boolean
  togglingAction?: 'enable' | 'disable'
}>()
const emit = defineEmits<{
  showProviders: []
  toggleEnabled: [enabled: boolean]
}>()

const repair = resolveStatus('integration', 'repair_required')
const enabled = computed(() => isProjectPluginEnabled(props.item.plugin))
const clickedAction = ref<'enable' | 'disable' | null>(null)
const busy = computed(() => Boolean(props.toggling || props.togglingAction))
const toggleAction = computed<'enable' | 'disable'>(() => {
  if (props.togglingAction) return props.togglingAction
  if (props.toggling && clickedAction.value) return clickedAction.value
  return enabled.value ? 'disable' : 'enable'
})
const toggleActionLabel = computed(() => (toggleAction.value === 'disable' ? 'Disable' : 'Enable'))
const canToggle = computed(() =>
  Boolean(props.serverMode && props.projectId && !(toggleAction.value === 'disable' && props.item.plugin.slug === 'core')),
)
function onToggleClick(): void {
  if (busy.value) return
  const nextEnabled = !enabled.value
  clickedAction.value = nextEnabled ? 'enable' : 'disable'
  emit('toggleEnabled', nextEnabled)
}
const enablement = computed(() => resolveStatus('plugin', enabled.value ? 'enabled' : props.item.plugin.enabled_for_project === false ? 'disabled' : 'setup_required'))
</script>

<template>
  <UiCard
    section
    :aria-label="item.plugin.name"
    class="plugin-directory-card flex h-full min-w-0 flex-col"
    density="comfortable"
  >
    <div class="flex min-w-0 items-start justify-between gap-3">
      <div class="flex min-w-0 items-center gap-3">
        <UiMedallion
          :icon="pluginSectionIcon(item.plugin.slug)"
          shape="square"
          tone="info"
        />
        <h3
          class="min-w-0 line-clamp-2 break-words t-h1 text-fg-strong"
          :title="item.plugin.name"
        >
          {{ item.plugin.name }}
        </h3>
      </div>
      <UiBadge
        class="shrink-0"
        size="md"
        :tone="enablement.tone"
        :dot="enablement.dot"
      >
        {{ enablement.label }}
      </UiBadge>
    </div>

    <p
      class="mt-3 line-clamp-2 break-words text-base text-fg-default"
      :title="item.plugin.description"
    >
      {{ item.plugin.description }}
    </p>

    <ul
      v-if="item.providers.length"
      class="mt-3 flex flex-wrap gap-2"
      :aria-label="`${item.plugin.name} services`"
    >
      <li
        v-for="provider in item.providers.slice(0, 4)"
        :key="provider.id"
        class="flex min-w-0 max-w-full items-center gap-2 rounded-md bg-bg-surface-alt px-2 py-1.5"
        :title="provider.name"
      >
        <ProviderMark
          :name="provider.name"
          :provider-key="provider.key"
          :plugin-slug="provider.plugin_slug"
          size="xs"
        />
        <span
          class="truncate text-sm font-medium text-fg-default"
          :class="{ 'sr-only': providerLogo(provider.key, provider.plugin_slug)?.kind.includes('wordmark') }"
        >{{ provider.name }}</span>
      </li>
      <li
        v-if="item.providers.length > 4"
        class="rounded-md bg-bg-surface-alt px-2 py-1.5 text-xs text-fg-muted"
      >
        +{{ item.providers.length - 4 }} more
      </li>
    </ul>
    <p
      v-else
      class="mt-5 text-sm text-fg-muted"
    >
      {{ item.plugin.enabled_for_project === false ? 'Services are unavailable while this plugin is disabled.' : 'No services required.' }}
    </p>

    <div
      v-if="!availabilityLoading && !availabilityError && item.integrations.some((entry) => entry.state === 'repair_required')"
      class="mt-2 flex flex-wrap items-center gap-2"
    >
      <UiBadge
        :tone="repair.tone"
        size="sm"
      >
        {{ repair.label }}
      </UiBadge>
    </div>

    <div class="mt-auto pt-4">
      <div
        v-if="canToggle || item.providers.length || (item.plugin.slug === 'finance' && projectId)"
        class="mb-4 flex flex-wrap items-center gap-2"
      >
        <UiButton
          v-if="canToggle"
          :variant="toggleAction === 'disable' ? 'secondary' : 'primary'"
          size="sm"
          :loading="busy"
          :aria-label="`${toggleActionLabel} ${item.plugin.name}`"
          data-plugin-toggle
          @click="onToggleClick"
        >
          {{ toggleActionLabel }}
        </UiButton>
        <UiButton
          v-if="item.providers.length"
          icon-right="arrow-right"
          @click="$emit('showProviders')"
        >
          View services
        </UiButton>
        <UiButton
          v-if="item.plugin.slug === 'finance' && projectId"
          :href="`/projects/${projectId}/finance`"
          icon-right="arrow-right"
        >
          Open Finance
        </UiButton>
        <UiButton
          v-if="!availabilityLoading && !availabilityError && item.integrations.some((entry) => entry.state === 'repair_required')"
          :href="connectionsHref"
        >
          Review connections
        </UiButton>
      </div>
      <details class="group border-t border-default pt-2">
        <summary class="focus-ring flex cursor-pointer list-none items-center gap-2 rounded-sm py-1 text-sm text-fg-default [&::-webkit-details-marker]:hidden">
          <UiIcon
            name="chevron-down"
            class="h-4 w-4 transition-transform group-open:rotate-180"
          />
          Details
        </summary>
        <div class="mt-3 space-y-3 text-xs text-fg-muted">
          <p class="break-words">
            {{ item.plugin.description }}
          </p>
          <p>Version {{ item.plugin.version }} · {{ item.plugin.source }}</p>
          <p>{{ item.actions.length }} actions · {{ item.capabilities.length }} capabilities</p>
          <p v-if="availabilityLoading">
            Checking availability…
          </p>
          <p v-else-if="availabilityError">
            Availability unavailable
          </p>
          <ul
            v-else-if="item.providers.length"
            class="space-y-3"
            aria-label="Service availability"
          >
            <li
              v-for="provider in item.providers"
              :key="provider.id"
              class="break-words"
            >
              <p class="font-medium text-fg-default">
                {{ provider.name }}
              </p>
              <IntegrationAvailability
                :availability="item.integrations.find((entry) => entry.provider_key === provider.key)"
                :loading="false"
                :connections-href="connectionsHref"
              />
            </li>
          </ul>
        </div>
      </details>
    </div>
  </UiCard>
</template>

<style scoped>
.plugin-directory-card :deep(.ui-card__body) {
  display: flex;
  flex-direction: column;
}
</style>
