<script setup lang="ts">
import { computed, nextTick, onUpdated, ref } from 'vue'

import StatusBadge from '@/components/StatusBadge.vue'
import {
  UiButton, UiCallout, UiEmptyState, UiIcon, UiLoadingState, UiSkeleton,
} from '@/components/ui'
import { formatAbsoluteDateTime, formatRelativeDateTime } from '@/lib/stackos/time'
import { useProjectsStore } from '@/stores/projects'
import {
  accountLabel, accountRowNeedsAttention, connectionActionKey, connectionStatusKey,
  credentialVerificationMessage, formatAuthType, methodLabel,
  serviceName, telegramAuthorizationSaved,
} from '../connections/formatters'
import type { ConnectionCredentials } from '../connections/useConnectionCredentials'
import type { AccountCredentials, AccountRow } from './useAccountCredentials'
import AccountFilters from './AccountFilters.vue'
import AccountServiceHeading from './AccountServiceHeading.vue'
import { accountGroups, categoryOptions, filterAccounts } from './viewModel'

const props = defineProps<{ editor: AccountCredentials; connections?: ConnectionCredentials }>()
const emit = defineEmits<{ add: [provider?: string]; retry: [] }>()
const projects = useProjectsStore()
const inventory = ref<HTMLElement | null>(null)
const search = ref('')
const category = ref('')
const status = ref('')
const pinned = ref<string | null>(null)
const rows = computed(() => props.connections?.activeConnections ?? props.editor.accounts)
const groups = computed(() => props.connections?.serviceGroups ?? accountGroups(
  rows.value, props.editor.providerByKey, props.editor.initialAttention ?? new Set(),
))
const categories = computed(() => categoryOptions(groups.value.flatMap(group => group.provider ?? [])))
const loaded = computed(() => props.connections ? !!props.connections.authStatus : props.editor.loaded)
const busy = computed(() => props.connections?.loading ?? props.editor.loading)
const unavailable = computed(() => !loaded.value && (props.connections?.authError ?? props.editor.accountsError))
const cold = computed(() => !loaded.value && (busy.value || !unavailable.value))
const available = computed(() => !props.editor.busyAction && (props.connections?.ready ?? props.editor.loaded))
const messages = computed(() => ({ ...props.connections?.connectionMessages, ...props.editor.accountMessages }))

function projectName(id: number) {
  return projects.items.find(item => item.id === id)?.name ?? 'Project ' + id
}
function uses(row: AccountRow) {
  return props.editor.communicationAccountUses.filter(usage => usage.credential_ref === row.id)
}
function additionalTerms(row: AccountRow) {
  return [...row.project_ids.map(projectName), ...uses(row).map(use => use.profile_display_name)]
}
const visible = computed(() => filterAccounts(groups.value, search.value, category.value, status.value,
  props.editor.lastSavedRef ?? pinned.value, additionalTerms))
// Project filter counts reflect the current search and category, before status or a pinned edit.
const choices = computed(() => props.connections && (search.value || category.value)
  ? filterAccounts(groups.value, search.value, category.value, '', null, additionalTerms).flatMap(group => group.connections)
  : rows.value)
const count = computed(() => visible.value.reduce((sum, group) => sum + group.connections.length, 0))
function filtersChanged() {
  pinned.value = null
  props.editor.clearSavedRef()
}
function focusSearch() {
  inventory.value?.querySelector<HTMLInputElement>('input[type="search"]')?.focus({ preventScroll: true })
}
function clear() {
  filtersChanged()
  status.value = ''
  category.value = ''
  search.value = ''
  if (props.connections) void nextTick(focusSearch)
}
let restoreRetryFocus = false
function retry(event: MouseEvent) {
  restoreRetryFocus = !!props.connections && document.activeElement === event.currentTarget
  emit('retry')
}
onUpdated(() => {
  if (!restoreRetryFocus || busy.value) return
  restoreRetryFocus = false
  // Retry is unmounted while loading. Respect focus moved elsewhere during the request.
  if (document.activeElement !== document.body || inventory.value?.closest('[hidden]')) return
  if (loaded.value && rows.value.length) focusSearch()
  else inventory.value?.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus({ preventScroll: true })
})
function manage(row: AccountRow) {
  if (!available.value) return
  pinned.value = row.id
  props.editor.openManageAccount(row.id)
}
function test(row: AccountRow) {
  if (!available.value) return
  pinned.value = row.id
  void props.editor.testAccount(row)
}
function feedback(row: AccountRow) {
  const message = messages.value[row.id]
  if (row.last_test && message?.text === credentialVerificationMessage(row.last_test) && !row.last_test.ok) return
  return message
}
</script>

<template>
  <section
    ref="inventory"
    class="inventory"
    :class="{ directory: connections && (cold || (rows.length && loaded)) }"
    :aria-label="connections ? 'Services' : 'Accounts by service'"
  >
    <UiLoadingState
      v-if="cold"
      :class="{ 'directory-loading': connections }"
      :label="connections ? 'Loading connections' : 'Loading Accounts'"
      shape="rows"
      size="lg"
    >
      <template
        v-if="connections"
        #default
      >
        <div
          class="directory-head"
          aria-hidden="true"
        >
          <div class="pending-filters" />
          <div class="service-search">
            <UiSkeleton
              v-for="n in 2"
              :key="n"
              shape="block"
              :height="39"
            />
          </div>
        </div>
        <div
          class="service-grid"
          aria-hidden="true"
        >
          <div
            v-for="n in 8"
            :key="n"
            class="provider service-placeholder"
          >
            <div class="flex items-center gap-3">
              <UiSkeleton
                shape="block"
                :width="44"
                :height="44"
              />
              <UiSkeleton
                class="flex-1"
                :lines="2"
              />
              <UiSkeleton
                shape="circle"
                :width="34"
                :height="34"
              />
            </div>
            <div class="account-row">
              <div class="connection-details">
                <UiSkeleton
                  class="identity min-h-11 justify-center"
                  :lines="2"
                />
                <UiSkeleton
                  class="status"
                  :width="90"
                  :height="24"
                />
                <UiSkeleton
                  class="check-result"
                  :width="76"
                />
                <UiSkeleton
                  class="actions"
                  :width="83"
                />
              </div>
            </div>
          </div>
        </div>
      </template>
    </UiLoadingState>
    <UiEmptyState
      v-else-if="unavailable"
      :title="connections ? 'Services unavailable' : 'Accounts unavailable'"
      :description="connections ? 'Retry to load the services attached to this project.' : 'Retry to load your accounts before adding or changing a service.'"
      icon="alert-triangle"
    >
      <template #actions>
        <div class="grid justify-items-center gap-3">
          <UiButton
            icon-left="refresh"
            :loading="busy"
            @click="retry"
          >
            Retry
          </UiButton>
          <details class="max-w-[45ch] text-[13px] text-fg-muted">
            <summary class="focus-ring min-h-7 cursor-pointer">
              Technical details
            </summary>
            {{ unavailable }}
          </details>
        </div>
      </template>
    </UiEmptyState>
    <UiEmptyState
      v-else-if="!rows.length"
      :title="connections ? 'No services connected' : 'No Accounts yet'"
      :description="connections ? 'Attach an existing account or set up a service for this project.' : 'Set up an external service once, then attach it to projects from Connections.'"
      icon="key"
    >
      <template #actions>
        <UiButton
          icon-left="plus"
          :disabled="!available"
          @click="$emit('add')"
        >
          {{ connections ? 'Add connection' : 'Add Account' }}
        </UiButton>
      </template>
    </UiEmptyState>

    <template v-else>
      <AccountFilters
        v-model:search="search"
        v-model:category="category"
        v-model:status="status"
        :count="choices.length"
        :connections="!!connections"
        :attention="choices.filter(accountRowNeedsAttention).length"
        :untested="connections ? choices.filter(row => !row.last_test).length : 0"
        :categories="categories"
        @filter="filtersChanged"
      />

      <UiEmptyState
        v-if="!count"
        :title="connections ? 'No services match' : 'No matching Accounts'"
        description="Try a different service name or clear the filters."
        icon="search"
      >
        <template #actions>
          <UiButton @click="clear">
            Clear filters
          </UiButton>
        </template>
      </UiEmptyState>
      <div
        v-else
        :class="connections ? 'service-grid' : 'account-grid'"
      >
        <div
          v-if="!connections"
          class="columns captions"
          aria-hidden="true"
        >
          <span>Service</span><span>Account</span><span>Account status</span><span>Last test</span>
          <span>Projects</span><span class="text-right">Actions</span>
        </div>
        <section
          v-for="group in visible"
          :key="group.providerKey"
          class="provider"
          :style="connections && visible.length > 1 ? { gridRow: 'span ' + group.connections.length } : undefined"
          :aria-label="serviceName(group)"
        >
          <AccountServiceHeading
            v-if="connections"
            :group="group"
            :disabled="!available"
            project
            @add="$emit('add', $event)"
          />
          <ul :aria-label="serviceName(group) + (connections ? ' connections' : ' Accounts')">
            <li
              v-for="(row, index) in group.connections"
              :key="row.id"
              class="account-row"
              :data-attention="accountRowNeedsAttention(row) || undefined"
            >
              <div :class="connections ? 'connection-details' : 'columns'">
                <AccountServiceHeading
                  v-if="!connections"
                  :group="group"
                  :disabled="!available"
                  :class="{ continuation: index > 0 }"
                  @add="$emit('add', $event)"
                />
                <div class="identity">
                  <button
                    type="button"
                    class="focus-ring account-name"
                    :disabled="!available"
                    @click="manage(row)"
                  >
                    {{ row.display_name }}
                  </button>
                  <small v-if="accountLabel(row) !== row.display_name">{{ accountLabel(row) }}</small>
                  <small
                    v-if="connections || accountLabel(row) === row.display_name"
                    class="method"
                  >{{ group.provider ? methodLabel(group.provider, row.auth_method_key) : formatAuthType(row.auth_type) }}</small>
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
                <div
                  class="check-result"
                  :aria-busy="editor.busyAction === connectionActionKey(row.id,'test')"
                >
                  <button
                    type="button"
                    class="focus-ring inline-flex min-h-6 items-center gap-1.5"
                    :class="row.last_test ? (row.last_test.ok ? 'text-success-fg' : 'text-danger-fg') : 'text-fg-muted'"
                    :disabled="!available"
                    :aria-label="(row.last_test ? (row.last_test.ok ? 'Passed' : 'Failed') : 'Untested') + ' · ' + row.display_name"
                    @click="manage(row)"
                  >
                    <UiIcon
                      :name="row.last_test ? row.last_test.ok ? 'check-circle' : 'alert-octagon' : 'minus'"
                      class="size-4"
                      aria-hidden="true"
                    />
                    {{ row.last_test ? row.last_test.ok ? 'Passed' : 'Failed' : 'Untested' }}
                  </button>
                  <small v-if="editor.busyAction === connectionActionKey(row.id,'test')">Checking…</small>
                  <small v-else-if="row.last_tested_at || row.last_test?.checked_at">
                    <time
                      :datetime="row.last_tested_at ?? row.last_test?.checked_at"
                      :title="formatAbsoluteDateTime(row.last_tested_at ?? row.last_test?.checked_at)"
                    >{{ formatRelativeDateTime(row.last_tested_at ?? row.last_test?.checked_at) }}</time>
                  </small>
                  <small v-else-if="!connections">No test yet</small>
                </div>
                <div
                  v-if="!connections"
                  class="projects"
                >
                  <span
                    v-if="!row.project_ids.length"
                    class="text-fg-muted"
                  >Unattached</span>
                  <RouterLink
                    v-for="id in row.project_ids"
                    :key="id"
                    :to="`/projects/${id}/connections`"
                    class="focus-ring"
                  >{{ projectName(id) }}</RouterLink>
                </div>
                <div class="actions">
                  <UiButton
                    v-if="!connections"
                    variant="ghost"
                    size="sm"
                    icon-left="bolt"
                    :aria-label="'Test ' + row.display_name"
                    :loading="editor.busyAction === connectionActionKey(row.id, 'test')"
                    :disabled="!available || !!row.revoked_at"
                    @click="test(row)"
                  >
                    Test
                  </UiButton>
                  <UiButton
                    size="sm"
                    icon-right="chevron-right"
                    :aria-label="'Manage ' + row.display_name"
                    :disabled="!available"
                    @click="manage(row)"
                  >
                    Manage
                  </UiButton>
                </div>
              </div>
              <p
                v-if="row.last_test?.ok === false"
                class="row-hint text-warning-fg"
              >
                <UiIcon
                  name="alert-triangle"
                  class="mt-0.5 size-4 shrink-0"
                  aria-hidden="true"
                />
                <span><span class="sr-only">Verification failed. </span>{{ credentialVerificationMessage(row.last_test) }}</span>
              </p>
              <UiCallout
                v-if="feedback(row)"
                :tone="feedback(row)?.tone"
                density="compact"
                class="mt-2"
              >
                {{ feedback(row)?.text }}
              </UiCallout>
              <div
                v-for="usage in uses(row)"
                :key="usage.project_id + usage.profile_ref"
                class="row-hint items-center"
              >
                <span>Communication profiles</span>
                <RouterLink
                  :to="`/projects/${usage.project_id}/connections?section=bots`"
                  class="focus-ring"
                >
                  {{ usage.profile_display_name }} · {{ projectName(usage.project_id) }}
                </RouterLink>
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
            </li>
          </ul>
        </section>
      </div>
      <footer
        v-if="count"
        class="summary"
      >
        <span>{{ count }} of {{ rows.length }} Accounts · {{ visible.length }} {{ visible.length === 1 ? 'service' : 'services' }}</span>
        <RouterLink
          v-if="connections"
          to="/accounts"
          class="focus-ring"
        >All Accounts <UiIcon
          name="arrow-right"
          class="size-4"
          aria-hidden="true"
        /></RouterLink>
        <span v-else>Service settings stay on this device.</span>
      </footer>
    </template>
  </section>
</template>

<style scoped>
.inventory { container-type: inline-size; border-radius: var(--radius); background: var(--panel); overflow-wrap: anywhere; }
.inventory:not(.directory) { container-name: accounts; }
.directory { background: transparent; }
.directory-loading { padding: 0; gap: 0; }
.directory-loading :deep([role=status]) { grid-area: 1/1; align-self: start; justify-self: start; z-index: 1; min-height: 40px; padding-inline: 16px; font-size: 13px; }
.directory-head { grid-area: 1/1; display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; gap: 12px; margin-bottom: var(--space); }
.directory-head :deep(.service-search) { display: grid; grid-template-columns: minmax(220px, 1fr) minmax(154px, .65fr); gap: 8px; flex: 1 1 390px; max-width: 515px; }
.pending-filters { width: 360px; height: 40px; border-radius: 24px; background: var(--panel); }
.service-placeholder .actions { height: 30px; }
@media (max-width: 740px), (pointer: coarse) {
  .pending-filters, .directory-loading :deep([role=status]) { min-height: 44px; }
  .service-placeholder .actions { height: 36px; }
}
@container (max-width: 815px) {
  .directory-head :deep(.service-search) { max-width: none; flex-basis: 100%; }
}
@container (max-width: 420px) {
  .directory-head :deep(.service-search) { grid-template-columns: minmax(0, 1fr); }
  .pending-filters { width: 100%; }
}
@container (max-width: 350px) {
  .pending-filters, .directory-loading :deep([role=status]) { min-height: 82px; border-radius: var(--radius); }
}
.service-grid {
  --service-columns: repeat(auto-fit, minmax(min(100%, 294px), 1fr));
  display: grid; grid-template-columns: var(--service-columns); gap: var(--space);
}
.service-grid .provider {
  display: flex; flex-direction: column; gap: 16px; min-width: 0;
  padding: var(--inset); border-radius: var(--radius); background: var(--panel);
}
.service-grid ul { display: flex; flex-direction: column; gap: 16px; flex: 1; }
.service-grid .account-row { display: flex; flex-direction: column; flex: 1; min-width: 0; container: account / inline-size; }
.service-grid .account-row + .account-row { padding-top: 16px; border-top: 1px solid var(--line); }
.connection-details {
  display: grid; grid-template-columns: minmax(0,1fr) auto; grid-template-rows: 1fr auto;
  flex: 1; gap: 14px 10px; align-items: start;
}
.connection-details .account-name { font-size: 14px; font-weight: 540; max-width: 100%; overflow-wrap: anywhere; text-wrap: balance; }
.connection-details .identity small { margin-top: 1px; font-size: 12.5px; }
.connection-details .status { text-align: right; max-width: 125px; }
.connection-details .status :deep(.ui-badge) { max-width: 100%; white-space: normal; }
.connection-details .check-result {
  align-self: center; display: flex; align-items: center; flex-wrap: wrap; gap: 0 7px;
  font-size: 12px; font-variant-numeric: tabular-nums;
}
.connection-details .check-result small { margin-top: 0; }
.connection-details .actions { justify-self: end; }
.service-grid .row-hint { margin: 12px 0 0; }
.service-grid + .summary { margin-top: var(--space); padding: 0 4px; border: 0; }
/* A filtered service can use the whole row, with its accounts side by side. */
.service-grid .provider:only-of-type { grid-column: 1/-1; }
.service-grid .provider:only-of-type ul { display: grid; grid-template-columns: var(--service-columns); gap: var(--space); }
.service-grid .provider:only-of-type .account-row { padding-top: 14px; border-top: 1px solid var(--line); }
@container account (min-width: 560px) {
  .connection-details { grid-template-columns: minmax(0,1fr) auto auto auto; grid-template-rows: auto; align-items: center; gap: var(--space); }
}
@container account (max-width: 257px) {
  .connection-details .identity { grid-column: 1/-1; }
  .connection-details .status { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; max-width: none; grid-column: 1/-1; text-align: left; }
  .connection-details { row-gap: 8px; }
}
.account-grid, .account-grid + .summary { margin-inline: 20px; }
.account-grid { font-size: 13px; }
.columns { display: grid; grid-template-columns: minmax(160px,1.1fr) minmax(140px,1.35fr) minmax(112px,.86fr) minmax(84px,.78fr) minmax(90px,.84fr) 183px; gap: 12px; align-items: center; padding: 0 14px; }
.captions { color: var(--muted); background: var(--soft); padding-block: 12px; border-radius: 12px; font-weight: 500; }
.account-grid .account-row { padding: 15px 0; }
.account-grid .account-row:hover { background: var(--soft); border-radius: 12px; }
.account-grid .account-row:hover .actions :deep([data-variant=secondary]) { background: var(--panel); }
.account-grid .provider + .provider, .account-grid .account-row + .account-row { border-top: 1px solid var(--line); }
.columns > * { min-width: 0; }
.account-name { text-align: left; min-height: 24px; font-weight: 595; }
.account-name:hover, .check-result button:hover, a:hover { text-decoration: underline; text-underline-offset: 3px; }
.account-row small { display: block; margin-top: 3px; color: var(--muted); font-size: 12px; }
.continuation { visibility: hidden; }
.account-grid .status :deep(.ui-badge) { background: none; padding: 0; font-size: 13px; }
.projects { display: grid; justify-items: start; gap: 4px; }
a { display: inline-flex; align-items: center; gap: 5px; min-height: 26px; color: var(--teal); font-size: 13px; font-weight: 480; }
.actions { display: flex; align-items: center; gap: 3px; justify-content: flex-end; }
.row-hint { display: flex; gap: 7px; font-size: 13px; margin: 8px 14px 0; line-height: 1.55; }
.row-hint:has(a) { flex-wrap: wrap; color: var(--muted); }
.summary { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px; color: var(--muted); border-top: 1px solid var(--line); padding: 16px 14px; font-size: 12px; }
@container accounts (min-width: 700px) and (max-width: 945px) {
  .account-grid, .account-grid + .summary { margin-inline: 10px; }
  .columns {
    grid-template-columns: minmax(0,1.17fr) minmax(0,1.25fr) minmax(104px,.9fr) minmax(78px,.7fr) minmax(0,.88fr) 148px;
    gap: 8px;
    padding-inline: 9px;
  }
  .row-hint { margin-inline: 9px; }
  .actions > button { padding-inline: 8px; }
}
@container accounts (min-width: 700px) and (max-width: 800px) {
  .columns { grid-template-columns: minmax(0,1.14fr) minmax(0,1.22fr) 100px 73px minmax(0,.87fr) 120px; }
  .actions :deep(.ui-button > .ui-button__icon) { display: none; }
}
@container accounts (max-width: 699px) {
  .account-grid, .account-grid + .summary { margin-inline: 10px; }
  .captions { display: none; }
  .account-row .columns { grid-template-columns: minmax(0,1fr) minmax(0,1fr) auto; gap: 11px 9px; padding-inline: 10px; }
  .service { grid-column: span 2; visibility: visible; }
  .actions { grid-area: 1/3; }
  .projects { grid-area: 2/3; max-width: 190px; }
  .identity { grid-column: span 2; }
  .check-result { grid-column: 2/-1; justify-self: end; }
  .status, .check-result { display: flex; gap: 7px; align-items: center; flex-wrap: wrap; }
  .status small, .check-result small { margin-top: 0; }
  .account-grid .account-row { padding: 17px 0; }
  .provider { border-top: 1px solid var(--line); }
  .status::before, .check-result::before { color: var(--muted); font-size: 12px; }
  .status::before { content: "Account status"; }
  .check-result::before { content: "Last test"; }
}
@container accounts (max-width: 515px) {
  .account-row .columns { grid-template-columns: minmax(0,1fr) minmax(0,1fr); gap: 10px; }
  .service { grid-area: 1/1/2/-1; }
  .identity { grid-column: 1/-1; }
  .status { grid-column: 1; }
  .status, .check-result { flex-direction: column; align-items: start; gap: 3px; }
  .check-result { grid-column: 2; align-items: end; }
  .projects { grid-area: 4/1/5/-1; display: flex; flex-wrap: wrap; max-width: none; gap: 8px; }
  .actions { grid-area: 5/1/6/-1; }
  .row-hint { margin-inline: 10px; }
}
</style>
