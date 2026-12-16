<!--
  UiSectionHeader — group heading inside a page or card.
  Smaller than UiPageHeader; right-aligned slot for inline actions.
  Use a level-two section title by default.
-->
<script setup lang="ts">
defineProps<{
  title: string;
  description?: string;
  /** Heading level (h2..h4). Default h2. */
  as?: 'h2' | 'h3' | 'h4';
}>();
</script>

<template>
  <div class="ui-section-header mb-3 flex flex-wrap items-start justify-between gap-3">
    <div class="min-w-0 flex-[1_1_14rem]">
      <component
        :is="as ?? 'h2'"
        :class="['text-fg-strong', as && as !== 'h2' ? 't-h3' : 't-h2']"
      >
        {{ title }}
      </component>
      <p
        v-if="description"
        class="mt-0.5 text-sm text-fg-muted"
      >
        {{ description }}
      </p>
    </div>
    <div
      v-if="$slots.actions"
      class="flex min-w-0 max-w-full flex-wrap items-center gap-2 sm:justify-end"
    >
      <slot name="actions" />
    </div>
  </div>
</template>
