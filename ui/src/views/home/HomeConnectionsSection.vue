<script setup lang="ts">
import { computed, onBeforeUpdate, ref } from 'vue'
import AccountInspector from '../accounts/AccountInspector.vue'
import type { SchemaAccountOut } from '@/api'
import ProviderMark from '@/components/domain/ProviderMark.vue'
import { UiButton, UiCard, UiIcon, UiLoadingState, UiSectionHeader, UiTooltip } from '@/components/ui'
import { resolveStatus } from '@/design/status'
import { connectionNeedsAttention, connectionStatusKey } from '@/views/connections/credentialPresentation'
import { providerLabel } from '@/views/connections/formatters'

const props = defineProps<{ accounts: SchemaAccountOut[]; loading: boolean; loaded?: boolean; error?: string | null; projectId?: number }>()
const refreshing = computed(() => props.loading && (props.loaded || props.accounts.length > 0))

defineEmits<{ refresh: [] }>()
const more = ref(false)
const selectedRef = ref<string | null>(null)
// Prioritize failures on entry without moving the focused trigger when a
// check succeeds. Status labels always use the latest accepted summary.
function attentionOnEntry() {
  return props.accounts.length
    ? new Set(props.accounts.filter(connectionNeedsAttention).map(item => item.credential_ref))
    : null
}
const initialAttention = ref(attentionOnEntry())
let scope = props.projectId
onBeforeUpdate(() => {
  if (scope !== props.projectId || !props.accounts.length || !initialAttention.value) {
    initialAttention.value = attentionOnEntry()
  }
  if (scope !== props.projectId || props.accounts.length <= 6) more.value = false
  if (scope !== props.projectId || !props.accounts.some(item => item.credential_ref === selectedRef.value)) {
    selectedRef.value = null
  }
  scope = props.projectId
})

const entries = computed(() => props.accounts.map(account => {
  const provider = providerLabel(account.provider_key)
  const name = account.display_name.trim() || `Account #${account.credential_id}`
  const duplicate = props.accounts.some(other => other.credential_ref !== account.credential_ref
    && other.provider_key === account.provider_key && other.display_name.trim() === account.display_name.trim())
  const identity = duplicate ? `${name} · #${account.credential_id}` : name
  const failedTest = connectionNeedsAttention(account) && account.last_test?.ok === false
  const state = resolveStatus('connection', failedTest ? 'failed' : connectionStatusKey(account))
  const label = failedTest ? 'Test failed' : state.label
  const attention = initialAttention.value?.has(account.credential_ref)
  return { account, provider, identity, state, label, attention, description: `${provider} · ${identity} · ${label}` }
}).sort((a, b) => Number(b.attention) - Number(a.attention)))

const stateColor = {
  success: 'text-success-fg', warning: 'text-warning-fg', danger: 'text-danger-fg',
  info: 'text-info-fg', neutral: 'text-fg-muted',
}
</script>

<template>
  <UiCard
    section
    class="home-connections"
    aria-label="Connected tools"
    :aria-busy="loading"
  >
    <UiSectionHeader
      title="Connected tools"
      :description="projectId ? 'Accounts attached to this project' : 'Service accounts on this device'"
    >
      <template #actions>
        <RouterLink
          v-slot="{ href, navigate }"
          :to="projectId ? `/projects/${projectId}/connections?section=services` : '/accounts'"
          custom
        >
          <UiButton
            :href="href"
            variant="ghost"
            size="sm"
            @click="navigate"
          >
            Manage connections
            <template #iconRight>
              <UiIcon
                :name="refreshing ? 'loader' : 'arrow-up-right'"
                class="ui-button__icon"
                :class="{ 'animate-spin': refreshing }"
              />
            </template>
          </UiButton>
        </RouterLink>
      </template>
    </UiSectionHeader>
    <span
      v-if="refreshing"
      role="status"
      class="sr-only"
    >Refreshing…</span>
    <div
      v-if="error"
      role="alert"
      class="my-3 flex flex-wrap items-center justify-between gap-2 text-sm text-warning-fg"
    >
      <span>{{ error }}<template v-if="loaded || entries.length"> Showing previously checked accounts.</template></span>
      <UiButton
        :loading="loading"
        size="sm"
        @click="$emit('refresh')"
      >
        Retry
      </UiButton>
    </div>
    <UiLoadingState
      v-if="loading && !loaded && !entries.length && !error"
      label="Checking service accounts…"
      shape="summary"
    />
    <ul
      v-else-if="entries.length"
      class="home-connections__directory"
    >
      <li
        v-for="entry in more ? entries : entries.slice(0, 6)"
        :key="entry.account.credential_ref"
        class="min-w-0"
      >
        <UiTooltip
          :content="entry.description"
          class="w-full min-w-0"
        >
          <button
            type="button"
            class="tool-row focus-ring"
            aria-haspopup="dialog"
            @click="selectedRef = entry.account.credential_ref"
          >
            <ProviderMark
              :provider-key="entry.account.provider_key"
              :name="entry.provider"
              size="sm"
              class="home-connections__mark"
            />
            <span class="min-w-0 flex-1">
              <strong>{{ entry.identity }}</strong>
              <small>{{ entry.provider }}</small>
            </span>
            <span
              class="tool-state"
              :class="stateColor[entry.state.tone]"
            >
              <i aria-hidden="true" />{{ entry.label }}
            </span>
            <UiIcon
              name="chevron-right"
              :size="15"
              class="shrink-0 text-fg-muted"
            />
          </button>
        </UiTooltip>
      </li>
    </ul>
    <p
      v-else-if="!error"
      class="my-4 text-xs text-fg-muted"
    >
      {{ projectId ? 'No Accounts are attached to this project.' : 'No Accounts are connected.' }}
    </p>
    <div
      v-if="entries.length > 6"
      class="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs text-fg-muted"
    >
      <span>{{ more ? entries.length : 6 }} of {{ entries.length }} accounts</span>
      <UiButton
        size="sm"
        variant="ghost"
        :icon-right="more ? 'chevron-up' : 'chevron-down'"
        :aria-expanded="more"
        @click="more = !more"
      >
        {{ more ? 'Show fewer' : 'View all accounts' }}
      </UiButton>
    </div>
    <AccountInspector
      v-if="selectedRef"
      :key="(projectId ?? 'global') + ':' + selectedRef"
      :account-ref="selectedRef"
      :project-id="projectId"
      @close="selectedRef = null"
      @updated="$emit('refresh')"
    />
  </UiCard>
</template>

<style scoped>
.home-connections { container: connections / inline-size; padding: var(--inset); }
.home-connections__directory { display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; }
.home-connections .home-connections__mark { width: 28px; height: 28px; }
.home-connections :deep(.ui-tooltip__bubble) { max-width: min(28rem, 80cqw); white-space: normal; overflow-wrap: anywhere; }
.tool-row {
  display: flex;
  min-width: 0;
  width: 100%;
  align-items: center;
  gap: 12px;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: 15px;
  text-align: left;
  overflow-wrap: anywhere;
  line-height: 1.35;
}
.tool-row:hover { background: var(--soft); }
.tool-row strong { font-size: 13.5px; font-weight: 540; }
.tool-row small { display: block; color: var(--muted); margin-top: 2px; font-size: 12px; }
.tool-state { display: flex; gap: 6px; align-items: center; font-size: 11.5px; font-weight: 490; }
.tool-state i { width: 6px; height: 6px; border-radius: 50%; background: currentColor; flex: none; }
@container connections (min-width: 680px) {
  .home-connections__directory { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@container connections (min-width: 1120px) {
  .home-connections__directory { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@container connections (max-width: 330px) {
  .tool-row { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: 6px 10px; }
  .tool-state { grid-row: 2; grid-column: 2; }
}
</style>
