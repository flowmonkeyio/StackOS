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
const label = computed(() => props.project ? 'Add ' + name.value + ' connection' : 'Add another ' + name.value + ' Account')
const count = computed(() => props.choices.length + ' accounts')
const options = computed(() => props.choices.map(({ value, label, searchText }) => ({ value, label, searchText })))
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
    <div class="min-w-0">
      <h3
        :title="group.provider?.description"
        class="focus-ring"
        tabindex="-1"
      >
        {{ name }}
      </h3>
      <div class="service-meta">
        <UiSelect
          v-if="choices.length > 1"
          :model-value="active.value"
          :options="options"
          :disabled="disabled"
          :aria-label="'Switch ' + name + ' account · ' + count + ' · ' + active.label + (others ? ' · ' + warning : '')"
          :title="others ? warning : 'Switch account'"
          size="sm"
          :block="false"
          :menu-min-width="364"
          :search-value="false"
          searchable
          fit-options
          :search-placeholder="'Find a ' + name + ' account'"
          empty-label="No matching accounts"
          @update:model-value="choose"
        >
          <template #selected>
            <span class="inline-flex items-center gap-1.5 align-middle tabular-nums">
              <UiIcon
                v-if="others"
                name="alert-triangle"
                class="size-4 text-warning-fg"
                aria-hidden="true"
              />
              {{ count }}
              <span
                v-if="others"
                class="sr-only"
              >{{ warning }}</span>
            </span>
          </template>
          <template #option="{ option, selected }">
            <span class="block font-medium">{{ option.label }}</span>
            <span
              class="mt-0.5 block text-[12.5px] font-normal"
              :class="selected ? 'text-accent-fg' : 'text-fg-muted'"
            >{{ accounts.get(String(option.value))?.details }}</span>
            <span
              v-if="accounts.get(String(option.value))?.needsAttention"
              class="mt-1 flex items-center gap-1 text-xs"
              :class="selected ? 'text-accent-fg' : 'text-warning-fg'"
            >
              <UiIcon
                name="alert-triangle"
                class="size-3.5"
                aria-hidden="true"
              />
              Needs attention
            </span>
          </template>
        </UiSelect>
        <small
          v-if="group.provider"
          :class="{ category: choices.length > 1 }"
        >{{ providerGroupLabel(group.provider) }}</small>
      </div>
    </div>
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
.service-meta { display: flex; align-items: center; gap: 8px; min-height: 27px; margin-top: 3px; }
.service-meta .ui-select { flex: none; }
.service-meta :deep(.ui-select__button) {
  width: auto;
  min-height: 27px;
  font-weight: 520;
  font-size: 12.5px;
  border-radius: 16px;
  background: var(--soft);
  padding-left: 9px;
}
.service-meta :deep(.ui-select__button:enabled:hover) { background: var(--hover); }
h3 { font-size: 16px; letter-spacing: -.025em; font-weight: 575; line-height: 1.27; text-wrap: balance; }
small { font-size: 12px; color: var(--muted); }
@container service (max-width: 370px) {
  .category { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
}
@container service (max-width: 246px) {
  .service-head { gap: 8px; }
  .service-head .provider-mark { width: 38px; height: 38px; }
}
@media (max-width: 740px), (pointer: coarse) {
  .service-meta, .service-meta :deep(.ui-select__button) { min-height: 36px; }
}
</style>
