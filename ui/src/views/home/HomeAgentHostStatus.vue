<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onBeforeUpdate, onMounted, ref } from 'vue'
import { UiButton, UiDialog, UiIcon, UiIconButton, UiSidePanel, UiSkeleton } from '@/components/ui'
import { accountHosts, useHomeHostAccounts } from './useHomeHostAccounts'
import HomeToolCard from './HomeToolCard.vue'
import { executionAvailable } from '@/components/domain/agentSelection'

import { agentHostLabel, agentHostPresentation, knownAgentHosts as tools } from './agentHostPresentation'
import type { HostStatusState } from './useHomeAgentHostStatuses'
import type { HomeSubscriptions } from './useHomeSubscriptions'

const props = defineProps<{
  project?: boolean
  state: HostStatusState
  summary: string
  subscriptions: HomeSubscriptions
}>()
const emit = defineEmits<{ refresh: [] }>()
function hostAvailable(key: string) {
  const host = props.state.items.find(item => item.host_key === key)
  return executionAvailable(host) && host?.connection_state !== 'unavailable'
}
const accounts = useHomeHostAccounts(hostAvailable)
let loadedState: HostStatusState | undefined
let loadingAccounts = false
let disposed = false
function loadDetectedAccounts() {
  accounts.reconcileAvailability()
  const state = props.state
  if (disposed || state === loadedState) return
  if (state.kind === 'error' && state.denied) {
    loadedState = state
    accounts.retire(true)
    return
  }
  if (state.kind !== 'loaded' || loadingAccounts) return
  loadingAccounts = true
  loadedState = state
  void accounts.load(true).then(() => {
    loadingAccounts = false
    // Catch up once if detection changed while the account read was pending.
    loadDetectedAccounts()
  })
}
function refresh() {
  loadedState = undefined
  emit('refresh')
  // Let the parent enter retained detection loading before deciding to read.
  void nextTick(loadDetectedAccounts)
}
onMounted(loadDetectedAccounts)
onBeforeUpdate(loadDetectedAccounts)
onBeforeUnmount(() => { disposed = true })

const resetFormat = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
const zone = 'America/Los_Angeles'
const clock = new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit', timeZone: zone, timeZoneName: 'short' })
const day = new Intl.DateTimeFormat('en-US', { timeZone: zone, month: 'short', day: 'numeric', year: 'numeric' })
function checked(time?: string | null) {
  const at = time ? Date.parse(time) : NaN
  if (!Number.isFinite(at)) return null
  const date = day.format(at)
  return (date === day.format(Date.now()) ? '' : date + ' · ') + clock.format(at)
}
function lastReading(time?: string) {
  const full = checked(time)
  return time && full ? { at: time, time: full } : null
}
const denied = computed(() => props.state.kind === 'error' && props.state.denied)
const checkedTime = computed(() => denied.value ? null : checked(props.subscriptions.checked_at))
const detecting = computed(() => !props.state.items.length && (props.state.kind === 'loading' || props.state.kind === 'idle'))
const cards = computed(() => {
  if (denied.value) return []
  const hosts = new Map(props.state.items.map(host => [host.host_key, host]))
  const readings = props.subscriptions.readings
  // A subscription is a measurement, never evidence of a connection or a
  // usable account. Keep its host key stable while detection catches up.
  if (detecting.value || props.state.kind === 'error') {
    for (const [key, reading] of Object.entries(readings)) {
      if (!hosts.has(key) && tools[key] && reading) hosts.set(key, {
        host_key: key, status_label: detecting.value ? 'Checking connection…' : 'Status unavailable',
      })
    }
  }
  return [...hosts.values()].map(host => {
    const key = host.host_key
    const tool = tools[key]
    const reading = tool ? readings[key] : null
    const previous = props.subscriptions.pendingWindows?.[key]
    const windows = previous || tool?.windows || 0
    const checking = props.subscriptions.loading || props.state.kind === 'loading' || accounts.inventoryLoading.value
    // An omitted quota in an accepted snapshot is still a settled compact
    // card. Reserve meter space only for first load or a changed selection.
    const pending = !!tool && host.connection_state !== 'unavailable' && !reading && (previous !== undefined
      ? previous > 0 && checking
      : props.subscriptions.loading && !props.subscriptions.checked_at)
    const previousAt = props.subscriptions.previousAt?.[key]
    const compact = !pending && !reading?.meters.length
    return {
      host, name: tool?.name ?? agentHostLabel(host), reading, pending, windows,
      previous: reading && previousAt !== props.subscriptions.checked_at ? lastReading(previousAt) : null,
      compact, absent: compact && host.connection_state === 'unavailable',
      detecting: detecting.value,
      picker: accountHosts.has(key) && hostAvailable(key) && !!accounts.hosts.value[key],
    }
  }).sort((a, b) =>
    (a.pending ? a.windows : a.reading?.meters.length || Infinity) -
    (b.pending ? b.windows : b.reading?.meters.length || Infinity))
})
// Pair cards with the same number of limits. A single unmatched app uses
// the whole row so its one limit never floats beside a stack of two or more.
const displayed = computed(() => {
  const visible = cards.value.filter(card => !card.absent)
  const count = (card: typeof visible[number]) => card.pending ? card.windows : card.reading?.meters.length
  let secondInPair = false
  return visible.map((card, index) => {
    const next = visible[index + 1]
    const wide = !card.compact && !secondInPair && (!next || count(card) !== count(next))
    secondInPair = !secondInPair && !wide
    return { ...card, wide }
  })
})
const absent = computed(() => cards.value.filter(card => card.absent))
const connected = computed(() => props.state.items.filter(item => agentHostPresentation(item).state === 'connected').length)
const pending = computed(() => props.state.kind === 'loading' || props.subscriptions.loading || accounts.inventoryLoading.value)
const warning = computed(() => [
  props.state.kind === 'error' ? props.state.message + (props.state.items.length ? ' Previously checked connections are shown.' : '') : '',
  props.subscriptions.failed && !(props.state.kind === 'error' && props.state.denied) ? 'Couldn’t refresh subscription quotas.' + (checkedTime.value ? ' Showing previous readings.' : '') : '',
  accounts.inventoryError.value,
].filter(Boolean).join(' '))
const manage = ref(false)
const selected = ref<string | null>(null)
const inspected = computed(() => cards.value.find(card => card.host.host_key === selected.value))
function inspect(host: string) { selected.value = host }
onBeforeUpdate(() => {
  if (selected.value && !inspected.value) selected.value = null
})
</script>

<template>
  <section
    class="host-section"
    aria-label="AI tool connections"
  >
    <div class="allow-head">
      <div class="allow-title">
        <h2>AI tool connections</h2>
        <small
          v-if="project"
          class="device text-fg-muted"
        >On this device</small>
        <span
          v-if="(state.kind === 'loaded' || state.kind === 'loading') && state.items.length"
          class="connected-count"
          :title="summary"
        >
          <i :class="{ online: connected }" />{{ connected }} connected
        </span>
      </div>
      <div class="allow-controls">
        <UiIconButton
          aria-label="Refresh AI tools"
          title="Refresh AI tools"
          size="sm"
          :loading="pending"
          @click="refresh"
        >
          <UiIcon name="refresh" />
          <span class="sr-only">Refresh</span>
        </UiIconButton>
        <UiIconButton
          aria-label="Manage tools"
          title="Manage tools"
          size="sm"
          variant="secondary"
          @click="manage = true"
        >
          <UiIcon name="settings" />
        </UiIconButton>
      </div>
    </div>
    <small
      class="checked"
      role="status"
    >
      <template v-if="checkedTime">
        <span
          v-if="pending"
          class="sr-only"
        >Refreshing… </span>
        <span>Checked</span>
        <time :datetime="subscriptions.checked_at!">{{ checkedTime }}</time>
      </template>
      <span v-else>{{ pending ? 'Checking tools…' : 'Last check unavailable' }}</span>
      <span
        v-if="detecting || displayed.some(card => !card.compact)"
        class="zone"
      >
        Resets in <span class="zone-name">Pacific time</span>
        <span
          class="zone-short"
          title="Pacific time"
        >PT</span>
      </span>
    </small>
    <p
      v-if="warning"
      role="alert"
      class="warning"
    >
      {{ warning }}
      <UiButton
        size="sm"
        :disabled="pending"
        @click="refresh"
      >
        Retry
      </UiButton>
    </p>
    <ul
      v-if="displayed.length || detecting"
      class="host-grid"
    >
      <li
        v-for="card in displayed"
        :key="card.host.host_key"
        :aria-label="card.name"
        class="host-card"
        :class="{ compact: card.compact, wide: card.wide }"
      >
        <HomeToolCard
          v-bind="card"
          :accounts="accounts"
          @inspect="inspect(card.host.host_key)"
        />
      </li>
      <template v-if="detecting">
        <li
          v-for="slot in Math.max(0, 6 - cards.length)"
          :key="slot"
          class="placeholder"
          :class="{ large: cards.length + slot > 2, compact: cards.length + slot > 4 }"
          aria-hidden="true"
        >
          <UiSkeleton width="48%" />
          <UiSkeleton
            v-if="cards.length + slot <= 4"
            width="90%"
            height="20px"
          />
        </li>
      </template>
    </ul>
    <p
      v-else-if="!cards.length && !warning"
      class="text-fg-muted"
    >
      No AI tools reported by this installation.
    </p>
    <div
      v-if="absent.length"
      class="absent-tools"
      :class="{ 'all-absent': !displayed.length }"
    >
      <p>Not detected on this device</p>
      <ul
        class="host-grid"
        aria-label="Not detected on this device"
      >
        <li
          v-for="card in absent"
          :key="card.host.host_key"
          :aria-label="card.name"
          class="host-card compact"
        >
          <HomeToolCard
            v-bind="card"
            :accounts="accounts"
            @inspect="inspect(card.host.host_key)"
          />
        </li>
      </ul>
    </div>
    <UiSidePanel
      v-model="manage"
      title="AI tool connections"
      :description="detecting ? 'Checking connections…' : summary"
    >
      <div class="grid gap-2">
        <button
          v-for="card in cards"
          :key="card.host.host_key"
          class="focus-ring flex items-center justify-between gap-2 rounded-lg bg-bg-surface-alt p-4 text-left"
          type="button"
          @click="inspect(card.host.host_key)"
        >
          <strong class="grow">{{ card.name }}</strong>
          {{ card.detecting ? 'Checking connection…' : agentHostPresentation(card.host).label }}
          <UiIcon name="chevron-right" />
        </button>
        <p
          v-if="warning"
          role="alert"
        >
          {{ warning }}
        </p>
      </div>
      <template #footer>
        <UiButton
          icon-left="refresh"
          :loading="pending"
          @click="refresh"
        >
          Refresh status
        </UiButton>
      </template>
    </UiSidePanel>
    <UiSidePanel
      :model-value="!!inspected"
      title="Tool details"
      :description="(pending ? 'Refreshing… ' : '') + (checkedTime ? 'Checked ' + checkedTime + ' · ' : '') + 'Resets in Pacific time'"
      @close="selected = null"
    >
      <HomeToolCard
        v-if="inspected"
        v-bind="inspected"
        :accounts="accounts"
        detail
      />
      <p
        v-if="warning"
        role="alert"
        class="warning mt-3"
      >
        {{ warning }}
      </p>
      <template #footer>
        <UiButton
          v-if="manage"
          @click="selected = null"
        >
          All tools
        </UiButton>
        <UiButton
          variant="primary"
          icon-left="refresh"
          :loading="pending"
          @click="refresh"
        >
          Refresh status
        </UiButton>
      </template>
    </UiSidePanel>
    <UiDialog
      :model-value="!!accounts.enrollment.value"
      title="Add account"
      size="sm"
      static-backdrop
      @update:model-value="value => { if (!value) void accounts.cancel() }"
    >
      <template v-if="accounts.enrollment.value">
        <template v-if="accounts.enrollment.value.value.status === 'pending'">
          <p v-if="!hostAvailable(accounts.enrollment.value.host)">
            Sign-in checks paused because this tool is unavailable. Restore the tool and Refresh to continue, or Cancel.
          </p>
          <p v-else>
            Complete sign-in in the native browser or tool window. This account will be added after the tool confirms its identity.
          </p>
          <p class="mt-2 text-xs text-fg-muted">
            Sign-in expires <time :datetime="accounts.enrollment.value.value.expires_at">{{ resetFormat.format(new Date(accounts.enrollment.value.value.expires_at)) }}</time>.
          </p>
        </template>
        <p v-else-if="accounts.enrollment.value.value.status === 'enrolled'">
          Account added. Choose it from the account menu to switch.
        </p>
        <p v-else-if="accounts.enrollment.value.value.status === 'duplicate'">
          This account is already saved.
        </p>
        <p v-else-if="accounts.enrollment.value.value.cleanup_pending">
          Sign-in {{ accounts.enrollment.value.value.status }}.
        </p>
        <p v-else>
          Sign-in {{ accounts.enrollment.value.value.status }}. You can close this window and try again.
        </p>
        <p
          v-if="accounts.enrollment.value.value.cleanup_pending"
          role="status"
          class="mt-2"
        >
          Native sign-in cleanup is still pending. Restore the tool and retry cleanup before starting another sign-in.
        </p>
        <p
          v-if="accounts.errors.value[accounts.enrollment.value.host]"
          role="alert"
          class="mt-2 text-danger-fg"
        >
          {{ accounts.errors.value[accounts.enrollment.value.host] }}
        </p>
      </template>
      <template #footer>
        <UiButton
          v-if="accounts.enrollment.value?.value.status === 'pending' && !hostAvailable(accounts.enrollment.value.host)"
          variant="secondary"
          :loading="state.kind === 'loading'"
          @click="refresh"
        >
          Refresh
        </UiButton>
        <UiButton
          v-if="accounts.enrollment.value?.value.status === 'pending' && hostAvailable(accounts.enrollment.value.host)"
          variant="secondary"
          :loading="accounts.busy.value[accounts.enrollment.value.host]"
          @click="accounts.complete()"
        >
          Check sign-in
        </UiButton>
        <UiButton
          variant="ghost"
          :disabled="!!accounts.enrollment.value && accounts.busy.value[accounts.enrollment.value.host]"
          @click="accounts.cancel()"
        >
          {{ accounts.enrollment.value?.value.cleanup_pending ? 'Retry cleanup' : accounts.enrollment.value?.value.status === 'pending' ? 'Cancel' : 'Close' }}
        </UiButton>
      </template>
    </UiDialog>
  </section>
</template>

<style scoped>
.host-section { container: allowances / inline-size; min-width: 0; padding: 10px 12px 12px; display: flex; flex-direction: column; border-radius: var(--radius); background: var(--panel); }
.allow-head, .allow-title, .allow-controls, .warning, .checked { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px; }
.allow-head, .warning { justify-content: space-between; }
.allow-head { padding-inline: 4px 0; }
.allow-title h2 { font-size: 16px; font-weight: 550; letter-spacing: -.025em; }
.connected-count { display: flex; align-items: center; gap: 5px; color: var(--muted); font-size: 12px; }
.connected-count i { width: 6px; height: 6px; border-radius: 50%; background: var(--faint); }
.connected-count i.online { background: var(--chart-green); }
.allow-controls { gap: 4px; }
.checked { color: var(--muted); font-size: 12px; min-height: 18px; gap: 0 4px; margin: 0 4px 8px; }
.zone { margin-left: auto; }
.zone-short { display: none; }
.warning { color: var(--amber); font-size: 13px; margin-bottom: 8px; }
.host-grid {
  --tool-header: 26px;
  --tool-window: 53px;
  --tool-pad: 7px;
  --tool-gap: 4px;
  --compact: 26px;
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; align-content: start;
}
.host-card { min-width: 0; }
.host-card.wide { grid-column: 1 / -1; }
.absent-tools { padding: 8px 4px 0; border-top: 1px solid var(--line); }
.host-grid + .absent-tools { margin-top: 10px; }
.absent-tools p { color: var(--muted); font-size: 12px; margin-bottom: 5px; }
.absent-tools .host-grid { row-gap: 3px; }
.absent-tools:not(.all-absent) :deep(.inspect-icon) { display: none; }
.all-absent .host-grid { grid-template-columns: 1fr; }
.all-absent .host-card { padding-block: 4px; }
.placeholder { display: grid; align-content: center; padding: var(--tool-pad); gap: 12px; min-height: calc(2 * var(--tool-pad) + var(--tool-header) + var(--tool-gap) + var(--tool-window)); background: var(--soft); border-radius: 14px; }
.placeholder.large { min-height: calc(2 * var(--tool-pad) + var(--tool-header) + var(--tool-gap) + 2 * var(--tool-window) + 4px); }
.placeholder.compact { min-height: var(--compact); }
@container allowances (width < 460px) {
  .device { order: 2; }
  .allow-title { gap: 6px; }
}
@container allowances (width < 400px) {
  .device { display: none; }
}
@container allowances (340px <= width < 400px) {
  .zone-name { display: none; }
  .zone-short { display: inline; }
}
@container allowances (width < 302px) {
  .host-grid { grid-template-columns: minmax(0, 1fr); }
}
@container allowances (302px <= width < 380px) {
  /* The model scope and elapsed reset caption each get a line above the clock. */
  .host-grid { --tool-window: 77px; }
}
@container allowances (width < 340px) {
  .allow-head { min-height: 2lh; }
  .allow-title { flex-direction: column; align-items: start; gap: 0; }
  .zone { margin-left: 0; flex-basis: 100%; }
  .checked { min-height: 36px; }
}
@media (max-width: 740px), (pointer: coarse) {
  .host-grid { --tool-header: 36px; --compact: 36px; }
}
</style>
