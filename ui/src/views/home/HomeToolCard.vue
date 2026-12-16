<script setup lang="ts">
import { computed } from 'vue'
import type { SchemaHostSubscription } from '@/api'
import { executionStatus } from '@/components/domain/agentSelection'
import { UiBadge, UiDropdownMenu, UiIcon, UiSkeleton } from '@/components/ui'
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
  previousTime?: string | null
  detecting?: boolean
  detail?: boolean
}>()
defineEmits<{ inspect: [] }>()
const key = computed(() => props.host.host_key)
const status = computed(() => props.detecting
  ? { label: 'Checking connection…', state: 'checking', tone: 'neutral' as const }
  : agentHostPresentation(props.host))
const meters = computed(() => props.reading?.meters ?? [])
function concise(scope: string) {
  // Only shorten the repeated window format. Raw bucket identifiers may
  // distinguish two readings, even when the model and window are identical.
  const label = scope.replace(/^([^·]+ · ([^·]+)) · \2 Limit Remaining \([^()]+\)$/, '$1')
  return label === scope ? scope : label.replace(/ models(?= · )/i, '').replace(' and ', ' & ')
}
function scopeLabel(scope: string) {
  if (props.detail) return scope
  const label = concise(scope)
  const shared = label !== scope && meters.value.some(({ scope: other }) =>
    other !== scope && (concise(other) === label || other.startsWith(label + ' · ')))
  return shared ? scope : label
}
const compact = computed(() => !meters.value.length && !props.pending)
const note = computed(() => {
  if (props.detecting || status.value.state === 'connected') return ''
  if (key.value === 'hermes' && props.host.message?.includes('Choose a profile')) return 'Choose a profile'
  return props.host.repair || props.host.message
})
const execution = computed(() => executionStatus(props.host))
const caption = computed(() => {
  const plan = props.reading?.plan || (meters.value.length ? 'Plan unavailable' : '')
  const cli = !props.detecting && execution.value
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
function resetLabel(at: string | null) {
  return at && Date.parse(at) < Date.now() ? 'Reset was' : 'Resets'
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
    :class="{ compact, detail, overview: !detail, detecting }"
  >
    <header :class="{ metered: windows && !compact }">
      <div class="identity">
        <component
          :is="detail ? 'span' : 'button'"
          class="tool-symbol focus-ring"
          :type="detail ? undefined : 'button'"
          :aria-label="detail ? undefined : 'Manage ' + name"
          :title="detail ? undefined : 'Manage ' + name + ' · ' + status.label"
          @click="!detail && $emit('inspect')"
        >
          <img
            :src="agentHostLogo(host)"
            alt=""
            :width="detail ? 30 : 18"
          >
          <span
            class="availability"
            :class="status.tone"
            :title="status.label"
          />
        </component>
        <div class="identity-copy">
          <h3>{{ name }}</h3>
          <small
            v-if="caption"
            :class="{ 'sr-only': !detail }"
          >{{ caption }}</small>
          <small v-if="compact && windows">Quota unavailable</small>
          <small
            v-if="note"
            :class="{ 'sr-only': !detail }"
          >{{ note }}</small>
        </div>
      </div>
      <div class="host-actions">
        <UiBadge
          v-if="detail"
          :tone="status.tone"
          size="sm"
          dot
        >
          {{ status.label }}
        </UiBadge>
        <span
          v-else
          :class="!picker && !detecting && !compact && status.state !== 'connected' ? 'tool-status' : 'sr-only'"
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
                v-if="!detail"
                :key="email"
                :email="accountLabel"
              />
              <span v-else>{{ email }}</span>
              <UiIcon
                :name="switching ? 'loader' : 'chevron-down'"
                :size="14"
                class="shrink-0"
                :class="{ 'animate-spin': switching }"
              />
            </button>
          </template>
        </UiDropdownMenu>
      </div>
    </header>
    <p
      v-if="previousTime"
      class="previous"
      role="status"
    >
      Previous · {{ previousTime }}
    </p>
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
        class="app-meter waiting"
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
            <span v-if="reset(meter.resets_at)">
              <span :class="{ 'reset-label': resetLabel(meter.resets_at) === 'Resets' }">{{ resetLabel(meter.resets_at) + ' ' }}</span>
              <time :datetime="meter.resets_at!">{{ reset(meter.resets_at) }}</time>
            </span>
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
            :aria-valuetext="share(meter.remaining_percent) + ' left, ' + share(100 - meter.remaining_percent) + ' used'"
            class="segments"
          >
            <i
              v-for="n in 40"
              :key="n"
              :style="{ '--fraction': fill(meter.remaining_percent, n) }"
            />
          </div>
          <span :class="{ 'sr-only': !detail }">{{ share(100 - meter.remaining_percent) }} used</span>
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
      v-if="detail && !detecting && host.message && host.message !== note && host.message !== status.label"
      class="text-fg-muted"
    >
      {{ host.message }}
    </p>
  </article>
</template>

<style scoped>
.app-cell {
  display: flex; flex-direction: column; min-width: 0; height: 100%; padding: var(--tool-pad, 8px) 10px;
  gap: var(--tool-gap, 4px); background: var(--soft); border-radius: 14px;
  container: limit / inline-size; overflow-wrap: anywhere; font-size: 13px;
}
.overview.compact { padding-block: 0; background: transparent; justify-content: center; }
.detail { padding: 0; background: transparent; height: auto; gap: 20px; }
header, .identity, .host-actions, .meter-heading, .reset, .meter-value { display: flex; align-items: center; gap: 8px; }
header { justify-content: space-between; gap: 6px; min-height: var(--tool-header, 38px); }
.identity { position: relative; flex: none; min-width: 0; max-width: 100%; gap: 6px; }
h3 { font-size: 14px; letter-spacing: -.025em; font-weight: 555; line-height: 1.25; }
small, .previous { font-size: 12px; line-height: 1.35; color: var(--muted); }
small:not(.sr-only) { display: block; }
.previous { color: var(--amber); }
.tool-symbol { display: flex; align-items: center; min-height: var(--tool-header, 32px); flex: none; border-radius: 6px; }
.overview .tool-symbol::after { content: ''; position: absolute; inset: 0; border-radius: 6px; }
.overview .tool-symbol:focus-visible::after { outline: 2px solid currentColor; }
.overview .identity:has(.tool-symbol:hover) h3 { text-decoration: underline; text-underline-offset: 3px; }
img { border-radius: 5px; }
.availability { background: var(--faint); width: 9px; height: 9px; border-radius: 50%; position: absolute; left: 12px; top: calc(50% + 2px); border: 2px solid var(--soft); }
.availability.success { background: var(--chart-green); }
.availability.warning, .availability.danger { background: var(--orange); }
.host-actions { min-width: 0; gap: 7px; }
.account-picker { min-width: min(36px, 100%); max-width: 100%; }
.account-picker button { display: flex; align-items: center; gap: 3px; padding-inline: 4px; border-radius: 7px; width: 100%; min-height: var(--tool-header, 32px); max-width: 100%; font-size: 12px; color: var(--muted); }
.account-picker button:hover { background: var(--hover); }
.tool-status { font-size: 12px; color: var(--muted); text-align: right; }
.compact header, .detail header, .host-actions:has(.ui-badge) { flex-wrap: wrap; }
.compact header { gap: 0 5px; }
.overview.compact h3 { font-size: 13px; }
.detail .identity { gap: 12px; }
.detail h3 { font-size: 16px; }
.detail .availability { left: 22px; top: calc(50% + 7px); width: 12px; height: 12px; border-color: var(--panel); }
.detail .account-picker button { padding-inline: 10px; background: var(--soft); text-align: left; }
.detail .account-picker button:hover { background: var(--hover); }
.app-limits { display: grid; flex: 1; }
.app-meter { display: grid; align-content: center; min-height: var(--tool-window, 74px); --fill: var(--chart-green); font-variant-numeric: tabular-nums; }
.reset, .meter-value > span { font-size: 12px; color: var(--muted); font-weight: 440; }
.reset { gap: 6px; }
.meter-value { display: grid; grid-template-columns: minmax(90px, max-content) minmax(0, 1fr) minmax(76px, max-content); gap: 13px; line-height: 1.25; }
.meter-value strong { font-size: 21.5px; font-weight: 570; letter-spacing: -.035em; white-space: nowrap; }
.meter-value em { font-style: normal; letter-spacing: -.01em; font-size: 13px; font-weight: 490; }
.meter-value > span { text-align: right; }
.segments { display: flex; gap: clamp(1px, .43cqw, 3px); width: 100%; height: 18px; }
.segments i { flex: 1; background: var(--line-strong); border-radius: 3px; overflow: hidden; }
.segments i::before { display: block; content: ''; width: var(--fraction); height: 100%; background: var(--fill); }
.low { --fill: var(--orange); }
.low strong { color: var(--accent); }
.low:not(.empty) .segments i:first-child::before { min-width: 1px; }
.overview .app-meter { grid-template-columns: max-content minmax(0, 1fr); align-items: center; gap: 1px 6px; font-size: 12px; line-height: 1.18; }
.overview .app-meter.waiting { grid-template-columns: minmax(0, 1fr); }
.overview .app-meter + .app-meter { margin-top: 4px; }
.overview .reset time { white-space: nowrap; }
.overview .meter-heading { display: contents; }
.overview .meter-heading > span:first-child { grid-area: 1/2; text-align: right; font-weight: 500; text-wrap: balance; }
.overview .reset { grid-column: 1 / -1; }
.overview .reset .ui-icon { display: none; }
.overview .meter-value { display: contents; }
.overview .meter-value strong { grid-area: 1/1; font-size: 20px; line-height: 1.15; }
.overview .meter-value em { font-size: 12px; }
.overview .app-meter:only-child strong { font-size: 26px; }
.overview .segments { grid-column: 1/-1; height: 6px; gap: 2px; }
.host-card:first-child .overview:not(.compact) {
  --warm: hsl(from var(--orange) h 86% 36%);
  --muted: var(--on-orange);
  --soft: var(--warm);
  --hover: color-mix(in srgb, var(--warm) 75%, var(--color-bg-provider-inverse));
  --line-strong: color-mix(in srgb, var(--on-orange) 32%, transparent);
  --accent: var(--on-orange);
  --amber: var(--on-orange);
  --color-danger-fg: var(--on-orange);
  --color-border-focus: var(--on-orange);
  color: var(--on-orange);
  background: radial-gradient(ellipse at 100% 0%, hsl(from var(--orange) h 96% 42%), transparent 48%),
    linear-gradient(155deg, var(--warm) 10%, hsl(from var(--orange) h 93% 41%));
}
.host-card:first-child .overview .app-meter { --fill: var(--on-orange); }
.host-card:first-child .overview .account-picker button:not(:hover) { background: color-mix(in srgb, var(--warm) 75%, transparent); }
.detail .app-limits { border-radius: 14px; background: var(--soft); padding-inline: clamp(12px, 2.65cqw, 18px); }
.detail .app-meter { padding-block: 12px; }
.detail .app-meter + .app-meter { border-top: 1px solid var(--line-strong); }
.detail .meter-heading { flex-wrap: wrap; justify-content: space-between; font-size: 13.5px; font-weight: 520; margin-bottom: 6px; line-height: 1.35; }
@container limit (max-width: 515px) {
  .detail .meter-value { grid-template-columns: minmax(79px, max-content) minmax(0, 1fr) minmax(69px, max-content); gap: 9px; }
  .detail .meter-value strong { font-size: 19px; }
  .detail h3 { font-size: 15px; }
}
@container limit (max-width: 383px) {
  .detail .meter-value { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 7px; }
  .detail .segments { order: 3; min-width: 100%; height: 14px; }
}
@container limit (max-width: 200px) {
  .overview .identity { gap: 5px; }
  .overview h3 { font-size: 13px; }
  .overview .account-picker button { padding-inline: 1px; }
  .overview.compact h3 { font-size: 12px; }
}
@container limit (width < 188px) {
  .overview .meter-value strong { font-size: 18px; }
  .overview .app-meter:only-child strong { font-size: 22px; }
}
@container limit (width < 172px) {
  .overview .segments { gap: 1px; }
  .overview .reset { gap: 4px; }
  .overview .reset:has(.reset-label) .ui-icon { display: block; }
  .overview .reset-label { position: absolute; width: 1px; height: 1px; clip-path: inset(50%); overflow: hidden; }
}
@container limit (max-width: 150px) {
  .overview h3 { font-size: 12px; }
  .overview .identity { flex: 0 1 auto; }
  .overview .host-actions { flex: none; max-width: 36px; }
}
/* Match the stacked window reservation in HomeAgentHostStatus. */
@container allowances (302px <= width < 380px) {
  .overview .app-meter:not(.waiting) { grid-template-columns: minmax(0, 1fr); }
  .overview .meter-heading > span:first-child { grid-area: 2/1; text-align: left; }
}
</style>
