<script setup lang="ts">
import { computed, ref } from 'vue'
import { UiButton, UiIcon } from '@/components/ui'
import { trackerStatus } from '@/design/status'
import type { TrackerTicket } from '@/lib/task-tracker/types'
import { isGraphBlockedTicket } from './viewModel'

const props = defineProps<{
  tickets: TrackerTicket[]
  completed: number
  current?: TrackerTicket
  selected: string
  stopped?: string | null
  busy: boolean
}>()
defineEmits<{
  open: [ticket: TrackerTicket]
  graph: []
}>()
const expanded = ref(false)
const list = ref<HTMLElement | null>(null)
const rows = computed(() => props.tickets.map(ticket => {
  const stopped = ticket.key === props.stopped
  const blocked = isGraphBlockedTicket(ticket)
  const status = trackerStatus[ticket.status]
  const label = stopped ? 'Stopped' : blocked ? 'Blocked' : status?.label ?? ticket.status
  const icon = stopped ? 'pause' : blocked ? 'lock' : ticket.status === 'complete' ? 'check'
    : ticket.status === 'not-started' ? '' : status?.icon
  return { ticket, label, icon, state: stopped ? 'stopped' : blocked ? 'blocked' : ticket.status }
}))

let originalTop = 0
function remember() {
  originalTop = list.value?.scrollTop ?? 0
}
function restore() {
  if (list.value) list.value.scrollTop = originalTop
}
function reveal() {
  const panel = list.value
  const row = panel?.querySelector<HTMLElement>('[aria-current="step"]')
  if (!panel || !row || !panel.clientHeight) return
  const top = row.offsetTop
  const bottom = top + row.offsetHeight
  if (top < panel.scrollTop) panel.scrollTop = top
  else if (bottom > panel.scrollTop + panel.clientHeight) panel.scrollTop = bottom - panel.clientHeight
}
defineExpose({ remember, restore, reveal })
</script>

<template>
  <aside
    class="ticket-path"
    :class="{ 'ticket-path--open': expanded, 'ticket-path--selected': selected }"
  >
    <button
      v-if="tickets.length"
      type="button"
      class="ticket-path__toggle focus-ring"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      <UiIcon name="ticket" />
      Tickets
      <span class="shrink-0 tabular-nums">{{ completed }} / {{ tickets.length }}</span>
      <span class="min-w-0 grow truncate text-left text-fg-muted">{{ current?.title }}</span>
      <UiIcon :name="expanded ? 'chevron-up' : 'chevron-down'" />
    </button>
    <div class="ticket-path__contents">
      <header>
        <h3>Tickets <span>{{ completed }} / {{ tickets.length }}</span></h3>
        <UiButton
          variant="ghost"
          size="sm"
          icon-left="git-branch"
          :disabled="busy"
          @click="$emit('graph')"
        >
          View graph
        </UiButton>
      </header>
      <div
        v-if="tickets.length"
        class="ticket-path__milestones"
        role="img"
        :aria-label="`${completed} of ${tickets.length} tickets complete`"
      >
        <i
          v-for="row in rows"
          :key="row.ticket.key"
          :data-state="row.state"
        />
      </div>
      <div
        v-if="tickets.length"
        ref="list"
        class="tracker-task-ticket-list focus-ring overflow-y-auto"
        role="region"
        aria-label="Task tickets"
        tabindex="0"
      >
        <button
          v-for="({ ticket, icon, label, state }, index) in rows"
          :key="ticket.key"
          type="button"
          class="stage-row focus-ring-inset"
          :class="{ 'stage-row--current': !selected && current?.key === ticket.key }"
          :data-state="state"
          :aria-current="selected === ticket.key ? 'step' : undefined"
          :disabled="busy"
          :title="`#${ticket.id} · ${label}`"
          @click="$emit('open', ticket)"
        >
          <span
            class="stage-row__icon"
            aria-hidden="true"
          >
            <UiIcon
              v-if="icon"
              :name="icon"
            />
            <template v-else>
              {{ index + 1 }}
            </template>
          </span>
          <span class="grow">
            <span>{{ ticket.title }}</span>
            <small>{{ label }} · #{{ ticket.id }}</small>
          </span>
          <UiIcon name="chevron-right" />
        </button>
      </div>
      <p
        v-else
        class="p-2 text-sm text-fg-muted"
      >
        No tickets yet.
      </p>
    </div>
  </aside>
</template>

<style scoped>
.ticket-path {
  position: sticky;
  top: 0;
  align-self: start;
  min-width: 0;
  width: 100%;
  padding: 13px 11px;
  border-radius: var(--radius);
  background: var(--soft);
}
.ticket-path__toggle { display: none; }
header, h3 { display: flex; align-items: center; gap: 9px; flex-wrap: wrap; }
header { justify-content: space-between; padding: 0 6px; }
header :deep(.ui-button) { background: var(--panel); font-size: 13px; }
h3 { color: var(--text); font-size: 17px; font-weight: 595; letter-spacing: -.02em; }
h3 span { font-size: 13px; font-weight: 465; color: var(--muted); letter-spacing: 0; font-variant-numeric: tabular-nums; }
.ticket-path__milestones { display: flex; gap: min(3px, 0.75%); margin: 12px 7px; overflow: hidden; }
.ticket-path__milestones:has(:nth-child(61)) { gap: 0; }
.ticket-path__milestones i { flex: 1; height: 7px; border-radius: 2px; background: var(--line-strong); }
.ticket-path__milestones [data-state="complete"] { background: var(--chart-green); }
.ticket-path__milestones :is([data-state="in-progress"], [data-state="stopped"]) { background: var(--orange); }
.ticket-path__milestones [data-state="failed"] { background: var(--red); }
.tracker-task-ticket-list {
  position: relative;
  border-radius: 13px;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  max-height: clamp(130px, calc(100dvh - 345px), 545px);
}
.stage-row, .ticket-path__toggle {
  align-items: center;
  gap: 11px;
  min-height: 42px;
  width: 100%;
  padding: 8px 9px;
  border-radius: 12px;
  text-align: left;
  line-height: 1.35;
  font-size: 13.5px;
  font-weight: 460;
  overflow-wrap: anywhere;
}
.stage-row { display: flex; }
.stage-row :deep(svg), .ticket-path__toggle :deep(svg) { flex: none; width: 15px; height: 15px; }
.stage-row small { display: block; margin-top: 3px; font-size: 12px; font-weight: 465; color: var(--muted); }
.stage-row__icon { display: grid; place-items: center; flex: none; min-width: 23px; height: 23px; border: 1px solid var(--line-strong); border-radius: 50%; color: var(--muted); font-size: 11px; }
[data-state="complete"] .stage-row__icon { background: var(--green-bg); color: var(--green); border-color: transparent; }
:is([data-state="in-progress"], [data-state="stopped"]) .stage-row__icon { background: var(--accent-bg); color: var(--accent); border-color: transparent; }
:is([data-state="in-progress"], [data-state="stopped"]) small { color: var(--accent); }
[data-state="failed"] .stage-row__icon { background: var(--red-bg); color: var(--red); border-color: transparent; }
.stage-row--current, [aria-current] { background: var(--panel); font-weight: 575; }
[aria-current] { box-shadow: inset 0 0 0 1.5px var(--orange); }
.stage-row:enabled:hover, .ticket-path__toggle:enabled:hover { background: var(--hover); }
@media (max-width: 840px) {
  .ticket-path { position: static; padding: 5px; order: -1; border-radius: 16px; }
  .ticket-path__toggle { display: flex; gap: 7px; }
  .ticket-path--selected, .ticket-path:not(.ticket-path--open) .ticket-path__toggle + .ticket-path__contents { display: none; }
  .ticket-path__contents { padding-block: 8px; }
  .tracker-task-ticket-list { max-height: 36dvh; }
}
</style>
