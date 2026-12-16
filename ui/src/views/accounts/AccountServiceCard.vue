<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'

import StatusBadge from '@/components/StatusBadge.vue'
import { UiButton, UiCallout, UiIcon } from '@/components/ui'
import { formatAbsoluteDateTime, formatRelativeDateTime } from '@/lib/stackos/time'
import {
  connectionStatusKey, credentialVerificationMessage, serviceName,
  telegramAuthorizationSaved,
} from '../connections/formatters'
import type { MessageMap, ServiceGroup } from '../connections/types'
import AccountServiceHeading from './AccountServiceHeading.vue'
import type { AccountRow } from './useAccountCredentials'
import type { AccountOption } from './viewModel'

const props = defineProps<{
  group: ServiceGroup
  project: boolean
  choices: AccountOption[]
  active: AccountOption
  available: boolean
  testing: boolean
  message?: MessageMap[string]
  projectName: (id: number) => string
}>()
const emit = defineEmits<{
  add: [provider: string]
  choose: [value: string]
  manage: [account: AccountRow]
  test: [account: AccountRow, button: EventTarget | null]
}>()
const row = computed(() => props.active.row)
const reserveIdentity = computed(() => !props.active.identity && props.choices.some(choice => choice.identity))
const checked = computed(() => row.value.last_tested_at ?? row.value.last_test?.checked_at)
const verdict = computed(() => !row.value.last_test ? 'Untested' : row.value.last_test.ok ? 'Passed' : 'Failed')
const error = computed(() => row.value.last_test?.ok === false ? credentialVerificationMessage(row.value.last_test) : '')
const name = ref<HTMLButtonElement>()
async function choose(value: string) {
  emit('choose', value)
  await nextTick()
  // Selecting a matching account can release a pin and remove the selector.
  if (props.choices.length === 1 && document.activeElement === document.body) name.value?.focus({ preventScroll: true })
}
</script>

<template>
  <section
    class="provider"
    :aria-label="serviceName(group)"
  >
    <AccountServiceHeading
      :group="group"
      :choices="choices"
      :active="active"
      :project="project"
      :disabled="!available"
      @add="$emit('add', $event)"
      @choose="choose"
    />
    <ul :aria-label="serviceName(group) + (project ? ' connections' : ' Accounts')">
      <li
        :key="active.value"
        class="account-row"
        :data-attention="active.needsAttention || undefined"
      >
        <div class="connection-details">
          <div class="identity">
            <button
              ref="name"
              type="button"
              class="focus-ring account-name"
              :disabled="!available"
              @click="$emit('manage', row)"
            >
              {{ active.label }}
            </button>
            <small v-if="active.identity">{{ active.identity }}</small>
            <small
              class="method"
              :class="{ 'reserve-identity': reserveIdentity }"
            >{{ active.method }}</small>
          </div>
          <div class="status">
            <StatusBadge
              domain="connection"
              :status="connectionStatusKey(row)"
            />
            <small v-if="telegramAuthorizationSaved(row)">{{ row.auth_method_key === 'tdlib-user-session' ? 'Sign-in saved' : 'Authorization saved' }}</small>
            <small v-if="row.expires_at">
              expires <time
                :datetime="row.expires_at"
                :title="formatAbsoluteDateTime(row.expires_at)"
              >{{ formatRelativeDateTime(row.expires_at) }}</time>
            </small>
          </div>
        </div>
        <div
          v-if="!project"
          class="projects"
        >
          <UiIcon
            name="folder"
            class="size-4 shrink-0"
            aria-hidden="true"
          />
          <span class="sr-only">Projects</span>
          <span v-if="!active.projects.length">Unattached</span>
          <RouterLink
            v-for="item in active.projects"
            :key="item.id"
            :to="`/projects/${item.id}/connections`"
            class="focus-ring"
          >{{ item.name }}</RouterLink>
        </div>
        <div
          v-for="usage in active.uses"
          :key="usage.project_id + usage.profile_ref"
          class="profile"
        >
          <span>Communication profiles</span>
          <RouterLink
            :to="`/projects/${usage.project_id}/connections?section=bots`"
            class="focus-ring"
          >{{ usage.profile_display_name }} · {{ projectName(usage.project_id) }}</RouterLink>
          <template v-if="usage.profile_enabled && usage.binding_state !== 'ready'">
            <span class="text-warning-fg">{{ usage.profile_display_name }} needs its Account binding repaired. {{ usage.repair_message }}</span>
            <RouterLink
              :to="`/projects/${usage.project_id}/connections?section=bots`"
              class="focus-ring"
            >Repair profile</RouterLink>
          </template>
          <template v-if="usage.attention_required">
            <span class="text-warning-fg">{{ usage.profile_display_name }} needs a Slack webhook update. {{ usage.attention_message }}</span>
            <RouterLink
              :to="`/projects/${usage.project_id}/connections?section=connectivity`"
              class="focus-ring"
            >Review connectivity</RouterLink>
          </template>
        </div>
        <p
          v-if="error"
          class="row-hint text-warning-fg"
        >
          <UiIcon
            name="alert-triangle"
            class="mt-0.5 size-4 shrink-0"
            aria-hidden="true"
          />
          <span><span class="sr-only">Verification failed. </span>{{ error }}</span>
        </p>
        <UiCallout
          v-if="message && message.text !== error"
          :tone="message.tone"
          density="compact"
        >
          {{ message.text }}
        </UiCallout>
        <div class="account-footer">
          <div
            class="check-result"
            :aria-busy="testing"
          >
            <button
              type="button"
              class="focus-ring inline-flex min-h-6 items-center gap-1.5"
              :class="row.last_test ? (row.last_test.ok ? 'text-success-fg' : 'text-danger-fg') : 'text-fg-muted'"
              :disabled="!available"
              :aria-label="verdict + ' · ' + active.label"
              @click="$emit('manage', row)"
            >
              <UiIcon
                :name="row.last_test ? row.last_test.ok ? 'check-circle' : 'alert-octagon' : 'minus'"
                class="size-4 shrink-0"
                aria-hidden="true"
              />
              {{ verdict }}
            </button>
            <span v-if="testing">Checking…</span>
            <time
              v-else-if="checked"
              :datetime="checked"
              :title="formatAbsoluteDateTime(checked)"
            >{{ formatRelativeDateTime(checked) }}</time>
          </div>
          <div class="actions">
            <UiButton
              v-if="!project"
              variant="ghost"
              size="sm"
              icon-left="bolt"
              :aria-label="'Test ' + active.label"
              :loading="testing"
              :disabled="!available || !!row.revoked_at || row.status === 'revoked'"
              @click="$emit('test', row, $event.currentTarget)"
            >
              Test
            </UiButton>
            <UiButton
              size="sm"
              icon-right="chevron-right"
              :aria-label="'Manage ' + active.label"
              :disabled="!available"
              @click="$emit('manage', row)"
            >
              Manage
            </UiButton>
          </div>
        </div>
      </li>
    </ul>
  </section>
</template>

<style scoped>
ul, .account-row { display: flex; flex: 1; flex-direction: column; min-width: 0; }
.account-row { gap: 10px; }
.connection-details { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: start; gap: 8px; }
.account-name { min-height: 24px; max-width: 100%; font-size: 14px; font-weight: 555; text-align: left; overflow-wrap: anywhere; }
.account-name:hover, .check-result button:hover, a:hover { text-decoration: underline; text-underline-offset: 3px; }
small { display: block; margin-top: 1px; color: var(--muted); font-size: 12.5px; }
/* Keep the footer still if another choice needs a separate identity line. */
.reserve-identity { min-height: calc(2lh + 1px); }
.status { max-width: 122px; text-align: right; }
.status :deep(.ui-badge) { max-width: 100%; white-space: normal; }
.projects, .profile { display: flex; align-items: center; flex-wrap: wrap; gap: 0 8px; color: var(--muted); min-height: 24px; font-size: 13px; }
.projects:has(a + a) a { text-decoration: underline; text-decoration-color: var(--line-strong); text-underline-offset: 3px; }
a { display: inline-flex; align-items: center; min-height: 24px; color: var(--teal); font-weight: 480; }
.row-hint { display: flex; gap: 7px; font-size: 13px; line-height: 1.5; }
.account-footer { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 4px 6px; margin-top: auto; padding-top: 4px; }
.check-result { display: flex; align-items: center; flex-wrap: wrap; flex: 1 1 76px; gap: 0 7px; color: var(--muted); font-size: 12.5px; font-variant-numeric: tabular-nums; }
.actions { display: flex; align-items: center; gap: 3px; margin-left: auto; }
@container service (max-width: 296px) {
  .actions > button { padding-inline: 9px; }
  .status { max-width: 102px; }
}
@container service (max-width: 246px) {
  .connection-details { grid-template-columns: minmax(0, 1fr); }
  .status { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; text-align: left; max-width: none; }
  .actions :deep(.ui-button__icon) { display: none; }
}
</style>
