<script setup lang="ts">
import { computed, ref } from 'vue'
import type { SchemaAuthProviderOut } from '@/api'
import { UiButton, UiCallout, UiIcon } from '@/components/ui'
import { copyTextToClipboard } from '@/lib/clipboard'
import { formatAbsoluteDateTime } from '@/lib/stackos/time'
import { useProjectsStore } from '@/stores/projects'
import ConnectionCapabilityReadiness from '../connections/ConnectionCapabilityReadiness.vue'
import { accountLabel, methodLabel, telegramAuthorizationSaved } from '../connections/formatters'
import type { MessageMap } from '../connections/types'
import type { AccountRow, CommunicationAccountUse } from './useAccountCredentials'
import { accountCheck, type AccountTest } from './viewModel'

const props = defineProps<{
  account: AccountRow
  projectId: number | null
  provider?: SchemaAuthProviderOut
  uses: CommunicationAccountUse[]
  dirty: boolean
  busy: boolean
  testing: boolean
  message?: MessageMap[string]
  retainedTest?: AccountTest
}>()
defineEmits<{ remove: [] }>()
const projects = useProjectsStore()
const test = computed(() => accountCheck(props.account, props.message, props.retainedTest))
const testStatus = computed(() => {
  if (props.testing) return 'Testing connection'
  if (test.value.ok === undefined) return 'Connection unverified'
  if (test.value.ok === null) return 'Connection test could not complete'
  return test.value.ok ? 'Connection test passed' : 'Connection test failed'
})
const testDetail = computed(() => {
  if (props.testing) {
    if (!test.value.confirmed) return 'No previous test recorded'
    return test.value.confirmed.ok ? 'Previous test passed' : 'Previous test failed'
  }
  if (!test.value.checked) return 'No test recorded'
  return (test.value.ok === null ? 'Last attempt ' : 'Last tested ') + formatAbsoluteDateTime(test.value.checked)
})
const identity = computed(() => accountLabel(props.account))
const notice = ref('')
const target = computed(() => {
  const active = projects.activeProject
  return !props.projectId && active?.is_active && !props.account.project_ids.includes(active.id) ? active : null
})
const removal = computed(() => props.projectId ? 'Detach' : props.account.provider_key === 'cfobooth' ? 'Disconnect' : 'Revoke Account')
const canRemove = computed(() => !props.dirty && !props.busy &&
  !!(props.projectId || !props.account.project_ids.length) && props.account.revoked_at === null)
async function copyReference() {
  notice.value = await copyTextToClipboard(props.account.credential_ref)
    ? 'Account reference copied.' : 'Copy failed. Select the reference to copy it manually.'
}
</script>

<template>
  <div class="overview grid min-w-0 gap-[23px]">
    <section class="result">
      <div
        class="flex items-center gap-3"
        role="status"
      >
        <span
          class="grid size-[42px] shrink-0 place-items-center rounded-full"
          :class="!testing && test.ok !== undefined ? (test.ok ? 'bg-success-subtle text-success-fg' : 'bg-danger-subtle text-danger-fg') : 'bg-bg-surface text-fg-muted'"
        >
          <UiIcon
            :name="testing ? 'clock' : test.ok !== undefined ? (test.ok ? 'check-circle' : 'alert-octagon') : 'minus'"
            class="size-[23px]"
            aria-hidden="true"
          />
        </span>
        <div>
          <h3>{{ testStatus }}</h3>
          <span class="text-[13px] text-fg-muted">
            {{ testDetail }}
          </span>
        </div>
      </div>
      <p v-if="testing">
        Checking the saved settings for this account.
      </p>
      <p v-else-if="test.detail">
        {{ test.detail }}
      </p>
      <p v-else-if="test.ok === undefined">
        {{ projectId ? 'Check this account in Accounts.' : 'Select Test to check the saved settings.' }}
      </p>
      <p v-if="!testing && test.identity">
        {{ test.identity }}
      </p>
      <details v-if="!testing && test.ok === null && test.confirmed">
        <summary class="focus-ring mt-2 min-h-6 cursor-pointer text-[13px]">
          Previous test {{ test.confirmed.ok ? 'passed' : 'failed' }} · {{ formatAbsoluteDateTime(test.confirmed.checked) }}
        </summary>
        <p>{{ test.confirmed.detail }}</p>
      </details>
      <p v-if="telegramAuthorizationSaved(account)">
        Authorization is saved. A test leaves the session disconnected.
      </p>
    </section>
    <UiCallout
      v-if="test.notice"
      :tone="test.notice.tone"
      density="compact"
    >
      {{ test.notice.text }}
    </UiCallout>
    <UiCallout
      v-if="dirty"
      tone="warning"
    >
      Unsaved changes are in your draft. Tests use the saved settings.
    </UiCallout>
    <section class="info">
      <h3>Connection details</h3>
      <dl class="facts">
        <template v-if="account.display_name.length > 32">
          <dt>Name</dt><dd>{{ account.display_name }}</dd>
        </template>
        <dt>Identity</dt><dd>{{ identity !== account.display_name && identity !== '-' ? identity : 'Not reported' }}</dd>
        <dt>Method</dt><dd>{{ provider ? methodLabel(provider, account.auth_method_key) : account.auth_method_key }}</dd>
        <dt>{{ account.status === 'expired' ? 'Expired' : 'Expires' }}</dt>
        <dd>{{ account.expires_at ? formatAbsoluteDateTime(account.expires_at) : 'Not reported' }}</dd>
        <dt>Reference</dt>
        <dd>
          <UiButton
            variant="link"
            icon-right="copy"
            :aria-label="'Copy account reference ' + account.credential_ref"
            @click="copyReference"
          >
            <span class="font-mono text-[13px] [overflow-wrap:anywhere]">{{ account.credential_ref }}</span>
          </UiButton>
          <span
            v-if="notice"
            class="block text-xs text-fg-muted"
            role="status"
          >{{ notice }}</span>
        </dd>
        <template v-if="uses.length">
          <dt>Bot profiles</dt>
          <dd>
            <RouterLink
              v-for="usage in uses"
              :key="usage.project_id + usage.profile_ref"
              v-slot="{ href, navigate }"
              custom
              :to="`/projects/${usage.project_id}/connections?section=bots`"
            >
              <a
                role="link"
                class="focus-ring inline-flex min-h-7 items-center"
                :class="dirty || busy ? 'text-fg-muted' : 'text-fg-link hover:underline'"
                :href="dirty || busy ? undefined : href"
                :aria-disabled="dirty || busy"
                @click="dirty || busy ? $event.preventDefault() : navigate($event)"
              >{{ usage.profile_display_name }}</a>
            </RouterLink>
          </dd>
        </template>
      </dl>
    </section>
    <section class="info border-t border-subtle pt-[19px]">
      <h3>Attached projects <span class="ml-1 text-[13px] font-normal tabular-nums text-fg-muted">{{ account.project_ids.length }}</span></h3>
      <p v-if="!account.project_ids.length">
        This account is available to attach in Connections.
      </p>
      <div class="flex flex-wrap gap-2">
        <RouterLink
          v-if="target && !dirty && !busy && !account.revoked_at"
          :to="{ path: `/projects/${target.id}/connections`, query: { attach: account.credential_ref, provider_key: account.provider_key } }"
          class="focus-ring flex min-h-8 items-center gap-1.5 rounded-full bg-bg-surface-alt px-3 text-[13px] font-medium hover:underline"
        >
          <UiIcon
            name="plus"
            class="size-4 shrink-0"
            aria-hidden="true"
          />
          Attach to {{ target.name }}
        </RouterLink>
        <template
          v-for="id in account.project_ids"
          :key="id"
        >
          <span
            v-if="id === projectId || dirty || busy"
            class="project"
          >
            {{ projects.items.find(row => row.id === id)?.name ?? 'Project ' + id }}{{ id === projectId ? ' · Current' : '' }}
          </span>
          <RouterLink
            v-else
            :to="`/projects/${id}/connections`"
            class="focus-ring project hover:underline"
          >
            {{ projects.items.find(row => row.id === id)?.name ?? 'Project ' + id }}
            <UiIcon
              name="external-link"
              class="size-3.5 shrink-0"
              aria-hidden="true"
            />
          </RouterLink>
        </template>
      </div>
    </section>
    <ConnectionCapabilityReadiness
      v-if="provider"
      :provider="provider"
      :connection="account"
    />
    <details
      v-if="!account.revoked_at"
      class="border-t border-subtle pt-4"
    >
      <summary class="focus-ring flex min-h-9 cursor-pointer items-center justify-between rounded text-[13px] text-fg-muted">
        {{ projectId ? 'Remove from this project' : removal === 'Disconnect' ? 'Disconnect account' : 'Remove account' }}
        <UiIcon
          name="chevron-down"
          class="size-4 shrink-0"
          aria-hidden="true"
        />
      </summary>
      <p v-if="dirty">
        Save or discard your changes first.
      </p>
      <p v-else-if="projectId">
        Only this project loses access. The Account stays on this device.
      </p>
      <p v-else-if="account.project_ids.length">
        Detach this Account from every project before removing it.
      </p>
      <p v-else>
        Removing this account clears its saved settings from this device. Revoke remote keys separately.
      </p>
      <UiButton
        class="mt-2"
        size="sm"
        variant="danger-ghost"
        :disabled="!canRemove"
        @click="$emit('remove')"
      >
        {{ removal }}
      </UiButton>
    </details>
  </div>
</template>

<style scoped>
.overview { font-size: 14px; overflow-wrap: anywhere; }
.overview p { line-height: 1.55; color: var(--muted); }
.overview h3 { font-size: 16px; font-weight: 575; letter-spacing: -.02em; }
.result { border-radius: 17px; padding: 18px 20px; background: var(--soft); display: grid; gap: 12px; }
.result h3 { font-size: 17px; }
.info { display: grid; gap: 11px; padding-inline: 3px; }
.facts { display: grid; grid-template-columns: minmax(96px,29%) minmax(0,1fr); gap: 9px 15px; align-items: center; }
.facts dt { color: var(--muted); }
.project { display: inline-flex; align-items: center; gap: 6px; min-height: 32px; padding: 4px 12px; border-radius: 999px; background: var(--soft); font-size: 13px; }
details[open] summary :deep(svg) { transform: rotate(180deg); }
@media (max-width: 560px) {
  .overview { font-size: 13px; gap: 18px; }
  .result { padding: 14px; }
  .result h3, .overview h3 { font-size: 15px; }
  .info { padding-inline: 0; }
  .facts { grid-template-columns: 88px minmax(0,1fr); gap: 9px; }
}
</style>
