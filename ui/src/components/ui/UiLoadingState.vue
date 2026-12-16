<script setup lang="ts">
import UiSkeleton from './UiSkeleton.vue'

withDefaults(defineProps<{
  label?: string
  size?: 'sm' | 'md' | 'lg'
  /** Keep valid content in place for a same-scope refresh. */
  inline?: boolean
  /** Use the default slot for a layout with more specific geometry. */
  shape?: 'rows' | 'detail' | 'summary'
}>(), {
  label: 'Loading…',
  size: 'md',
  shape: 'rows',
})
</script>

<template>
  <div
    class="ui-loading-state min-w-0 text-fg-muted"
    :class="[
      inline ? 'inline-flex' : 'grid gap-4 p-[var(--inset)]',
      size === 'sm' ? 'text-xs' : size === 'lg' ? 'text-base' : 'text-sm',
    ]"
  >
    <span
      role="status"
      :aria-label="label"
      class="inline-flex items-center gap-2"
    >
      <span
        class="ui-loading-state__signal"
        aria-hidden="true"
      />
      {{ label }}
    </span>
    <template v-if="!inline">
      <slot>
        <div
          v-if="shape === 'detail'"
          class="grid gap-3"
        >
          <UiSkeleton
            width="44%"
            :height="19"
          />
          <UiSkeleton :lines="3" />
        </div>
        <div
          v-else-if="shape === 'summary'"
          class="grid grid-cols-2 gap-3 sm:grid-cols-3"
        >
          <UiSkeleton
            v-for="n in 3"
            :key="n"
            shape="block"
            :height="68"
          />
        </div>
        <div
          v-else
          class="grid gap-4"
        >
          <div
            v-for="n in size === 'sm' ? 1 : size === 'lg' ? 5 : 3"
            :key="n"
            class="flex items-center gap-3"
          >
            <UiSkeleton
              shape="circle"
              :width="28"
              :height="28"
            />
            <UiSkeleton :width="n % 2 ? '45%' : '55%'" />
            <UiSkeleton
              width="14%"
              class="ml-auto"
            />
          </div>
        </div>
      </slot>
    </template>
  </div>
</template>

<style scoped>
.ui-loading-state__signal {
  width: 18px;
  height: 6px;
  border-radius: var(--radius-full);
  background: var(--pattern), var(--faint);
  animation: checking 1s ease-in-out infinite alternate;
}
@keyframes checking {
  to { opacity: .42; }
}
</style>
