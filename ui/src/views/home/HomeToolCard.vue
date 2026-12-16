<script setup lang="ts">
import { computed } from 'vue'
import type { SchemaHostSubscription } from '@/api'
import { executionStatus } from '@/components/domain/agentSelection'
import { UiBadge, UiDropdownMenu, UiIcon, UiIconButton, UiSkeleton } from '@/components/ui'
import type { DesktopMcpHostStatus } from '@/lib/desktop'
import { agentHostLogo, agentHostPresentation } from './agentHostPresentation'
import HomeAccountEmail from './HomeAccountEmail.vue'
import type { useHomeHostAccounts } from './useHomeHostAccounts'

const props = defineProps<{
  host: DesktopMcpHostStatus
  name: string
  reading?: SchemaHostSubscription | null
  windows: number
  pending: boolean
  accounts: ReturnType<typeof useHomeHostAccounts>
  picker: boolean
  detail?: boolean
}>()
defineEmits<{ inspect: [] }>()
const key = computed(() => props.host.host_key)
const status = computed(() => agentHostPresentation(props.host))
const meters = computed(() => props.reading?.meters ?? [])
function scopeLabel(scope: string) {
  if (props.detail) return scope
  // A repeated window adds no information unless the bucket distinguishes siblings.
  const label = scope.replace(/^([^·]+ · ([^·]+)) · \2 Limit Remaining \([^()]+\)$/, '$1')
  if (label === scope) return scope
  const shared = meters.value.some(({ scope: other }) =>
    other !== scope && (other === label || other.startsWith(label + ' · ')))
  return shared ? scope : label
}
const compact = computed(() => !meters.value.length && !props.pending)
const note = computed(() => {
  if (status.value.state === 'connected') return ''
  if (key.value === 'hermes' && props.host.message?.includes('Choose a profile')) return 'Choose a profile'
  return props.host.repair || props.host.message
})
const execution = computed(() => executionStatus(props.host))
const caption = computed(() => {
  const plan = props.reading?.plan || (meters.value.length ? 'Plan unavailable' : '')
  const cli = execution.value
  return [plan, cli, compact.value && !props.windows && !note.value ? 'No allowance reported' : ''].filter(Boolean).join(' · ')
})
const options = computed(() => {
  const rows = props.accounts.hosts.value[key.value]?.accounts ?? []
  return rows.map(account => {
    const peers = rows.filter(row => row.email === account.email)
    const ordinal = peers.length > 1 ? '#' + (peers.indexOf(account) + 1) : ''
    return { ...account, ordinal }
  })
})
const selected = computed(() => options.value.find(row => row.account_ref === props.accounts.currentRef(key.value)))
const email = computed(() => {
  if (!selected.value) return 'Choose account'
  const { ordinal, email } = selected.value
  return ordinal ? ordinal + ' ' + email : email
})
const accountLabel = computed(() => {
  const value = email.value
  if (selected.value?.ordinal && !props.detail) return value.split('@')[0]!
  const local = value.split('@')[0]
  const matches = props.accounts.hosts.value[key.value]?.accounts.filter(row => row.email.split('@')[0] === local)
  return local && matches?.length === 1 && !props.detail ? local : value
})
const busy = computed(() => props.accounts.busy.value[key.value])
const switching = computed(() => props.accounts.switching.value[key.value])
const menu = computed(() => {
  const host = key.value
  return [
    ...options.value.map(account => ({
      key: account.account_ref, label: account.ordinal ? account.email + ' · ' + account.ordinal : account.email,
      shortcut: account.account_ref === props.accounts.currentRef(host) ? 'Current' : undefined,
      disabled: busy.value,
      onSelect: () => { void props.accounts.select(host, account.account_ref) },
    })),
    { key: 'add', label: 'Add account', disabled: busy.value || !!props.accounts.enrollment.value,
      onSelect: () => { void props.accounts.add(host) } },
  ]
})
const body = document.body
const pacific = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/Los_Angeles', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
})
function reset(at: string | null) {
  const timestamp = at ? Date.parse(at) : NaN
  return Number.isFinite(timestamp) ? pacific.format(Math.round(timestamp / 60_000) * 60_000) : null
}
const percent = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 })
function share(value: number) {
  if (value > 0 && value < 0.01) return '<0.01%'
  if (value < 100 && value > 99.99) return '>99.99%'
  return percent.format(value) + '%'
}
function fill(remaining: number, part: number) {
  return Math.max(0, Math.min(1, remaining * 0.4 - part + 1)) * 100 + '%'
}
</script>

<template>
  <article
    class="app-cell"
    :class="{ compact, detail }"
  >
    <header :class="{ metered: windows && !compact }">
      <div class="identity">
        <span class="tool-symbol">
          <img
            :src="agentHostLogo(host)"
            alt=""
            :width="compact && !detail ? 21 : 30"
          >
          <span
            v-if="!compact"
            class="availability"
            :class="status.tone"
            :title="status.label"
          />
        </span>
        <div class="identity-copy">
          <h3>{{ name }}</h3>
          <small v-if="caption">{{ caption }}</small>
          <small v-if="compact && windows">Quota unavailable</small>
          <small v-if="note">{{ note }}</small>
        </div>
      </div>
      <div class="host-actions">
        <UiBadge
          v-if="detail || compact || status.state !== 'connected'"
          :tone="status.tone"
          size="sm"
          dot
        >
          {{ status.label }}
        </UiBadge>
        <span
          v-else
          class="sr-only"
        >{{ status.label }}</span>
        <UiDropdownMenu
          v-if="picker"
          :items="menu"
          :aria-label="name + ' accounts'"
          :portal-target="body"
          placement="bottom-end"
          class="account-picker"
        >
          <template #trigger="{ open, toggle }">
            <button
              type="button"
              data-dropdown-trigger
              class="focus-ring"
              aria-haspopup="menu"
              :aria-expanded="open"
              :aria-label="name + ' account: ' + email"
              :aria-busy="switching || undefined"
              :title="email"
              :disabled="busy"
              @click="toggle"
            >
              <span
                v-if="switching"
                role="status"
                class="sr-only"
              >Switching account…</span>
              <HomeAccountEmail
                :key="email"
                :email="accountLabel"
              />
              <UiIcon
                :name="switching ? 'loader' : 'chevron-down'"
                :size="14"
                class="shrink-0"
                :class="{ 'animate-spin': switching }"
              />
            </button>
          </template>
        </UiDropdownMenu>
        <UiIconButton
          v-if="!detail"
          :aria-label="'Manage ' + name"
          size="sm"
          @click="$emit('inspect')"
        >
          <UiIcon
            name="arrow-up-right"
            :size="18"
          />
        </UiIconButton>
      </div>
    </header>
    <p
      v-if="accounts.errors.value[key]"
      role="alert"
      class="text-danger-fg"
    >
      {{ accounts.errors.value[key] }}
    </p>
    <div
      v-if="pending"
      role="status"
      class="app-limits"
    >
      <span class="sr-only">Checking quota…</span>
      <div
        v-for="n in windows"
        :key="n"
        class="app-meter"
      >
        <UiSkeleton width="48%" />
        <UiSkeleton
          class="mt-2"
          height="18px"
        />
      </div>
    </div>
    <div
      v-else-if="meters.length"
      class="app-limits"
    >
      <div
        v-for="(meter, index) in meters"
        :key="index"
        class="app-meter"
        :class="{ low: meter.remaining_percent < 10, empty: meter.remaining_percent === 0 }"
      >
        <div class="meter-heading">
          <span :title="meter.scope">{{ scopeLabel(meter.scope) }}</span>
          <span class="reset">
            <UiIcon
              name="clock"
              :size="14"
            />
            <span v-if="reset(meter.resets_at)">Resets <time :datetime="meter.resets_at!">{{ reset(meter.resets_at) }}</time></span>
            <span v-else>Reset unavailable</span>
          </span>
        </div>
        <div class="meter-value">
          <strong>{{ share(meter.remaining_percent) }} <em>left</em></strong>
          <div
            role="meter"
            :aria-label="name + ' ' + meter.scope + ' allowance remaining'"
            aria-valuemin="0"
            aria-valuemax="100"
            :aria-valuenow="meter.remaining_percent"
            :aria-valuetext="share(meter.remaining_percent) + ' left'"
            class="segments"
          >
            <i
              v-for="n in 40"
              :key="n"
              :style="{ '--fraction': fill(meter.remaining_percent, n) }"
            />
          </div>
          <span>{{ share(100 - meter.remaining_percent) }} used</span>
        </div>
      </div>
    </div>
    <p
      v-else-if="detail && !windows"
      class="text-fg-muted"
    >
      This tool does not report an allowance.
    </p>
    <p
      v-if="detail && host.message && host.message !== note && host.message !== status.label"
      class="text-fg-muted"
    >
      {{ host.message }}
    </p>
  </article>
</template>

<style scoped>
.app-cell {
  display: flex;
  flex-direction: column;
  min-width: 0;
  height: 100%;
  padding: var(--tool-inset, 14px);
  gap: 13px;
  border-radius: var(--radius);
  background: var(--panel);
  overflow-wrap: anywhere;
  container: limit / inline-size;
  font-size: 13px;
}
.app-cell.compact { padding-block: 9px; border-radius: 16px; }
.app-cell.detail { padding: 0; height: auto; gap: 20px; }
header, .identity, .host-actions, .meter-heading, .reset, .meter-value { display: flex; align-items: center; gap: 8px; }
header { justify-content: space-between; gap: 10px; }
header.metered { min-height: var(--tool-header, 38px); }
header.metered .identity { align-self: flex-start; }
.identity { gap: 12px; min-width: 0; }
h3 { font-size: 16px; letter-spacing: -.025em; font-weight: 565; line-height: 1.25; }
small { display: block; font-size: 12px; line-height: 1.4; margin-top: 2px; color: var(--muted); }
.tool-symbol { flex: none; position: relative; }
img { border-radius: 6px; }
.availability { background: var(--faint); width: 12px; height: 12px; border-radius: 50%; position: absolute; right: -4px; bottom: -3px; border: 2px solid var(--panel); }
.availability.success { background: var(--chart-green); }
.availability.warning, .availability.danger { background: var(--orange); }
.host-actions { flex: none; gap: 7px; }
.account-picker { width: clamp(106px, 32cqw, 146px); }
.host-actions button { background: var(--soft); border-radius: 99px; min-height: 32px; min-width: 32px; }
.host-actions button:hover { background: var(--hover); }
.account-picker button { display: flex; width: 100%; min-width: 80px; justify-content: space-between; align-items: center; gap: 5px; padding-inline: 10px; font-size: 12px; max-width: 100%; }
.detail .account-picker { width: min(310px, 100%); }
.detail header, .compact header, .host-actions:has(.ui-badge):has(.account-picker) { flex-wrap: wrap; }
.detail .host-actions { max-width: 100%; }
.compact .identity-copy { display: flex; align-items: baseline; gap: 2px 10px; flex-wrap: wrap; }
.compact .identity h3 { font-size: 14px; }
.compact small { margin-top: 0; }
.app-limits { background: var(--soft); border-radius: 14px; padding-inline: clamp(12px, 2.65cqw, 18px); display: grid; flex: 1; }
.app-meter { display: grid; align-content: center; padding-block: 12px; min-height: var(--tool-window, 74px); --fill: var(--chart-green); }
.app-meter + .app-meter { border-top: 1px solid var(--line-strong); }
.meter-heading { flex-wrap: wrap; justify-content: space-between; font-size: 13.5px; font-weight: 520; margin-bottom: 6px; line-height: 1.35; }
/* A second line for a narrow reset fits the same centered row as its skeleton.
   Longer or unfamiliar scopes can still wrap and grow naturally. */
.app-cell:not(.detail) .app-meter { padding-block: 4px; }
.app-cell:not(.detail) .meter-heading { row-gap: 0; line-height: 1.25; }
.reset, .meter-value > span { font-size: 12px; color: var(--muted); font-weight: 440; }
.reset { gap: 6px; }
.meter-value { display: grid; grid-template-columns: minmax(90px, max-content) minmax(0, 1fr) minmax(76px, max-content); gap: 13px; line-height: 1.25; font-variant-numeric: tabular-nums; }
.meter-value strong { font-size: 21.5px; font-weight: 570; letter-spacing: -.035em; white-space: nowrap; }
.meter-value em { font-style: normal; letter-spacing: -.01em; font-size: 13px; font-weight: 490; }
.meter-value > span { text-align: right; }
.segments { display: flex; gap: clamp(1px, .43cqw, 3px); width: 100%; height: 18px; }
.segments i { flex: 1; background: var(--line-strong); border-radius: 3px; overflow: hidden; }
.segments i::before { display: block; content: ''; width: var(--fraction); height: 100%; background: var(--fill); }
.low { --fill: var(--orange); }
.low strong { color: var(--accent); }
.low:not(.empty) .segments i:first-child::before { min-width: 1px; }
@container limit (max-width: 515px) {
  .compact .identity-copy { display: grid; }
  .meter-value { grid-template-columns: minmax(79px, max-content) minmax(0, 1fr) minmax(69px, max-content); gap: 9px; }
  .meter-value strong { font-size: 19px; }
  .meter-value em { font-size: 12px; }
  h3 { font-size: 15px; }
  small { font-size: 11.5px; }
  .account-picker button { font-size: 11.5px; padding-inline: 9px; }
}
@container limit (max-width: 383px) {
  .host-actions { gap: 4px; }
  .meter-value { grid-template-columns: minmax(74px, max-content) minmax(0, 1fr) minmax(64px, max-content); gap: 6px; }
  .meter-value > span, .reset { font-size: 11px; }
  .meter-value strong { font-size: 18px; }
  .meter-heading { font-size: 12.5px; gap: 3px; }
  .segments { gap: 1px; height: 16px; }
  small { font-size: 11px; }
}
@container limit (max-width: 320px) {
  header { flex-wrap: wrap; }
  header.metered:not(:has(.account-picker)) { min-height: 38px; }
  .host-actions { margin-left: auto; }
  .account-picker { width: min(165px, 100%); }
}
@container limit (max-width: 302px) {
  .meter-value { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 7px; }
  .segments { order: 3; min-width: 100%; height: 14px; }
  .reset { gap: 4px; }
}
</style>
