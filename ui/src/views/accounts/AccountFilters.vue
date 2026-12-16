<script setup lang="ts">
import { UiButton, UiIcon, UiInput, UiSelect } from '@/components/ui'

defineProps<{
  connections: boolean
  count: number
  attention: number
  untested: number
  categories: { value: string; label: string }[]
}>()
defineEmits<{ filter: [] }>()
const search = defineModel<string>('search', { required: true })
const status = defineModel<string>('status', { required: true })
const category = defineModel<string>('category', { required: true })
const statuses = [
  { label: 'All Accounts', value: '' },
  { label: 'Needs attention', value: 'attention' },
  { label: 'Unattached', value: 'unattached' },
]
</script>

<template>
  <header :class="connections ? 'directory-head' : 'inventory-head'">
    <div
      v-if="connections"
      class="status-filters"
      role="group"
      aria-label="Connection status filters"
    >
      <h2 class="sr-only">
        Services
      </h2>
      <UiButton
        v-for="choice in [
          { value: '', label: 'All', total: count },
          { value: 'untested', label: 'Untested', total: untested },
          { value: 'attention', label: 'Needs attention', total: attention },
        ]"
        :key="choice.value"
        size="sm"
        :variant="status === choice.value ? 'primary' : 'ghost'"
        :aria-pressed="status === choice.value"
        @click="$emit('filter'); status = status === choice.value ? '' : choice.value"
      >
        {{ choice.label }} <span>{{ choice.total }}</span>
      </UiButton>
    </div>
    <div
      v-else
      class="flex flex-wrap items-center gap-2"
    >
      <h2 class="t-h2">
        Accounts by service
      </h2>
      <span class="tabular-nums text-fg-muted">{{ count }}</span>
      <UiButton
        size="sm"
        :class="{ attention: attention || status === 'attention' }"
        :icon-left="attention ? 'alert-octagon' : 'check-circle'"
        :disabled="!attention && status !== 'attention'"
        :aria-pressed="status === 'attention'"
        @click="$emit('filter'); status = status === 'attention' ? '' : 'attention'"
      >
        {{ attention }} {{ attention === 1 ? 'needs' : 'need' }} attention
      </UiButton>
    </div>
    <div
      :class="connections ? 'service-search' : 'filters'"
      role="search"
      :aria-label="connections ? 'Service filters' : 'Account filters'"
    >
      <UiInput
        v-model="search"
        type="search"
        :aria-label="connections ? 'Find a service or account' : 'Search accounts or projects'"
        :placeholder="connections ? 'Find a service or account' : 'Search accounts or projects'"
        @update:model-value="$emit('filter')"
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
        v-model="category"
        :options="categories"
        aria-label="Service category"
        @update:model-value="$emit('filter')"
      />
      <UiSelect
        v-if="!connections"
        v-model="status"
        :options="statuses"
        aria-label="Account status"
        @update:model-value="$emit('filter')"
      />
    </div>
  </header>
</template>

<style scoped>
.inventory-head { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 22px 24px; flex-wrap: wrap; }
.inventory-head > div:first-child { min-width: min(100%, 386px); }
.inventory-head > div:first-child > button { width: 157px; }
.inventory-head .attention { background: var(--accent-bg); color: var(--accent); }
.inventory-head .attention:is(:hover,[aria-pressed=true]) { background: var(--button); color: var(--on-button); }
.filters { display: grid; grid-template-columns: 255px repeat(2, 162px); gap: 8px; }
.directory-head { display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; gap: 12px; margin-bottom: var(--space); }
.status-filters { display: flex; flex-wrap: wrap; align-items: center; gap: 2px; background: var(--panel); border-radius: 24px; padding: 4px; }
.status-filters button { font-size: 13px; min-height: 32px; padding-inline: 12px; }
.status-filters button[aria-pressed=false] { color: var(--muted); }
.status-filters button[aria-pressed=false]:hover { color: var(--text); }
.status-filters button span { margin-left: 4px; font-variant-numeric: tabular-nums; }
.service-search { display: grid; grid-template-columns: minmax(220px, 1fr) minmax(154px, .65fr); gap: 8px; flex: 1 1 390px; max-width: 515px; }
@container (max-width: 815px) {
  .service-search { max-width: none; flex-basis: 100%; }
}
@container (max-width: 420px) {
  .service-search { grid-template-columns: minmax(0, 1fr); }
  .status-filters { width: 100%; }
  .status-filters button { flex: auto; padding-inline: 7px; }
}
@container (max-width: 350px) {
  .status-filters { display: grid; grid-template-columns: 1fr 1fr; border-radius: var(--radius); }
  .status-filters button:last-child { grid-column: 1/-1; }
}

@container (max-width: 945px) { .inventory-head { padding: 18px; } }
@container (max-width: 655px) {
  .filters { width: 100%; grid-template-columns: repeat(2,minmax(0,1fr)); }
  .filters > :first-child { grid-column: 1/-1; }
}
@container (max-width: 515px) { .inventory-head { padding: 16px; } }
@container (max-width: 360px) { .filters { grid-template-columns: minmax(0,1fr); } }
</style>
