<script setup lang="ts">
import { computed } from 'vue'
import ProviderMark from '@/components/domain/ProviderMark.vue'
import { UiIcon, UiIconButton, UiSelect } from '@/components/ui'
import { providerGroupLabel, serviceName } from '../connections/formatters'
import type { ServiceGroup } from '../connections/types'
import type { AccountOption } from './viewModel'

const props = defineProps<{
  group: ServiceGroup
  project: boolean
  disabled: boolean
  choices: AccountOption[]
  active: AccountOption
}>()
const emit = defineEmits<{ add: [provider: string]; choose: [value: string] }>()
const name = computed(() => serviceName(props.group))
const category = computed(() => props.group.provider ? providerGroupLabel(props.group.provider) : '')
const label = computed(() => props.project ? 'Add ' + name.value + ' connection' : 'Add another ' + name.value + ' Account')
const count = computed(() => props.choices.length + ' accounts')
const searchable = computed(() => props.choices.length > 5)
const options = computed(() => props.choices.map(({ value, label, searchText }) => ({ value, label, searchText })))
// UiSelect highlights by index. Retire that position when the ordered choices or their search matches change.
const pickerKey = computed(() => JSON.stringify(options.value))
const accounts = computed(() => new Map(props.choices.map(choice => [choice.value, choice])))
const others = computed(() => props.choices.filter(item => item.value !== props.active.value && item.needsAttention).length)
const warning = computed(() => others.value === 1 ? '1 other account needs attention' : others.value + ' other accounts need attention')
function choose(value: string | number | null) {
  if (!props.disabled && typeof value === 'string' && accounts.value.has(value)) emit('choose', value)
}
</script>

<template>
  <div class="service-head">
    <ProviderMark
      :name="name"
      :provider-key="group.providerKey"
      :plugin-slug="group.provider?.plugin_slug"
      size="md"
    />
    <h3
      :title="choices.length > 1 ? undefined : group.provider?.description"
      :aria-label="name"
      class="focus-ring min-w-0"
      tabindex="-1"
    >
      <template v-if="choices.length === 1">
        {{ name }}
        <small v-if="category">{{ category }}</small>
      </template>
      <template v-else>
        <UiSelect
          :key="pickerKey"
          :model-value="active.value"
          :options="options"
          :disabled="disabled"
          :aria-label="['Switch ' + name + ' account', count, active.label, others && warning, category].filter(Boolean).join(' · ')"
          size="sm"
          :block="false"
          :menu-min-width="364"
          :search-value="false"
          :searchable="searchable"
          fit-options
          search-placeholder="Search accounts"
          empty-label="No matching accounts"
          @update:model-value="choose"
        >
          <template #selected>
            <span class="service-title">
              {{ name }}
              <UiIcon
                name="chevron-down"
                class="size-4 shrink-0 text-fg-muted"
                aria-hidden="true"
              />
              <UiIcon
                v-if="others"
                name="alert-triangle"
                class="size-4 shrink-0 text-warning-fg"
                aria-hidden="true"
              />
              <span
                v-if="others"
                class="sr-only"
              >{{ warning }}</span>
            </span>
            <small class="service-meta">
              <span
                v-if="category"
                class="category"
              >{{ category }}</span>
              <span class="account-count tabular-nums">{{ count }}</span>
            </small>
          </template>
          <template #option="{ option, selected }">
            <span class="account-choice">
              <span
                class="choice-icon"
                :class="selected ? 'bg-bg-surface' : 'bg-bg-surface-alt text-fg-muted'"
              >
                <UiIcon
                  :name="accounts.get(String(option.value))?.icon"
                  class="size-4"
                />
              </span>
              <span class="min-w-0">
                <span class="choice-name">{{ option.label }}</span>
                <span class="choice-details">
                  {{ accounts.get(String(option.value))?.details }}
                  <span
                    v-if="accounts.get(String(option.value))?.needsAttention"
                    class="inline-flex items-center gap-1 align-top font-medium text-warning-fg"
                  >
                    <UiIcon
                      name="alert-triangle"
                      class="size-3.5"
                    />
                    Needs attention
                  </span>
                </span>
                <span class="sr-only">{{ accounts.get(String(option.value))?.spokenState }}</span>
              </span>
            </span>
          </template>
        </UiSelect>
      </template>
    </h3>
    <UiIconButton
      :aria-label="label"
      :title="label"
      size="md"
      variant="secondary"
      class="add-more"
      :disabled="disabled"
      @click="$emit('add', group.providerKey)"
    >
      <UiIcon
        name="plus"
        class="size-5"
        aria-hidden="true"
      />
    </UiIconButton>
  </div>
</template>

<style scoped>
.service-head { display: flex; align-items: center; gap: 10px; }
.service-head .provider-mark { width: 44px; height: 44px; flex: none; }
.service-head :deep(.provider-mark--wordmark img) { width: 92%; }
.add-more { flex: none; margin-left: auto; }
.service-head :deep(.ui-select__button) {
  padding: 0;
  min-height: 42px;
  color: inherit;
  background: transparent;
  border: 0;
  border-radius: 5px;
  font: inherit;
  letter-spacing: inherit;
}
.service-head :deep(.ui-select__button > .truncate) { white-space: normal; overflow: visible; text-overflow: clip; }
.service-head :deep(.ui-select__button > [aria-hidden]) { display: none; }
.service-head :deep(.ui-select__button:enabled:hover) { background: var(--hover); box-shadow: 0 0 0 4px var(--hover); }
.service-title { display: flex; align-items: center; gap: 5px; width: fit-content; }
.service-meta { display: flex; align-items: baseline; flex-wrap: wrap; gap: 0 5px; }
.category::after { content: '·'; margin-left: 5px; }
.account-choice { display: flex; align-items: center; gap: 10px; }
.choice-icon { display: grid; place-items: center; flex: none; width: 28px; height: 28px; border-radius: 50%; }
.choice-name { display: block; font-size: 14px; font-weight: 555; line-height: 19px; }
.choice-details { display: flex; align-items: center; flex-wrap: wrap; gap: 2px 8px; color: var(--muted); font-size: 12.5px; font-weight: 425; line-height: 16px; margin-top: 1px; }
h3 { font-size: 16px; letter-spacing: -.025em; font-weight: 575; line-height: 1.27; text-wrap: balance; overflow-wrap: anywhere; }
small { display: block; margin-top: 3px; font-size: 12px; font-weight: 430; line-height: 1.45; letter-spacing: -.01em; color: var(--muted); }
@container service (max-width: 324px) {
  .category { display: none; }
}
@container service (max-width: 246px) {
  .service-head { gap: 8px; }
  .service-head .provider-mark { width: 38px; height: 38px; }
}
</style>
