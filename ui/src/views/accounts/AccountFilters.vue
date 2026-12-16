<script setup lang="ts">
import { UiButton, UiIcon, UiInput, UiSelect } from '@/components/ui'

defineProps<{
  connections: boolean
  count: number
  attention: number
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
  <header class="inventory-head">
    <div class="flex flex-wrap items-center gap-2">
      <h2 class="t-h2">
        {{ connections ? 'Services' : 'Accounts by service' }}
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
      class="filters"
      :class="{ local: connections }"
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
.filters.local { grid-template-columns: 255px 176px; }

@container (max-width: 945px) { .inventory-head { padding: 18px; } }
@container (max-width: 655px) {
  .filters, .filters.local { width: 100%; grid-template-columns: repeat(2,minmax(0,1fr)); }
  .filters > :first-child, .filters.local > * { grid-column: 1/-1; }
}
@container (max-width: 515px) { .inventory-head { padding: 16px; } }
@container (max-width: 360px) { .filters { grid-template-columns: minmax(0,1fr); } }
</style>
