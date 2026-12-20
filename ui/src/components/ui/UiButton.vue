<!--
  UiButton — primary action element.

  Variants:
    - primary    : main action, contrasting ink
    - secondary  : default action, soft surface
    - ghost      : low-emphasis, no border
    - danger     : destructive, filled
    - link       : inline, underlined

  Sizes: sm | md | lg
  States: default, hover, active, focus-visible, disabled, loading
-->
<script setup lang="ts">
import { computed } from 'vue'

import { hasIcon } from './icons'
import UiIcon from './UiIcon.vue'

export interface UiButtonProps {
  variant?: 'primary' | 'secondary' | 'ghost' | 'danger' | 'danger-ghost' | 'link'
  size?: 'sm' | 'md' | 'lg'
  /** Render as <a> when set; otherwise <button>. */
  href?: string
  /** Associate a submit button with a form when the button renders outside it. */
  form?: string
  type?: 'button' | 'submit' | 'reset'
  disabled?: boolean
  loading?: boolean
  /** Stretch to fill parent width. */
  block?: boolean
  /** Content alignment; icon-only buttons always stay centered. */
  align?: 'center' | 'start'
  /** Icon registry name for leading/trailing icon. */
  iconLeft?: string
  iconRight?: string
  /** When true and only an icon child is provided, becomes square. Use UiIconButton instead when possible. */
  iconOnly?: boolean
  /** Aria label — required when iconOnly. */
  ariaLabel?: string
}

const props = withDefaults(defineProps<UiButtonProps>(), {
  variant: 'secondary',
  size: 'md',
  href: undefined,
  form: undefined,
  type: 'button',
  disabled: false,
  loading: false,
  block: false,
  align: 'center',
  iconLeft: undefined,
  iconRight: undefined,
  iconOnly: false,
  ariaLabel: undefined,
})

defineEmits<{
  (e: 'click', ev: MouseEvent): void
}>()

const isDisabled = computed(() => props.disabled || props.loading)

const sizeClass = computed(() => {
  if (props.variant === 'link' && !props.iconOnly) return 'min-h-6 text-sm'
  const solid = props.variant === 'primary' || props.variant === 'danger'
  if (props.iconOnly) {
    return { sm: 'size-[30px]', md: 'size-[34px]', lg: 'size-10' }[props.size]
  }
  return {
    sm: 'min-h-[30px] text-xs py-[5px] px-[9px]',
    md: ['min-h-[38px] text-[13.5px] py-[7px]', solid ? 'px-[18px]' : 'px-[15px]'],
    lg: 'min-h-11 text-base py-2 px-5',
  }[props.size]
})
</script>

<template>
  <component
    :is="href ? 'a' : 'button'"
    :href="isDisabled ? undefined : href"
    :data-variant="variant"
    :data-size="size"
    :form="form"
    :type="href ? undefined : type"
    :disabled="!href && isDisabled"
    :aria-disabled="isDisabled || undefined"
    :aria-busy="loading || undefined"
    :aria-label="ariaLabel"
    :class="[
      'ui-button focus-ring relative inline-flex items-center max-w-full gap-[7px] rounded-full transition-colors duration-fast ease-standard select-none',
      align === 'start' && !iconOnly ? 'justify-start' : 'justify-center',
      iconOnly && 'ui-button--icon shrink-0',
      sizeClass,
      block && 'w-full',
      isDisabled && 'cursor-not-allowed',
    ]"
    @click="(ev: MouseEvent) => !isDisabled && $emit('click', ev)"
  >
    <span
      v-if="loading"
      class="ui-button__spinner"
      aria-hidden="true"
    >
      <UiIcon
        name="loader"
        class="ui-button__icon animate-spin"
      />
    </span>
    <span
      v-if="iconOnly"
      class="ui-button__icon inline-flex items-center justify-center"
    >
      <slot name="iconLeft">
        <UiIcon
          v-if="hasIcon(iconLeft)"
          :name="iconLeft"
          class="ui-button__icon"
        />
      </slot>
      <slot />
    </span>
    <template v-else>
      <slot name="iconLeft">
        <UiIcon
          v-if="hasIcon(iconLeft)"
          :name="iconLeft"
          class="ui-button__icon"
        />
      </slot>
      <span class="ui-button__label">
        <slot />
      </span>
      <slot name="iconRight">
        <UiIcon
          v-if="hasIcon(iconRight)"
          :name="iconRight"
          class="ui-button__icon"
        />
      </slot>
    </template>
  </component>
</template>

<style scoped>
@layer components {
  .ui-button {
    line-height: 1.42;
    font-weight: 510;
    text-decoration: none;
  }
  .ui-button__label {
    min-width: 0;
    /* Keep short labels at their natural width. Split long unbroken labels
       only when the whole control has reached its container's max width. */
    overflow-wrap: break-word;
  }
  .ui-button[data-variant='secondary'] {
    background: var(--soft);
  }
  .ui-button:is([data-variant='primary'], [data-variant='danger']) {
    font-weight: 525;
  }
  .ui-button[data-variant='primary'] {
    color: var(--on-button);
    background: var(--active-ink);
  }
  .ui-button[data-variant='primary']:hover:not([aria-disabled]) {
    background: var(--color-accent-primary-hover);
  }
  .ui-button[data-variant='danger'] {
    color: var(--on-danger);
    background: var(--danger-button);
  }
  .ui-button[data-variant='danger']:hover:not([aria-disabled]) {
    background: var(--danger-hover);
  }
  .ui-button[data-variant='danger-ghost'] {
    color: var(--red);
  }
  .ui-button[data-variant='danger-ghost']:hover:not([aria-disabled]) {
    background: var(--red-bg);
  }
  .ui-button[data-variant='ghost'].ui-button--icon {
    color: var(--muted);
  }
  .ui-button:is([data-variant='secondary'], [data-variant='ghost']):hover:not([aria-disabled]) {
    color: var(--text);
    background: var(--hover);
  }
  .ui-button[data-variant='link'] {
    color: var(--teal);
    font-weight: 550;
    border-radius: var(--radius-xs);
    text-align: left;
    text-underline-offset: 3px;
  }
  .ui-button[data-variant='link']:hover:not([aria-disabled]) {
    text-decoration: underline;
  }
  .ui-button[aria-disabled='true']:not([aria-busy]) {
    opacity: .55;
  }
}
@media (max-width: 740px), (pointer: coarse) {
  .ui-button--icon { min-width: 36px; min-height: 36px; }
  .ui-button[data-size='sm'] { min-height: 36px; }
  .ui-button[data-variant='link'] { min-height: 28px; }
}
.ui-button__icon {
  width: 1.07em;
  height: 1.07em;
  flex: none;
  stroke-width: 1.8;
}
.ui-button__spinner {
  position: absolute;
  inset: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  pointer-events: none;
}
/* Keep content mounted and measurable, including its accessible name. */
.ui-button[aria-busy='true'] > :not(.ui-button__spinner) {
  opacity: 0;
}
</style>
