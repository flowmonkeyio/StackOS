<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, onUpdated, ref } from 'vue'
import { useRoute } from 'vue-router'
import { UiIcon, UiLoadingState } from '@/components/ui'
import { hasIcon } from '@/components/ui/icons'
import { isStackOsNavItemActive, type StackOsNavItem, type StackOsNavSection } from '@/lib/stackos/nav'

const props = defineProps<{
  sections: StackOsNavSection[]
  expanded?: boolean
  loading?: boolean
  error?: string | null
  query?: string
  compact?: boolean
}>()
defineEmits<{ expand: [open: boolean, retry?: boolean] }>()
const route = useRoute()
const filter = computed(() => props.query?.trim().toLocaleLowerCase() ?? '')
const pluginId = computed(() => props.compact ? 'mobile-enabled-plugins' : 'enabled-plugins')
const groups = computed(() => {
  const sections = props.sections.map(section => ({
    ...section,
    items: section.items.filter(item => item.label.toLocaleLowerCase().includes(filter.value)),
  }))
  if (sections.some(section => section.key !== 'app') && !sections.some(section => section.key === 'domains'))
    sections.push({ key: 'domains', label: 'Enabled plugins', items: [] })
  return sections.filter(section => section.items.length || section.key === 'domains' && (!filter.value || props.loading || props.error))
})
function isItemActive(item: StackOsNavItem) {
  return isStackOsNavItemActive(item, route.path, route.query)
}
const links = ref<HTMLElement>()
let selected: HTMLElement | null = null
let resize: ResizeObserver | undefined
function revealSelection() {
  if (props.compact || !links.value) return
  const active = links.value.querySelector<HTMLElement>('a[aria-current="page"]')
  if (active === selected) return
  selected = active
  reveal(active)
}
function reveal(active: HTMLElement | null) {
  if (!active || !links.value) return
  // Only move the navigation scroller. A deep link must not scroll the page.
  const plugins = active.closest<HTMLElement>('#enabled-plugins')
  const panel = plugins && plugins.scrollHeight > plugins.clientHeight ? plugins : links.value.parentElement
  if (!panel || panel.scrollHeight <= panel.clientHeight) return
  const bounds = panel.getBoundingClientRect()
  const row = active.getBoundingClientRect()
  if (row.top < bounds.top) panel.scrollTop += row.top - bounds.top
  else if (row.bottom > bounds.bottom) panel.scrollTop += row.bottom - bounds.bottom
}
onMounted(() => {
  revealSelection()
  const panel = links.value?.parentElement
  if (props.compact || !panel || typeof ResizeObserver === 'undefined') return
  // Resizing can switch the scroller even when the selected route is unchanged.
  resize = new ResizeObserver(() => reveal(links.value?.querySelector<HTMLElement>(':focus') ?? selected))
  resize.observe(panel)
})
onBeforeUnmount(() => resize?.disconnect())
onUpdated(revealSelection)
</script>

<template>
  <div
    ref="links"
    class="project-links"
    :class="{ compact }"
  >
    <section
      v-for="section in groups"
      :key="section.key"
      :class="{ 'plugin-group': section.key === 'domains' }"
      :aria-label="section.key === 'domains' ? 'Enabled plugins' : (section.label || 'Project') + ' navigation'"
    >
      <button
        v-if="section.key === 'domains' && !filter"
        type="button"
        class="plugin-trigger focus-ring-inset"
        :aria-controls="pluginId"
        :aria-expanded="expanded"
        @click="$emit('expand', !expanded)"
      >
        Enabled plugins
        <UiIcon
          :name="expanded ? 'chevron-up' : 'chevron-down'"
          class="size-3.5"
        />
      </button>
      <h2 v-else-if="section.label || compact">
        {{ section.key === 'domains' ? 'Enabled plugins' : section.label || 'Project' }}
      </h2>
      <div
        v-show="section.key !== 'domains' || expanded || filter"
        :id="section.key === 'domains' ? pluginId : undefined"
      >
        <template v-if="section.key === 'domains' && (expanded || filter)">
          <UiLoadingState
            v-if="loading"
            size="sm"
            :inline="!!section.items.length"
            :label="section.items.length ? 'Refreshing plugins…' : 'Loading enabled plugins…'"
          />
          <p
            v-if="error"
            role="alert"
            class="p-2 text-xs text-danger-fg [overflow-wrap:anywhere]"
          >
            {{ error }} {{ section.items.length ? 'Last known links shown.' : '' }}
            <button
              type="button"
              class="focus-ring-inset block min-h-8 underline"
              :disabled="loading"
              @click="$emit('expand', true, true)"
            >
              Try again
            </button>
          </p>
          <p
            v-else-if="!loading && !section.items.length"
            class="p-2 text-xs text-fg-muted"
          >
            No enabled plugin pages.
          </p>
        </template>
        <ul v-if="section.key !== 'domains' || expanded || filter">
          <li
            v-for="item in section.items"
            :key="item.key"
          >
            <RouterLink
              :to="item.to"
              :title="item.description || item.label"
              :aria-current="isItemActive(item) ? 'page' : undefined"
              class="focus-ring-inset"
              :class="{ selected: isItemActive(item) }"
            >
              <UiIcon
                v-if="hasIcon(item.icon)"
                :name="item.icon"
                class="size-[18px] shrink-0"
              />
              <span class="min-w-0 truncate">{{ item.label }}</span>
            </RouterLink>
          </li>
        </ul>
      </div>
    </section>
    <p
      v-if="!groups.length"
      class="p-3 text-fg-muted"
      role="status"
    >
      No matching pages.
    </p>
  </div>
</template>

<style scoped>
section + section { border-top: 1px solid var(--line); margin-top: 10px; padding-top: 10px; }
h2, .plugin-trigger { display: flex; align-items: center; justify-content: space-between; font-size: 12.5px; font-weight: 480; color: var(--faint); padding: 6px 13px; min-height: 30px; }
a, .plugin-trigger { width: 100%; text-align: left; border-radius: 40px; transition: background-color var(--duration-fast), color var(--duration-fast); }
a { display: flex; align-items: center; font-size: clamp(13.5px, .98vw, 15px); gap: 11px; font-weight: 465; min-height: 37px; padding: 8px 13px; }
a .ui-icon { color: var(--muted); }
a:hover, .plugin-trigger:hover { background: var(--soft); color: var(--text); }
a.selected { background: var(--active-ink); color: var(--nav-ink); }
a.selected .ui-icon { color: inherit; }
.compact ul { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(170px, 100%), 1fr)); gap: 6px; }
.compact a { min-height: 42px; border-radius: 12px; background-color: var(--soft); }
.compact h2, .compact .plugin-trigger { font-size: 14px; margin-bottom: 5px; min-height: 36px; }
.compact a:hover:not(.selected) { background-color: var(--hover); }
@media (max-width: 1200px) {
  a, .plugin-trigger { font-size: 13px; gap: 9px; padding: 8px 11px; }
}
@media (min-width: 941px) {
  /* Size rows and dividers together so a taller rail can't hide another link.
     Keep each step on a whole pixel for native scroll handoff. */
  .project-links:not(.compact) {
    --rail-row: clamp(29px, round(down, var(--rail-height) / 25 - 1px, 1px), 38px);
    --section-gap: clamp(5px, var(--rail-row) - 25px, 10px);
  }
  .project-links:not(.compact) section + section { margin-top: var(--section-gap); padding-top: var(--section-gap); }
  .project-links:not(.compact) :is(a, h2, .plugin-trigger) {
    min-height: var(--rail-row);
    line-height: 20px;
    padding-block: 4px;
  }
}
/* With room for several plugin rows, keep the core links and disclosure
   stationary. On short desktops the containing navigation scrolls as one. */
@media (min-width: 941px) and (min-height: 760px) {
  .project-links:not(.compact), .project-links:not(.compact) .plugin-group {
    display: flex; flex-direction: column; min-height: 0;
  }
  .plugin-trigger { flex: none; }
  #enabled-plugins { overflow-y: auto; scrollbar-width: thin; }
}
</style>
