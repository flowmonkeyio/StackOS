<script setup lang="ts">
import { computed, onBeforeUpdate, ref, useId } from 'vue'
import type { SchemaHostSubscription } from '@/api'
import { executionStatus } from '@/components/domain/agentSelection'
import { UiBadge, UiButton, UiCheckbox, UiDialog, UiDropdownMenu, UiIcon, UiSkeleton } from '@/components/ui'
import type { DesktopMcpHostStatus } from '@/lib/desktop'
import { agentHostLogo, agentHostPresentation } from './agentHostPresentation'
import AllowanceLiquid from './AllowanceLiquid.vue'
import HomeAccountEmail from './HomeAccountEmail.vue'
import type { RemoveAccountRequest, useHomeHostAccounts } from './useHomeHostAccounts'

const props = defineProps<{
  host: DesktopMcpHostStatus
  name: string
  reading?: SchemaHostSubscription | null
  windows: number
  pending: boolean
  accounts: ReturnType<typeof useHomeHostAccounts>
  picker: boolean
  previous?: { at: string; time: string } | null
  compact: boolean
  absent: boolean
  wide?: boolean
  detecting?: boolean
  detail?: boolean
}>()
defineEmits<{ inspect: [] }>()
const key = computed(() => props.host.host_key)
const status = computed(() => props.detecting
  ? { label: 'Checking connection…', state: 'checking', tone: 'neutral' as const }
  : agentHostPresentation(props.host))
const meters = computed(() => props.reading?.meters ?? [])
const cachedLabel = computed(() => props.previous ? 'Cached quota from ' + props.previous.time : undefined)
const hoveredMeter = ref<number | null>(null)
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
const note = computed(() => {
  if (props.detecting || status.value.state === 'connected') return ''
  if (key.value === 'hermes' && props.host.message?.includes('Choose a profile')) return 'Choose a profile'
  return props.host.repair || props.host.message
})
const execution = computed(() => executionStatus(props.host))
const caption = computed(() => {
  const plan = props.reading?.plan || (meters.value.length ? 'Plan unavailable' : '')
  const cli = !props.detecting && execution.value
  return [plan, cli, props.compact && !props.windows && !note.value ? 'No allowance reported' : ''].filter(Boolean).join(' · ')
})
const options = computed(() => {
  const rows = props.accounts.hosts.value[key.value]?.accounts ?? []
  return rows.map(account => {
    const peers = rows.filter(row => row.email === account.email)
    const ordinal = peers.length > 1 ? '#' + (peers.indexOf(account) + 1) : ''
    return { ...account, ordinal, label: ordinal ? account.email + ' · ' + ordinal : account.email }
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
const removalId = useId()
const removal = ref<{ label: string; request: RemoveAccountRequest } | null>(null)
onBeforeUpdate(() => {
  if (removal.value && (!props.picker || removal.value.request.host_key !== key.value || props.accounts.enrollment.value)) {
    removal.value = null
  }
})

function beginRemoval(account: string, label: string) {
  const host = key.value
  const state = props.accounts.hosts.value[host]
  if (!state || busy.value || props.accounts.enrollment.value) return
  // Keep the exact target and scope the user saw, even across a background refresh.
  removal.value = {
    label,
    request: {
      host_key: host, account_ref: account, expected_revision: state.desired.revision,
      expected_current: props.accounts.removalCurrentRef(host) === account, sign_out_native: false,
    },
  }
}
async function confirmRemoval() {
  if (!removal.value || busy.value) return
  await props.accounts.removeAccount(removal.value.request)
  removal.value = null
}

const menu = computed(() => {
  const host = key.value
  const disabled = busy.value || !!props.accounts.enrollment.value
  return [
    ...options.value.map(account => ({
      key: account.account_ref, label: account.label,
      shortcut: account.account_ref === props.accounts.currentRef(host) ? 'Current' : undefined,
      disabled: busy.value,
      onSelect: () => { void props.accounts.select(host, account.account_ref) },
      secondary: {
        label: 'Remove ' + account.label + ' from ' + props.name, icon: 'trash', tone: 'danger' as const, disabled,
        onSelect: () => beginRemoval(account.account_ref, account.label),
      },
    })),
    { key: 'add', label: 'Add account', disabled, onSelect: () => { void props.accounts.add(host) } },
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
</script>

<template>
  <article
    class="app-cell"
    :class="{ compact, detail, overview: !detail, detecting, absent, wide, historical: previous }"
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
          <small v-if="compact && windows && (detail || status.state === 'connected')">Quota unavailable</small>
          <small v-else-if="compact && !detail && !absent">{{ status.label }}</small>
          <small
            v-if="note"
            :class="{ 'sr-only': !detail }"
          >{{ note }}</small>
        </div>
        <UiIcon
          v-if="absent && !detail"
          name="chevron-right"
          class="inspect-icon"
          :size="14"
        />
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
          v-else-if="!compact || absent || (windows && status.state === 'connected')"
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
      v-if="detail && previous"
      class="previous"
      role="status"
    >
      <UiIcon
        name="clock"
        :size="13"
      />
      <span>
        No new quota reading. Last read <time :datetime="previous.at">{{ previous.time }}</time>
      </span>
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
        :class="{ low: meter.remaining_percent < 10 }"
        @pointerenter="hoveredMeter = $event.pointerType === 'touch' ? null : index"
        @pointerleave="hoveredMeter = null"
        @pointercancel="hoveredMeter = null"
      >
        <div class="meter-heading">
          <span :title="meter.scope">{{ scopeLabel(meter.scope) }}</span>
          <span class="reset">
            <UiIcon
              name="clock"
              :size="14"
            />
            <span
              v-if="!detail && reset(meter.resets_at) && resetLabel(meter.resets_at) === 'Reset was'"
              :title="'Reset was ' + reset(meter.resets_at)"
            >
              <span aria-hidden="true">Reset passed</span>
              <span class="sr-only">Reset was <time :datetime="meter.resets_at!">{{ reset(meter.resets_at) }}</time></span>
            </span>
            <span v-else-if="reset(meter.resets_at)">
              <span :class="{ 'reset-label': resetLabel(meter.resets_at) === 'Resets' }">{{ resetLabel(meter.resets_at) + ' ' }}</span>
              <time :datetime="meter.resets_at!">{{ reset(meter.resets_at) }}</time>
            </span>
            <span v-else>Reset unavailable</span>
          </span>
        </div>
        <div class="meter-value">
          <strong>{{ share(meter.remaining_percent) }} <em>
            <span class="remaining-label">left</span>
            <span
              v-if="previous && !detail"
              class="cached-reading"
              role="img"
              :title="cachedLabel"
              :aria-label="cachedLabel"
            >
              <UiIcon
                name="clock"
                :size="13"
              />
            </span>
          </em></strong>
          <div
            role="meter"
            :aria-label="name + ' ' + meter.scope + ' allowance remaining'"
            aria-valuemin="0"
            aria-valuemax="100"
            :aria-valuenow="meter.remaining_percent"
            :aria-valuetext="share(meter.remaining_percent) + ' left, ' + share(100 - meter.remaining_percent) + ' used'"
            class="level"
          >
            <AllowanceLiquid
              :identity="key + '/' + meter.scope"
              :remaining="meter.remaining_percent"
              :hovered="hoveredMeter === index"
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
    <UiDialog
      v-if="picker"
      :model-value="!!removal"
      title="Remove account"
      :described-by="removalId"
      size="sm"
      :hide-close="busy"
      :static-backdrop="busy"
      :no-escape="busy"
      @close="removal = null"
    >
      <p
        v-if="removal"
        :id="removalId"
        class="text-sm [overflow-wrap:anywhere]"
      >
        Remove <strong>{{ removal.label }}</strong> from {{ name }} in StackOS?
        You can add it again later.
      </p>
      <UiCheckbox
        v-if="removal?.request.expected_current"
        v-model="removal.request.sign_out_native"
        :label="'Also sign out of ' + name + ' on this Mac'"
        :disabled="busy"
        class="mt-4"
      />
      <p
        role="status"
        class="mt-2 text-sm text-fg-muted"
      >
        <template v-if="!removal?.request.sign_out_native">
          Any current {{ name }} session on this Mac stays signed in.
        </template>
        Other devices are unaffected.
      </p>
      <template #footer>
        <UiButton
          variant="ghost"
          :disabled="busy"
          @click="removal = null"
        >
          Cancel
        </UiButton>
        <UiButton
          variant="danger"
          :loading="busy"
          :disabled="!removal"
          @click="confirmRemoval"
        >
          Remove account
        </UiButton>
      </template>
    </UiDialog>
  </article>
</template>

<style scoped>
.app-cell {
  display: flex; flex-direction: column; min-width: 0; height: 100%; padding: var(--tool-pad, 8px) 10px;
  gap: var(--tool-gap, 4px); background: var(--soft); border-radius: 14px;
  container: limit / inline-size; overflow-wrap: anywhere; font-size: 13px;
}
.overview.compact { padding-block: 2px; background: transparent; }
.overview.absent { color: var(--muted); padding: 0; }
.overview.absent .availability { display: none; }
.overview.absent img { opacity: .72; }
.overview.absent .identity { flex: 1; }
.overview.absent .identity:hover { color: var(--text); }
.inspect-icon { margin-left: auto; pointer-events: none; }
.detail { padding: 0; background: transparent; height: auto; gap: 20px; }
header, .identity, .host-actions, .reset { display: flex; align-items: center; gap: 8px; }
header { justify-content: space-between; gap: 6px; min-height: var(--tool-header, 38px); }
.identity { position: relative; flex: none; min-width: 0; max-width: 100%; gap: 6px; }
h3 { font-size: 14px; letter-spacing: -.025em; font-weight: 555; line-height: 1.25; }
small, .previous { font-size: 12px; line-height: 1.35; color: var(--muted); }
small:not(.sr-only) { display: block; }
.previous { display: flex; align-items: center; gap: 5px; }
.overview.historical .level { filter: saturate(.3); }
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
.app-limits { display: grid; align-content: start; min-width: 0; container: limit / inline-size; }
.app-meter { display: grid; align-content: center; min-height: var(--tool-window, 74px); font-variant-numeric: tabular-nums; }
.app-meter:not(.waiting) {
  --level-size: 36px;
  grid-template-columns: var(--level-size) max-content minmax(0, 1fr);
  align-items: center; gap: 2px 9px; font-size: 12px; line-height: 1.18;
}
.meter-heading, .meter-value { display: contents; }
.meter-heading > span:first-child { grid-area: 1/3; text-align: right; font-weight: 500; text-wrap: balance; }
.reset, .meter-value > span { font-size: 12px; color: var(--muted); font-weight: 440; }
.reset { grid-area: 2/2/3/-1; gap: 5px; }
.reset time { white-space: nowrap; }
.meter-value strong { grid-area: 1/2; font-size: 20px; font-weight: 570; letter-spacing: -.035em; line-height: 1.15; white-space: nowrap; }
.meter-value em { position: relative; font-style: normal; letter-spacing: -.01em; font-size: 12px; font-weight: 490; }
/* Keep the suffix width so the scope wraps identically during a partial read. */
.overview.historical .remaining-label { opacity: 0; }
.cached-reading { position: absolute; inset: 0; display: grid; place-items: center; color: var(--muted); cursor: help; }
.level {
  grid-area: 1/1/3/2; position: relative; width: var(--level-size); aspect-ratio: 1;
  overflow: hidden; border-radius: 24%; color: var(--chart-green);
  background: color-mix(in srgb, var(--text) 4%, transparent);
}
.level::after {
  content: ''; position: absolute; inset: 0; border-radius: inherit;
  border: 1px solid color-mix(in srgb, var(--text) 22%, transparent);
}
.low strong { color: var(--amber); }
.low .level { color: color-mix(in srgb, var(--amber) 78%, var(--orange)); }
.overview .app-meter + .app-meter { margin-top: 4px; }
.overview .reset .ui-icon { display: none; }
@container allowances (width >= 302px) {
  .overview.wide {
    display: grid; grid-template-columns: minmax(108px, 39%) minmax(0, 1fr);
    grid-template-rows: auto 1fr; column-gap: 10px; align-items: start;
  }
  .overview.wide header { flex-direction: column; align-items: start; gap: 0; }
  .overview.wide .host-actions { max-width: 100%; flex-wrap: wrap; }
  .overview.wide .app-limits { grid-column: 2; grid-row: 1 / 3; }
}
.detail .app-limits { border-radius: 14px; background: var(--soft); padding-inline: clamp(12px, 2.65cqw, 18px); }
.detail .app-meter { padding-block: 14px; }
.detail .app-meter:not(.waiting) { --level-size: 42px; gap: 4px 12px; font-size: 13.5px; }
.detail .app-meter + .app-meter { border-top: 1px solid var(--line-strong); }
.detail .meter-value strong { font-size: 22px; }
.detail .meter-value > span { grid-area: 2/3; text-align: right; }
.detail .reset { grid-column-end: 3; }
@container limit (width < 383px) {
  .detail .app-meter:not(.waiting) { --level-size: 36px; gap: 3px 8px; }
  .detail .meter-value strong { font-size: 19px; }
  .detail .meter-value > span { grid-area: 1/3; }
  .detail .meter-heading > span:first-child { grid-area: 2/2/3/-1; text-align: left; }
  .detail .reset { grid-area: 3/2/4/-1; }
}
@container limit (width < 242px) {
  .overview .app-meter:not(.waiting) { --level-size: 32px; column-gap: 7px; }
  .overview .meter-value strong { font-size: 18px; }
}
@container limit (width < 212px) {
  .overview .app-meter:not(.waiting) { grid-template-columns: 32px minmax(0, 1fr); }
  .overview .meter-heading > span:first-child { grid-area: 2/2; text-align: left; line-height: 1.1; }
  .overview .reset { grid-area: 3/2; }
  .overview .level { grid-row: 1/4; }
}
@container limit (max-width: 200px) {
  .overview .identity { gap: 5px; }
  .overview h3 { font-size: 13px; }
  .overview .account-picker button { padding-inline: 1px; }
  .overview.compact h3 { font-size: 12px; }
}
@container limit (width < 193px) {
  .overview .reset { gap: 4px; }
  .overview .reset:has(.reset-label) .ui-icon { display: block; }
  .overview .reset-label { position: absolute; width: 1px; height: 1px; clip-path: inset(50%); overflow: hidden; }
}
@container limit (width < 172px) {
  .overview .reset { grid-column: 1/-1; }
  .overview .level { grid-row: 1/3; }
}
@container limit (max-width: 150px) {
  .overview h3 { font-size: 12px; }
  .overview .identity { flex: 0 1 auto; }
  .overview .host-actions { flex: none; max-width: 36px; }
}
</style>
