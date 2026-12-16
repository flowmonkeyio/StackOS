<script setup lang="ts">
import { computed } from 'vue'

import type { SchemaAuthProviderOut } from '@/api'
import ProviderMark from '@/components/domain/ProviderMark.vue'
import { UiButton, UiEmptyState, UiIcon } from '@/components/ui'
import { providerGroupLabel } from './formatters'

const props = defineProps<{
  providers: SchemaAuthProviderOut[]
  search: string
  category: string
}>()

defineEmits<{
  select: [key: string]
  clear: []
  plugins: []
}>()

const sections = computed(() => {
  const term = props.search.trim().toLocaleLowerCase()
  const result = new Map<string, SchemaAuthProviderOut[]>()
  for (const provider of props.providers) {
    const group = providerGroupLabel(provider)
    if (props.category && props.category !== group) continue
    if (term && ![
      provider.name, provider.key, group, ...(provider.auth_methods ?? []).map(method => method.label),
    ].join(' ').toLocaleLowerCase().includes(term)) continue
    const list = result.get(group) ?? []
    list.push(provider)
    result.set(group, list)
  }
  return Array.from(result, ([name, providers]) => ({
    name, providers: providers.sort((a, b) => a.name.localeCompare(b.name)),
  })).sort((a, b) => a.name.localeCompare(b.name))
})
</script>

<template>
  <UiEmptyState
    v-if="!providers.length"
    icon="puzzle"
    title="No services available"
    description="Enable a provider plugin before adding an Account."
  >
    <template #actions>
      <UiButton @click="$emit('plugins')">
        Go to Plugins
      </UiButton>
    </template>
  </UiEmptyState>
  <UiEmptyState
    v-else-if="!sections.length"
    icon="search"
    title="No services found"
    description="Try a provider name or a different category."
  >
    <template #actions>
      <UiButton @click="$emit('clear')">
        Clear search
      </UiButton>
    </template>
  </UiEmptyState>
  <div
    v-else
    class="grid gap-5"
  >
    <section
      v-for="section in sections"
      :key="section.name"
      :aria-label="section.name"
    >
      <h3 class="t-h3 mb-2">
        {{ section.name }}
      </h3>
      <div class="grid grid-cols-1 gap-x-2.5 gap-y-1.5 min-[681px]:grid-cols-2">
        <button
          v-for="provider in section.providers"
          :key="provider.key"
          type="button"
          :data-service="provider.key"
          class="focus-ring-inset flex min-w-0 items-center gap-3 rounded-[13px] p-2.5 text-left transition-colors duration-fast hover:bg-bg-surface-alt"
          @click="$emit('select', provider.key)"
        >
          <ProviderMark
            :name="provider.name"
            :provider-key="provider.key"
            :plugin-slug="provider.plugin_slug"
            size="xs"
          />
          <span class="min-w-0 grow">
            <strong class="block text-base font-[590]">{{ provider.name }}</strong>
            <span class="mt-0.5 block text-[13px] text-fg-muted">{{ (provider.auth_methods?.length ?? 0) > 1
              ? `${provider.auth_methods?.length} connection methods`
              : provider.auth_methods?.[0]?.label ?? 'No credential required' }}</span>
          </span>
          <UiIcon
            name="chevron-right"
            class="size-4 shrink-0 text-fg-muted"
            aria-hidden="true"
          />
        </button>
      </div>
    </section>
  </div>
</template>
