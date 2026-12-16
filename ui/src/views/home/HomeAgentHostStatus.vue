<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onBeforeUpdate, onMounted, ref } from 'vue'
import { UiButton, UiDialog, UiIcon, UiIconButton, UiSidePanel, UiSkeleton } from '@/components/ui'
import { accountHosts, useHomeHostAccounts } from './useHomeHostAccounts'
import HomeToolCard from './HomeToolCard.vue'
import { executionAvailable } from '@/components/domain/agentSelection'

import { agentHostLabel, agentHostPresentation } from './agentHostPresentation'
import type { HostStatusState } from './useHomeAgentHostStatuses'
import type { HomeSubscriptions } from './useHomeSubscriptions'

const props = defineProps<{ project?: boolean; state: HostStatusState; summary: string; subscriptions: HomeSubscriptions }>()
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
const clock = new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit', timeZone: 'America/Los_Angeles', timeZoneName: 'short' })
const checkedTime = computed(() => {
  const time = props.subscriptions.checked_at
  return time && Number.isFinite(Date.parse(time)) ? clock.format(Date.parse(time)) : null
})
// Reserve the usual one- and two-window shapes while the *first* probe runs.
// The returned snapshot alone determines the actual windows and percentages.
const tools: Record<string, { name: string; windows: number }> = {
  codex: { name: 'Codex', windows: 1 }, grok: { name: 'Grok Build', windows: 1 },
  'claude-code': { name: 'Claude Code', windows: 2 }, antigravity: { name: 'Antigravity', windows: 2 },
}
const cards = computed(() => {
  const hosts = new Map(props.state.items.map(host => [host.host_key, host]))
  const readings = props.subscriptions.readings
  if (props.state.kind === 'error' && !props.state.denied) {
    for (const [key, reading] of Object.entries(readings)) {
      if (!hosts.has(key) && tools[key] && reading) hosts.set(key, { host_key: key, status_label: 'Status unavailable' })
    }
  }
  return [...hosts.values()].map(host => {
    const key = host.host_key
    const tool = tools[key]
    const reading = tool ? readings[key] : null
    const previous = props.subscriptions.pendingWindows?.[key]
    const windows = previous || tool?.windows || 0
    const checking = props.subscriptions.loading || props.state.kind === 'loading' || accounts.inventoryLoading.value
    const pending = !!tool && !reading && (previous !== undefined
      ? previous > 0 && checking
      : props.subscriptions.loading && !props.subscriptions.checked_at)
    return {
      host, name: tool?.name ?? agentHostLabel(host), reading, pending, windows,
      picker: accountHosts.has(key) && hostAvailable(key) && !!accounts.hosts.value[key],
    }
  }).sort((a, b) =>
    (a.pending ? a.windows : a.reading?.meters.length || Infinity) -
    (b.pending ? b.windows : b.reading?.meters.length || Infinity))
})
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
          class="text-fg-muted"
        >On this device</small>
        <span
          v-if="state.items.length"
          class="connected-count"
          :title="summary"
        >
          <i :class="{ online: connected }" />{{ connected }} connected
        </span>
      </div>
      <div class="allow-controls">
        <small role="status">
          <span v-if="pending">{{ checkedTime ? 'Refreshing…' : 'Checking tools…' }}</span>
          <template v-else-if="checkedTime">Checked <time :datetime="subscriptions.checked_at!">{{ checkedTime }}</time></template>
          <span v-else>Last check unavailable</span>
          <span class="zone">Resets in Pacific time</span>
        </small>
        <UiIconButton
          aria-label="Refresh AI tools"
          :loading="pending"
          @click="refresh"
        >
          <UiIcon name="refresh" />
          <span class="sr-only">Refresh</span>
        </UiIconButton>
        <UiButton
          variant="primary"
          icon-left="settings"
          @click="manage = true"
        >
          Manage tools
        </UiButton>
      </div>
    </div>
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
      v-if="state.kind === 'loading' && !cards.length"
      class="host-grid"
      aria-hidden="true"
    >
      <li
        v-for="slot in 6"
        :key="slot"
        class="placeholder"
        :class="{ large: slot === 3 || slot === 4, compact: slot > 4 }"
      >
        <UiSkeleton width="48%" />
        <UiSkeleton
          v-if="slot <= 4"
          width="90%"
          height="32px"
        />
      </li>
    </ul>
    <ul
      v-else-if="cards.length"
      class="host-grid"
    >
      <li
        v-for="card in cards"
        :key="card.host.host_key"
        :aria-label="card.name"
        class="host-card"
      >
        <HomeToolCard
          v-bind="card"
          :accounts="accounts"
          @inspect="inspect(card.host.host_key)"
        />
      </li>
    </ul>
    <p
      v-else-if="!warning"
      class="text-fg-muted"
    >
      No AI tools reported by this installation.
    </p>
    <UiSidePanel
      v-model="manage"
      title="AI tool connections"
      :description="summary"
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
          {{ agentHostPresentation(card.host).label }}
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
      :description="(checkedTime ? 'Checked ' + checkedTime + ' · ' : '') + 'Resets in Pacific time'"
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
.host-section { display: grid; gap: 14px; container: allowances / inline-size; }
.allow-head, .allow-title, .allow-controls, .warning { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.allow-head, .warning { justify-content: space-between; row-gap: 8px; }
.allow-title h2 { font-size: 20px; font-weight: 550; line-height: 1.25; letter-spacing: -.025em; }
.connected-count { display: flex; align-items: center; gap: 6px; white-space: nowrap; color: var(--muted); font-size: 12.5px; }
.connected-count i { border-radius: 100%; width: 6px; height: 6px; background: var(--faint); }
.connected-count i.online { background: var(--chart-green); }
.allow-controls { gap: 8px; }
.allow-controls .ui-button--icon { background: var(--panel); width: 35px; height: 35px; }
.allow-controls .ui-button[data-variant=primary] { min-height: 35px; padding-inline: 14px; font-size: 13px; }
.allow-controls small { color: var(--muted); font-size: 12px; margin-right: 4px; }
.zone::before { content: ' · '; }
.host-grid {
  --tool-header: 38px;
  --tool-window: 74px;
  --tool-inset: clamp(14px, 1.28cqw, 20px);
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: clamp(11px, 1.05cqw, 16px) var(--space); }
.placeholder { display: grid; align-content: center; padding: 14px; gap: 20px; height: calc(2 * var(--tool-inset) + var(--tool-header) + 13px + var(--tool-window)); background: var(--panel); border-radius: var(--radius); }
.placeholder.large { height: calc(2 * var(--tool-inset) + var(--tool-header) + 13px + 2 * var(--tool-window)); }
.placeholder.compact { height: 54px; }
/* The same header and row geometry carries through detection, native account
   discovery and the first quota probe. Narrow labels use an extra line. */
@container allowances (min-width: 1090px) {
  .host-grid { --tool-header: 39px; --tool-window: 76px; }
  .placeholder.compact { height: 50px; }
}
@container allowances (708px <= width <= 836px) or (max-width: 411px) {
  .host-grid { --tool-header: 52px; }
}
@container allowances (max-width: 348px) {
  .host-grid { --tool-header: 83px; }
  .placeholder.large:nth-child(4) { --tool-header: 38px; }
  .placeholder.compact { height: 99px; }
}
@container allowances (max-width: 330px) {
  .host-grid { --tool-window: 90px; }
}
.warning { color: var(--amber); font-size: 13px; }
@container allowances (max-width: 805px) {
  .zone { display: block; font-size: 11px; }
  .zone::before { content: none; }
}
@container allowances (max-width: 707px) {
  .host-grid { grid-template-columns: minmax(0, 1fr); }
  .allow-title { justify-content: space-between; width: 100%; }
  .allow-controls { width: 100%; }
  .allow-controls small { flex: 1; }
}
@container allowances (max-width: 455px) {
  .allow-title { gap: 4px 8px; }
  .allow-title h2 { font-size: 17px; }
  .connected-count { font-size: 11.5px; }
  .allow-controls { gap: 5px; }
  .allow-controls small { margin: 0; font-size: 11.5px; }
  .allow-controls .ui-button[data-variant=primary] { padding-inline: 10px; font-size: 12px; }
}
</style>
