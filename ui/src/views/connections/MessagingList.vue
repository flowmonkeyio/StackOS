<script setup lang="ts">
import { computed, ref } from 'vue'

import StatusBadge from '@/components/StatusBadge.vue'
import ProviderMark from '@/components/domain/ProviderMark.vue'
import {
  UiButton, UiCallout, UiCountBadge, UiEmptyState, UiIcon, UiInput, UiLoadingState,
  UiSelect, UiSidePanel,
} from '@/components/ui'
import { providerLabel } from './formatters'
import type { MessageTone } from './types'

export type MessagingRecord = {
  id: string
  name: string
  key: string
  provider?: string
  second: string
  third: string
  enabled: boolean
  status?: string
  summary?: string
  repair?: string
  approval?: string
  details: Record<string,string>
}
const props = defineProps<{
  title: string
  description: string
  columns: [string, string, string]
  records: MessagingRecord[]
  loading: boolean
  loaded: boolean
  message: { tone: MessageTone; text: string } | null
  emptyTitle: string
  emptyDescription: string
}>()
defineEmits<{ refresh: [] }>()
const term = ref('')
const status = ref('')
const selected = ref<string | null>(null)
const searchLabel = computed(() => 'Find ' + props.title.toLocaleLowerCase())
const current = computed(() => props.records.find(row => row.id === selected.value))
function statusText(row: MessagingRecord) {
  return row.status ?? (row.enabled ? 'Enabled' : 'Disabled')
}
const statuses = computed(() => [
  { label: 'All statuses', value: '' },
  ...Array.from(new Set(props.records.map(statusText)), value => ({ value, label: value })),
])
const shown = computed(() => {
  const needle = term.value.trim().toLocaleLowerCase()
  return props.records.filter(row => {
    if (status.value && status.value !== statusText(row)) return false
    return !needle || [
      row.name, row.key, row.provider && providerLabel(row.provider), row.second, row.third,
      row.summary, row.approval, ...Object.values(row.details),
    ].join(' ').toLocaleLowerCase().includes(needle)
  })
})
</script>

<template>
  <section
    class="message-list"
    :aria-label="title"
  >
    <header>
      <div>
        <h2 class="t-h2 flex items-center gap-2">
          {{ title }}
          <UiCountBadge
            v-if="loaded"
            :value="records.length"
          />
        </h2>
        <p class="mt-1 text-[13px] text-fg-muted">
          {{ description }}
        </p>
      </div>
      <div
        class="filters"
        role="search"
        :aria-label="title + ' filters'"
      >
        <UiInput
          v-model="term"
          type="search"
          :aria-label="searchLabel"
          :placeholder="searchLabel"
        >
          <template #prefix>
            <UiIcon
              name="search"
              class="size-4"
              aria-hidden="true"
            />
          </template>
        </UiInput>
        <UiSelect
          v-model="status"
          :options="statuses"
          aria-label="Filter by status"
        />
        <slot name="actions" />
      </div>
    </header>
    <UiCallout
      v-if="message"
      :tone="message.tone"
      class="mb-3"
    >
      {{ message.text }}
      <template
        v-if="message.tone !== 'success'"
        #actions
      >
        <UiButton
          size="sm"
          :loading="loading"
          @click="$emit('refresh')"
        >
          Retry
        </UiButton>
      </template>
    </UiCallout>
    <UiLoadingState
      v-if="!loaded && loading"
      :label="'Loading ' + title.toLowerCase()"
      shape="rows"
    />
    <UiLoadingState
      v-else-if="loading"
      inline
      :label="'Refreshing ' + title.toLowerCase()"
    />
    <template v-if="loaded">
      <UiEmptyState
        v-if="!records.length"
        :title="emptyTitle"
        :description="emptyDescription"
        icon="chat"
      />
      <UiEmptyState
        v-else-if="!shown.length"
        title="No matches"
        description="Change your search or reset the status filter."
        icon="search"
      >
        <template #actions>
          <UiButton @click="term = ''; status = ''">
            Clear filters
          </UiButton>
        </template>
      </UiEmptyState>
      <div
        v-else
        :aria-label="columns[0] + ' list'"
        role="list"
      >
        <div
          class="record labels"
          aria-hidden="true"
        >
          <span
            v-for="label in columns"
            :key="label"
          >{{ label }}</span>
          <span>Status</span>
        </div>
        <article
          v-for="row in shown"
          :key="row.id"
          role="listitem"
        >
          <div class="record">
            <div class="identity">
              <ProviderMark
                v-if="row.provider"
                :name="providerLabel(row.provider)"
                :provider-key="row.provider"
                size="xs"
              />
              <UiIcon
                v-else
                name="git-branch"
                class="size-5 shrink-0"
                aria-hidden="true"
              />
              <div class="min-w-0">
                <button
                  type="button"
                  class="focus-ring min-h-6 rounded text-left font-semibold hover:underline"
                  @click="selected = row.id"
                >
                  {{ row.name }}
                </button>
                <small>{{ row.provider ? providerLabel(row.provider) + ' · ' : '' }}{{ row.key }}</small>
              </div>
            </div>
            <div class="trait">
              <small>{{ columns[1] }}</small>{{ row.second }}
            </div>
            <div class="trait">
              <small>{{ columns[2] }}</small>{{ row.third }}
              <small v-if="row.approval">{{ row.approval }}</small>
            </div>
            <StatusBadge
              domain="step"
              :status="row.enabled ? 'enabled' : 'disabled'"
              :label="statusText(row)"
            />
            <div class="end">
              <slot
                name="action"
                :row="row"
                :open="() => selected = row.id"
              >
                <UiButton
                  variant="ghost"
                  size="sm"
                  icon-right="chevron-right"
                  :aria-label="'View ' + row.name"
                  @click="selected = row.id"
                >
                  View
                </UiButton>
              </slot>
            </div>
          </div>
          <UiCallout
            v-if="row.repair"
            class="mb-3"
            title="Account binding needs repair"
            tone="warning"
          >
            {{ row.repair }}
          </UiCallout>
        </article>
      </div>
    </template>
    <UiSidePanel
      :model-value="!!current"
      :title="current?.name"
      :description="current?.key"
      @update:model-value="selected = null"
    >
      <template v-if="current">
        <div class="flex items-center justify-between gap-2">
          <strong>{{ current.provider ? providerLabel(current.provider) : columns[0] }}</strong>
          <StatusBadge
            domain="step"
            :status="current.enabled ? 'enabled' : 'disabled'"
            :label="statusText(current)"
          />
        </div>
        <p
          v-if="current.summary"
          class="my-5 text-fg-muted"
        >
          {{ current.summary }}
        </p>
        <UiCallout
          v-if="current.repair"
          class="my-4"
          tone="warning"
        >
          {{ current.repair }}
        </UiCallout>
        <dl class="facts">
          <dt>{{ columns[1] }}</dt>
          <dd>{{ current.second }}</dd>
          <dt>{{ columns[2] }}</dt>
          <dd>{{ current.third }} {{ current.approval }}</dd>
          <template
            v-for="(value, label) in current.details"
            :key="label"
          >
            <dt>{{ label }}</dt>
            <dd>{{ value || 'Not specified' }}</dd>
          </template>
        </dl>
      </template>
      <template #footer>
        <UiButton
          variant="ghost"
          @click="selected = null"
        >
          Close
        </UiButton>
        <slot
          v-if="current"
          name="detail"
          :row="current"
          :close="() => selected = null"
        />
      </template>
    </UiSidePanel>
  </section>
</template>

<style scoped>
.message-list { container-type: inline-size; overflow-wrap: anywhere; }
header { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 15px; margin-bottom: 22px; }
header > div:first-child { flex: 1 1 300px; }
.filters { display: flex; align-items: center; gap: 9px; }
.filters > :first-child { width: 211px; }
.filters > :nth-child(2) { width: 146px; }
.record { font-size: 13px; display: grid; gap: 14px; align-items: center; grid-template-columns: minmax(0,1.35fr) minmax(0,1fr) minmax(0,1fr) 98px 98px; padding: 16px 12px; }
.identity { display: flex; align-items: center; gap: 10px; }
small { display: block; color: var(--muted); font-size: 12px; }
.trait > small:first-child { display: none; }
.labels { border-radius: 12px; color: var(--muted); font-weight: 500; padding-block: 11px; background: var(--soft); }
.end { justify-self: end; }
.record > :nth-child(4) { justify-self: start; }
article + article { border-top: 1px solid var(--line); }
.facts { display: grid; grid-template-columns: 34% minmax(0,1fr); gap: 0 16px; font-size: 14px; margin-top: 22px; }
.facts > * { border-top: 1px solid var(--line); padding: 12px 0; }
dt { color: var(--muted); }
@container (max-width: 710px) {
  .labels { display: none; }
  article { border-top: 1px solid var(--line); }
  .record { grid-template-columns: repeat(2, minmax(0,1fr)); padding-inline: 0; }
  .identity { grid-column: 1/-1; }
  .trait > small:first-child { display: block; margin-bottom: 4px; }
  .filters { flex-wrap: wrap; width: 100%; }
  .filters > :first-child { flex: 1 1 185px; }
}
@container (max-width: 380px) {
  .filters > :first-child { width: 100%; flex-basis: 100%; }
  .filters > :nth-child(2) { width: 137px; }
}
</style>
