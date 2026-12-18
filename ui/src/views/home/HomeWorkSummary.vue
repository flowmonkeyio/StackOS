<script setup lang="ts">
import { UiSkeleton } from '@/components/ui'
import { taskScopes } from './activeTaskFilters'

defineProps<{
  counts: Record<string, number> | null
  projectCount?: number
  status: string
  loading: boolean
  error: boolean
}>()
defineEmits<{ select: [value: string] }>()
</script>

<template>
  <section
    class="work-summary"
    aria-label="Current work"
  >
    <header>
      <h2>Current work</h2>
      <span
        v-if="error"
        class="text-warning-fg"
      >{{ counts ? 'Previous counts' : 'Counts unavailable' }}</span>
      <span
        v-else-if="counts && projectCount !== undefined"
        class="project-count"
      >{{ projectCount }} {{ projectCount === 1 ? 'project' : 'projects' }}</span>
    </header>
    <div
      class="work-controls"
      role="group"
      aria-label="Task status"
      :aria-busy="loading"
    >
      <button
        v-for="choice in taskScopes"
        :key="choice.value"
        type="button"
        class="work-choice focus-ring"
        :class="choice.value"
        :aria-pressed="status === choice.value"
        :disabled="!counts"
        @click="$emit('select', choice.value)"
      >
        <template v-if="choice.value !== 'active'">
          {{ choice.label + ' ' }}
        </template>
        <strong v-if="counts">{{ counts[choice.value] }}</strong>
        <UiSkeleton
          v-else-if="loading"
          width="2ch"
        />
        <span v-else>—</span>
        <template v-if="choice.value === 'active'">
          {{ ' ' + choice.label.toLowerCase() }}
        </template>
      </button>
      <div class="task-queues">
        <slot name="queues" />
      </div>
    </div>
    <slot />
  </section>
</template>

<style scoped>
.work-summary { display: flex; flex-direction: column; gap: 10px; min-width: 0; padding: var(--inset); background: var(--panel); border-radius: var(--radius); }
header { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; font-size: 12px; gap: 6px; }
h2 { font-weight: 550; font-size: 20px; letter-spacing: -.025em; }
.project-count { padding: 3px 9px; border-radius: 99px; background: var(--soft); color: var(--muted); }
.work-controls { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.work-choice { display: inline-flex; align-items: center; justify-content: center; flex: 1; gap: 5px; font-size: 13px; padding: 7px 10px; min-height: 36px; border-radius: 99px; background: var(--soft); font-variant-numeric: tabular-nums; transition: background-color var(--duration-fast); }
.work-choice strong { font-weight: 590; }
.work-choice:hover { background: var(--hover); }
.work-choice[aria-pressed=true]:enabled { background: var(--active-ink); color: var(--on-button); }
.work-choice:disabled { color: var(--muted); }
.task-queues :deep([data-popover-trigger]) { min-height: 36px; }
@container dashboard (min-width: 1100px) {
  .work-controls { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 8px; reading-flow: grid-rows; margin-block: 0 auto; }
  .work-choice.active { grid-column: 1/-1; justify-content: flex-start; padding: 0; gap: 9px; font-weight: 500; font-size: 24px; letter-spacing: -.035em; background: transparent; color: var(--text); border-radius: 8px; }
  .active strong { font-size: 38px; font-weight: 520; line-height: 1.25; }
  .active:hover, .active[aria-pressed=true]:enabled { background: transparent; color: var(--text); }
  .active:hover { text-decoration: underline; text-underline-offset: 5px; }
  .active[aria-pressed=true]::after { content: ''; border-radius: 50%; width: 8px; height: 8px; background: var(--chart-green); }
  .task-queues { grid-column: 1/-1; }
  .task-queues :deep([data-popover-trigger]), .task-queues :deep(.ui-popover) { width: 100%; }
  .task-queues :deep([data-popover-trigger]) { padding-inline: 8px; }
}
@container dashboard (width < 1100px) {
  .work-summary { gap: 6px; padding: 8px 12px; }
  header:not(:has(.text-warning-fg)) { display: none; }
  .task-queues { margin-left: auto; }
}
@container dashboard (width < 650px) {
  header:not(:has(.text-warning-fg)) { display: flex; }
  h2 { font-size: 17px; }
  .work-controls { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px; }
  .work-choice { padding-inline: 6px; font-size: 12px; }
  .work-choice.active { grid-column: 1/-1; }
  .task-queues { grid-column: 1/-1; width: 100%; }
  .task-queues :deep([data-popover-trigger]), .task-queues :deep(.ui-popover) { width: 100%; }
}
</style>
