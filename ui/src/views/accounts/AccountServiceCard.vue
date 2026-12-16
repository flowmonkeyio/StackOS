<script setup lang="ts">
import { computed, nextTick, ref, useId } from 'vue'

import StatusBadge from '@/components/StatusBadge.vue'
import { UiButton, UiIcon } from '@/components/ui'
import { formatAbsoluteDateTime, formatRelativeDateTime } from '@/lib/stackos/time'
import { connectionStatusKey, serviceName, telegramAuthorizationSaved } from '../connections/formatters'
import type { ServiceGroup } from '../connections/types'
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
  projectName: (id: number) => string
}>()
const emit = defineEmits<{
  add: [provider: string]
  choose: [value: string]
  manage: [account: AccountRow]
  test: [account: AccountRow, button: EventTarget | null]
}>()
const row = computed(() => props.active.row)
const check = computed(() => props.active.check)
const noticeId = useId()
const noticeIcons = {
  danger: { name: 'alert-octagon', color: 'text-danger-fg' },
  warning: { name: 'alert-triangle', color: 'text-warning-fg' },
  success: { name: 'check-circle', color: 'text-success-fg' },
  info: { name: 'info', color: 'text-info-fg' },
}
const manageIcon = computed(() => check.value.notice && noticeIcons[check.value.notice.tone])
const verdict = computed(() => {
  if (props.testing) return 'Checking…'
  if (check.value.ok === undefined) return 'Untested'
  if (check.value.ok === null) return 'Error'
  return check.value.ok ? 'Passed' : 'Failed'
})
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
            <small class="method">
              <span>{{ active.method }}</span>
              <span v-if="active.identity">{{ active.identity }}</span>
            </small>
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
        <div class="account-footer">
          <div class="check-result">
            <button
              type="button"
              class="focus-ring inline-flex min-h-6 items-center gap-1.5"
              :class="testing || check.ok === undefined ? 'text-fg-muted' : check.ok ? 'text-success-fg' : 'text-danger-fg'"
              :disabled="!available"
              :aria-label="verdict + ' · ' + active.label"
              aria-haspopup="dialog"
              @click="$emit('manage', row)"
            >
              <UiIcon
                :name="testing ? 'clock' : check.ok === undefined ? 'minus' : check.ok ? 'check-circle' : 'alert-octagon'"
                class="size-4 shrink-0"
                aria-hidden="true"
              />
              {{ verdict }}
            </button>
            <time
              v-if="!testing && check.checked"
              :datetime="check.checked"
              :title="formatAbsoluteDateTime(check.checked)"
            >{{ formatRelativeDateTime(check.checked) }}</time>
            <span
              class="sr-only"
              role="status"
              aria-atomic="true"
            >
              {{ active.label }} · {{ verdict }}
              <template v-if="!testing">
                <template v-if="check.ok === false">Verification failed.</template>
                {{ check.detail }}
                {{ check.identity }}
              </template>
            </span>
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
              :aria-label="'Manage ' + active.label"
              :aria-describedby="check.notice ? noticeId : undefined"
              :disabled="!available"
              @click="$emit('manage', row)"
            >
              Manage
              <template #iconRight>
                <UiIcon
                  :name="manageIcon?.name ?? 'chevron-right'"
                  class="size-[1.07em] shrink-0"
                  :class="manageIcon?.color"
                  aria-hidden="true"
                />
              </template>
            </UiButton>
            <span
              v-if="check.notice"
              :id="noticeId"
              class="sr-only"
              :role="check.notice.tone === 'danger' ? 'alert' : 'status'"
            >{{ check.notice.text }}</span>
          </div>
        </div>
      </li>
    </ul>
  </section>
</template>

<style scoped>
ul, .account-row { display: flex; flex: 1; flex-direction: column; min-width: 0; }
.account-row { gap: 10px; }
.connection-details { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: baseline; gap: 2px 8px; }
.identity { display: contents; }
.account-name { grid-column: 1/-1; justify-self: start; min-height: 24px; max-width: 100%; font-size: 14px; font-weight: 555; text-align: left; overflow-wrap: anywhere; }
.account-name:hover, .check-result button:hover, a:hover { text-decoration: underline; text-underline-offset: 3px; }
small { display: block; margin-top: 1px; color: var(--muted); font-size: 12.5px; }
.method { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0 6px; }
.status { max-width: 122px; text-align: right; }
.status :deep(.ui-badge) { max-width: 100%; white-space: normal; }
.projects, .profile { display: flex; align-items: center; flex-wrap: wrap; gap: 0 8px; color: var(--muted); min-height: 24px; font-size: 13px; }
.projects:has(a + a) a { text-decoration: underline; text-decoration-color: var(--line-strong); text-underline-offset: 3px; }
a { display: inline-flex; align-items: center; min-height: 24px; color: var(--teal); font-weight: 480; }
.account-footer { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 4px 6px; margin-top: auto; }
.check-result { display: flex; flex-direction: column; align-items: start; flex: 1 1 88px; min-height: 40px; color: var(--muted); font-size: 12.5px; line-height: 16px; font-variant-numeric: tabular-nums; }
.check-result button { white-space: nowrap; }
.actions { display: flex; align-items: center; gap: 3px; margin-left: auto; }
@container service (min-width: 346px) {
  .check-result { flex-direction: row; align-items: center; gap: 7px; min-height: 30px; }
}
@container service (max-width: 296px) {
  .actions > button { padding-inline: 9px; }
  .connection-details { column-gap: 5px; }
  .method { font-size: 12px; letter-spacing: -.01em; }
  .status { max-width: 102px; }
  .status :deep(.ui-badge) { padding-inline: 7px; gap: 4px; }
}
@container service (max-width: 246px) {
  .connection-details { grid-template-columns: minmax(0, 1fr); }
  .status { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; text-align: left; max-width: none; }
  .actions :deep(.ui-button__icon) { display: none; }
}
</style>
