<!--
  UiPageHeader — top of every page. Title, optional breadcrumbs / metadata,
  primary action(s) on the right. Stays out of the way; not a hero.
-->
<script setup lang="ts">
defineProps<{
  title: string;
  /** Eyebrow / overline text above the title. Use sparingly. */
  eyebrow?: string;
  /** Subtitle / lede beneath the title. Keep short. */
  description?: string;
  /** Allows wrapper components to define a conditional breadcrumb slot. */
  showBreadcrumbs?: boolean;
  /** When true, sticks to the top under the app shell (z-sticky). */
  sticky?: boolean;
  /** Reduce vertical padding. */
  compact?: boolean;
}>();
</script>

<template>
  <header
    :class="[
      'ui-page-header w-full',
      sticky && 'sticky top-0 z-sticky bg-bg-app',
      compact ? 'pb-1' : 'pb-2',
    ]"
  >
    <div class="ui-page-header__layout flex flex-wrap items-start gap-[18px]">
      <div class="min-w-0 max-w-full flex-[1_1_18rem]">
        <nav
          v-if="showBreadcrumbs !== false && $slots.breadcrumbs"
          aria-label="Breadcrumb"
          class="mb-1.5 text-xs text-fg-muted"
        >
          <slot name="breadcrumbs" />
        </nav>
        <p
          v-if="eyebrow"
          class="t-overline mb-1 text-fg-subtle"
        >
          {{ eyebrow }}
        </p>
        <div class="flex flex-wrap items-center gap-x-3.5 gap-y-[9px]">
          <h1 class="t-h1 min-w-0 text-fg-strong">
            {{ title }}
          </h1>
          <slot name="titleMeta" />
        </div>
        <p
          v-if="description"
          class="ui-page-header__description mt-2.5 max-w-[74ch] text-pretty text-[15.5px] text-fg-muted"
        >
          {{ description }}
        </p>
        <div
          v-if="$slots.meta"
          class="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-fg-muted"
        >
          <slot name="meta" />
        </div>
      </div>
      <div
        v-if="$slots.actions"
        class="ui-page-header__actions flex min-w-0 max-w-full flex-wrap items-center gap-2.5 sm:justify-end sm:pt-0.5"
      >
        <slot name="actions" />
      </div>
    </div>
    <div
      v-if="$slots.tabs"
      class="ui-page-header__tabs -mb-2 mt-3"
    >
      <slot name="tabs" />
    </div>
  </header>
</template>

<style scoped>
.ui-page-header__actions :deep(.ui-button[data-variant='secondary']:not(:hover)) {
  background: var(--panel);
}
@media (max-width: 740px) {
  .ui-page-header__layout { gap: 14px; }
  .ui-page-header__description { margin-top: 6px; font-size: 14px; }
  .ui-page-header__actions { gap: 7px; }
}
</style>
