<!--
  UiCard — surface for real panels and content groups. Do NOT use for
  every page section. Cards should not be nested.

  Use `padded={false}` when inner content (like a DataTable) should bleed
  to the edges, with its own padding handling.
-->
<script setup lang="ts">
withDefaults(defineProps<{
  /** Opt into elevation for floating content. */
  elevated?: boolean;
  /** Apply default body padding (default true). */
  padded?: boolean;
  /** Compact density — tighter padding. */
  density?: 'compact' | 'comfortable';
  /** Polite — quieter background, no shadow. */
  variant?: 'default' | 'subtle' | 'plain';
  /** Render as <section> with aria-labelledby pointing at slot[header]. */
  section?: boolean;
  ariaLabel?: string;
}>(), {
  elevated: false,
  padded: true,
  density: 'compact',
  variant: 'default',
  section: false,
  ariaLabel: undefined,
});
</script>

<template>
  <component
    :is="section ? 'section' : 'div'"
    :aria-label="ariaLabel"
    :class="[
      'ui-card min-w-0',
      variant === 'default' && 'rounded-lg bg-bg-surface',
      variant === 'subtle' && 'rounded-md bg-bg-surface-alt',
      elevated && variant !== 'plain' && 'shadow-xs',
    ]"
  >
    <header
      v-if="$slots.header"
      :class="[
        'ui-card__header flex min-h-[58px] flex-wrap items-center justify-between gap-3',
        variant === 'plain' ? 'mb-4' : density === 'comfortable' ? 'p-5' : 'p-[var(--inset)]',
      ]"
    >
      <slot name="header" />
    </header>
    <div
      :class="[
        'ui-card__body min-w-0 flex-1',
        padded && (density === 'comfortable' ? 'p-5' : 'p-[var(--inset)]'),
      ]"
    >
      <slot />
    </div>
    <footer
      v-if="$slots.footer"
      :class="[
        'ui-card__footer flex flex-wrap items-center justify-end gap-2 border-t border-subtle',
        density === 'comfortable' ? 'px-5 py-4' : 'px-4 py-3',
      ]"
    >
      <slot name="footer" />
    </footer>
  </component>
</template>
