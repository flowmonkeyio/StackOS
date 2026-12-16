<script setup lang="ts">
import { UiButton, UiIcon, UiInput, UiSelect } from '@/components/ui'

defineProps<{
  connections: boolean
  count: number
  attention: number
  untested: number
  unattached: number
  categories: { value: string; label: string }[]
}>()
defineEmits<{ filter: [] }>()
const search = defineModel<string>('search', { required: true })
const status = defineModel<string>('status', { required: true })
const category = defineModel<string>('category', { required: true })
</script>

<template>
  <header class="directory-head">
    <h2 class="sr-only">
      {{ connections ? 'Services' : 'Accounts by service' }}
    </h2>
    <div
      class="status-filters"
      role="group"
      :aria-label="connections ? 'Connection status filters' : 'Account status filters'"
    >
      <UiButton
        v-for="choice in [
          { value: '', label: 'All accounts', total: count },
          { value: 'untested', label: 'Untested', total: untested },
          { value: 'attention', label: 'Needs attention', total: attention },
          ...(connections ? [] : [{ value: 'unattached', label: 'Unattached', total: unattached }]),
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
      class="service-search"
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
    </div>
  </header>
</template>

<style scoped>
.status-filters { display: flex; flex-wrap: wrap; align-items: center; gap: 2px; background: var(--panel); border-radius: 24px; padding: 4px; }
.status-filters button { min-height: 32px; padding-inline: 12px; font-size: 13px; }
.status-filters button[aria-pressed=false] { color: var(--muted); }
.status-filters button[aria-pressed=false]:hover { color: var(--text); }
.status-filters button span { margin-left: 4px; font-variant-numeric: tabular-nums; }
@container (max-width: 420px) {
  .status-filters { width: 100%; }
  .status-filters button { flex: auto; padding-inline: 7px; }
}
@container (max-width: 520px) {
  .status-filters:has(:nth-child(4)) { width: 100%; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); border-radius: var(--radius); }
}
@container (max-width: 365px) {
  .status-filters { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); border-radius: var(--radius); }
  .status-filters button:last-child:nth-child(3) { grid-column: 1/-1; }
  .status-filters button { white-space: normal; gap: 2px; padding-inline: 4px; }
}
</style>
