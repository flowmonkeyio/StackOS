<script setup lang="ts">
import { computed } from 'vue'
import ProviderMark from '@/components/domain/ProviderMark.vue'
import { UiIcon, UiIconButton } from '@/components/ui'
import { providerGroupLabel, serviceName } from '../connections/formatters'
import type { ServiceGroup } from '../connections/types'

const props = defineProps<{ group: ServiceGroup; project?: boolean; disabled: boolean }>()
defineEmits<{ add: [provider: string] }>()
const name = computed(() => serviceName(props.group))
const label = computed(() => props.project ? 'Add ' + name.value + ' connection' : 'Add another ' + name.value + ' Account')
</script>

<template>
  <div :class="project ? 'service-head' : 'service'">
    <ProviderMark
      :name="name"
      :provider-key="group.providerKey"
      :plugin-slug="group.provider?.plugin_slug"
      :size="project ? 'md' : 'xs'"
    />
    <div>
      <component
        :is="project ? 'h3' : 'strong'"
        :title="group.provider?.description"
      >
        {{ name }}
      </component>
      <small v-if="project && group.provider">{{ providerGroupLabel(group.provider) }}</small>
    </div>
    <UiIconButton
      :aria-label="label"
      :title="label"
      :size="project ? 'md' : 'sm'"
      :variant="project ? 'secondary' : 'ghost'"
      class="add-more"
      :disabled="disabled"
      @click="$emit('add', group.providerKey)"
    >
      <UiIcon
        name="plus"
        :class="project ? 'size-5' : 'size-4'"
        aria-hidden="true"
      />
    </UiIconButton>
  </div>
</template>

<style scoped>
.service-head, .service { display: flex; align-items: center; gap: 10px; }
.service-head > div, .service > div { min-width: 0; }
.add-more { margin-left: auto; }
.service-head { gap: 12px; }
.service-head .provider-mark { width: 44px; height: 44px; }
.service-head :deep(.provider-mark--wordmark img) { width: 92%; }
h3 { font-size: 16px; letter-spacing: -.025em; font-weight: 575; line-height: 1.27; text-wrap: balance; }
small { display: block; margin-top: 2px; font-size: 12px; color: var(--muted); }
.service strong { font-weight: 595; }
.service .add-more { opacity: 0; }
.account-row:hover .service .add-more, .service .add-more:focus-visible { opacity: 1; }
@media (hover: none) { .service .add-more { opacity: 1; } }
@container (min-width: 700px) and (max-width: 945px) {
  .service { gap: 6px; position: relative; }
  .service:has(.provider-mark--wordmark) { align-items: flex-start; flex-direction: column; }
  .service .add-more { position: absolute; left: 0; background: var(--soft); }
  .service:not(:hover) .add-more:not(:focus-visible) { opacity: 0; }
  .service .add-more:focus-visible { background: var(--hover); }
}
@container (max-width: 515px) {
  .service .add-more { opacity: 1; }
}
</style>
