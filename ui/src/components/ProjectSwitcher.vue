<script setup lang="ts">
import { computed, nextTick, ref, onBeforeUnmount, onMounted, useId } from 'vue'
import { UiIcon, UiInput, UiLoadingState, UiSegmentedControl } from '@/components/ui'
import type { ReorderMove } from '@/components/ui/verticalReorder'
import type { Project } from '@/stores/projects'
import ProjectOrder from './ProjectOrder.vue'

const props = defineProps<{
  items: Project[]
  selectedProject: Project | null
  loading?: boolean
  managementPending?: boolean
  managementOpen?: boolean
  orderReady?: boolean
  error?: string | null
}>()
const emit = defineEmits<{
  select: [projectId: number]
  opened: []
  manage: []
  rename: [projectId: number]
  delete: [projectId: number]
  move: [move: ReorderMove]
}>()

const open = ref(false)
const menuId = useId()
const rootEl = ref<HTMLDivElement | null>(null)
const trigger = ref<HTMLButtonElement | null>(null)
defineExpose({ focusTrigger: () => trigger.value?.focus({ preventScroll: true }) })
const menuPanel = ref<HTMLElement>()

const menuStyle = ref<Record<string, string>>({})
const group = ref('active')
const search = ref('')
const query = computed(() => search.value.trim().toLocaleLowerCase())
const choices = computed(() => props.items.filter(p =>
  p.is_active === (group.value === 'active')
  && [p.name, p.slug, p.domain].some(value => value?.toLocaleLowerCase().includes(query.value))))
const disabled = computed(() => props.loading || props.managementPending)

function positionMenu() {
  if (!open.value || !rootEl.value) return
  const bounds = rootEl.value.getBoundingClientRect()
  const left = Math.max(12, bounds.left)
  const available = (document.documentElement.clientHeight || window.innerHeight) - bounds.bottom - 20
  const above = available < 235 && bounds.top > available
  menuStyle.value = {
    left: (left - bounds.left) + 'px',
    maxWidth: Math.max(0, (document.documentElement.clientWidth || window.innerWidth) - left - 12) + 'px',
    maxHeight: Math.max(0, Math.min(525, above ? bounds.top - 20 : available)) + 'px',
    [above ? 'bottom' : 'top']: 'calc(100% + 8px)',
  }
}
function close() {
  open.value = false
  trigger.value?.focus({ preventScroll: true })
}
async function toggle() {
  if (open.value) return close()
  group.value = props.selectedProject?.is_active === false ? 'archived' : 'active'
  search.value = ''
  open.value = true
  positionMenu()
  emit('opened')
  await nextTick()
  menuPanel.value?.querySelector('input')?.focus({ preventScroll: true })
}
function outside(event: Event) {
  if (open.value && !props.managementOpen && !rootEl.value?.contains(event.target as Node)) open.value = false
}
function keydown(event: KeyboardEvent) {
  if (!open.value || !menuPanel.value || props.managementOpen || event.defaultPrevented
    || event.altKey || menuPanel.value.querySelector('[role=menu]')) return
  if (event.key === 'Escape') {
    event.preventDefault()
    close()
    return
  }
  const rows = [...menuPanel.value.querySelectorAll<HTMLButtonElement>('[data-project-select]')]
  if (event.key === 'Enter' && event.target instanceof HTMLInputElement) {
    event.preventDefault()
    rows[0]?.click()
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    const index = rows.indexOf(event.target as HTMLButtonElement) + (event.key === 'ArrowDown' ? 1 : -1)
    if (index < 0) menuPanel.value.querySelector('input')?.focus({ preventScroll: true })
    else rows[Math.min(index, rows.length - 1)]?.focus()
  }
}
onMounted(() => {
  document.addEventListener('pointerdown', outside)
  document.addEventListener('focusin', outside)
  window.addEventListener('resize', positionMenu)
  window.addEventListener('scroll', positionMenu)
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', outside)
  document.removeEventListener('focusin', outside)
  window.removeEventListener('resize', positionMenu)
  window.removeEventListener('scroll', positionMenu)
})
</script>

<template>
  <div
    ref="rootEl"
    class="project-switcher relative min-w-0"
    @keydown="keydown"
  >
    <button
      ref="trigger"
      type="button"
      class="project-choose focus-ring"
      :aria-expanded="open"
      :aria-controls="open ? menuId : undefined"
      @click="toggle"
      @keydown.down.prevent="!open && toggle()"
    >
      <span class="project-emblem"><UiIcon
        name="folder"
        class="size-[22px]"
      /></span>
      <span class="min-w-0 flex-1">
        <small class="truncate">Project</small>
        <span
          class="truncate"
          :title="selectedProject?.name"
        >
          {{ selectedProject?.name ?? (loading ? 'Loading…' : error ? 'Unavailable' : 'No project selected') }}
        </span>
        <span class="sr-only">{{ selectedProject?.slug }} Switch project</span>
      </span>
      <UiIcon
        name="chevron-down"
        class="size-4 shrink-0"
      />
    </button>
    <div
      v-if="open"
      :id="menuId"
      ref="menuPanel"
      role="region"
      aria-label="Projects"
      class="switch-menu absolute z-dropdown"
      :style="menuStyle"
    >
      <UiInput
        v-model="search"
        type="search"
        aria-label="Find a project"
        placeholder="Find a project"
      >
        <template #prefix>
          <UiIcon
            name="search"
            class="size-4"
          />
        </template>
      </UiInput>
      <div class="flex flex-wrap items-center justify-between gap-2">
        <UiSegmentedControl
          :model-value="group"
          label="Project state"
          :options="[{ key: 'active', label: 'Active' }, { key: 'archived', label: 'Archived' }]"
          @update:model-value="group = String($event)"
        />
        <button
          type="button"
          class="focus-ring min-h-8 rounded-sm text-[13px] font-medium text-fg-link"
          @click="close(); emit('manage')"
        >
          Manage projects
        </button>
      </div>
      <UiLoadingState
        v-if="disabled"
        size="sm"
        :inline="!!choices.length"
        :label="managementPending ? 'Updating projects…' : items.length ? 'Refreshing projects…' : 'Loading projects…'"
      />
      <div
        v-if="error"
        class="text-xs text-danger-fg"
        role="alert"
      >
        {{ error }}
        <button
          type="button"
          class="focus-ring min-h-7 underline"
          :disabled="disabled"
          @click="emit('opened')"
        >
          Try again
        </button>
      </div>
      <ProjectOrder
        v-if="choices.length"
        :items="choices"
        picker
        :ordered="group === 'active' && !query && Boolean(orderReady || disabled)"
        :disabled="disabled || !orderReady"
        :portal-target="menuPanel"
        @move="emit('move', $event)"
        @rename="emit('rename', $event)"
        @delete="emit('delete', $event)"
      >
        <template #default="{ project: p }">
          <button
            type="button"
            class="project-option focus-ring-inset min-w-0 overflow-hidden"
            :aria-current="p.id === selectedProject?.id ? 'true' : undefined"
            :data-project-select="p.id"
            @click="close(); emit('select', p.id)"
          >
            <span class="min-w-0 flex-1">
              <span
                class="block truncate"
                :title="p.name"
              >{{ p.name }}</span>
              <span
                class="block truncate text-xs text-fg-muted"
                :title="p.slug"
              >{{ p.slug }}{{ p.domain ? ' · ' + p.domain : '' }}</span>
              <span
                v-if="p.cleanup_json"
                class="block truncate text-xs text-warning-fg"
              >Cleanup incomplete</span>
            </span>
            <UiIcon
              v-if="p.id === selectedProject?.id"
              name="check"
              class="size-[18px] shrink-0"
            />
          </button>
        </template>
      </ProjectOrder>
      <p
        v-else-if="!disabled && !error"
        class="py-3 text-sm text-fg-muted"
      >
        {{ !items.length ? 'No projects yet.' : search ? 'No matches. Try another name or group.' : 'No ' + group + ' projects.' }}
      </p>
    </div>
  </div>
</template>

<style scoped>
.project-choose { width: 100%; min-width: 0; display: flex; align-items: center; gap: 11px; padding: 9px 15px 9px 10px; min-height: var(--project-chooser-height); text-align: left; background: var(--panel); border-radius: 21px; }
.project-emblem { display: grid; place-items: center; width: 40px; height: 40px; flex: none; background: var(--soft); border-radius: 50%; }
.project-choose .truncate { display: block; font-size: 15px; line-height: 1.3; letter-spacing: -.015em; font-weight: 575; }
.project-choose small.truncate { font-size: 12px; color: var(--muted); font-weight: 445; margin-bottom: 2px; }
.project-choose:hover, .project-choose[aria-expanded=true] { box-shadow: var(--shadow-xs); }
.switch-menu { display: flex; flex-direction: column; gap: 12px; width: 380px; min-width: 0; padding: 14px; background: var(--panel); box-shadow: var(--chooser-shadow); border-radius: 19px; }
.project-option { padding: 9px 6px; text-align: left; display: flex; align-items: center; gap: 6px; border-radius: 12px; font-weight: 520; }
.project-option:hover { background: var(--hover); }
@media (max-height: 520px) { .switch-menu { overflow: auto; } .switch-menu > * { flex: none; } }
@media (max-width: 940px) {
  .project-switcher { flex: 1 1 auto; max-width: 60%; }
  .project-choose { min-height: 46px; padding: 4px 12px 4px 5px; border-radius: 24px; }
  .project-emblem { width: 36px; height: 36px; }
}
@media (max-width: 550px) {
  .project-choose { gap: 7px; padding-right: 7px; }
  .project-choose .truncate { font-size: 13.5px; line-height: 1.25; }
  .project-choose small.truncate { font-size: 11px; margin-bottom: 0; }
}
@media (max-width: 360px) {
  .project-emblem { display: none; }
  .switch-menu { padding: 10px; gap: 7px; }
}
</style>
