<script setup lang="ts">
import { computed, ref } from 'vue'

import StatusBadge from '@/components/StatusBadge.vue'
import ProviderMark from '@/components/domain/ProviderMark.vue'
import {
  UiButton, UiCallout, UiEmptyState, UiIcon, UiIconButton, UiLoadingState,
} from '@/components/ui'
import { formatAbsoluteDateTime, formatRelativeDateTime } from '@/lib/stackos/time'
import { useProjectsStore } from '@/stores/projects'
import {
  accountLabel, accountRowNeedsAttention, connectionActionKey, connectionStatusKey,
  credentialVerificationMessage, formatAuthType, methodLabel, providerGroupLabel,
  serviceName, telegramAuthorizationSaved,
} from '../connections/formatters'
import type { ConnectionCredentials } from '../connections/useConnectionCredentials'
import type { AccountCredentials, AccountRow } from './useAccountCredentials'
import AccountFilters from './AccountFilters.vue'
import { accountGroups, categoryOptions, filterAccounts } from './viewModel'

const props = defineProps<{ editor: AccountCredentials; connections?: ConnectionCredentials }>()
defineEmits<{ add: [provider?: string]; retry: [] }>()
const projects = useProjectsStore()
const search = ref('')
const category = ref('')
const status = ref('')
const pinned = ref<string | null>(null)
const rows = computed(() => props.connections?.activeConnections ?? props.editor.accounts)
const groups = computed(() => props.connections?.serviceGroups ?? accountGroups(
  rows.value, props.editor.providerByKey, props.editor.initialAttention ?? new Set(),
))
const attention = computed(() => rows.value.filter(accountRowNeedsAttention).length)
const categories = computed(() => categoryOptions(groups.value.flatMap(group => group.provider ?? [])))
const loaded = computed(() => props.connections ? !!props.connections.authStatus : props.editor.loaded)
const busy = computed(() => props.connections?.loading ?? props.editor.loading)
const unavailable = computed(() => !loaded.value && (props.connections?.authError ?? props.editor.accountsError))
const available = computed(() => !props.editor.busyAction && (props.connections?.ready ?? props.editor.loaded))
const messages = computed(() => ({ ...props.connections?.connectionMessages, ...props.editor.accountMessages }))

function projectName(id: number) {
  return projects.items.find(item => item.id === id)?.name ?? 'Project ' + id
}
function uses(row: AccountRow) {
  return props.editor.communicationAccountUses.filter(usage => usage.credential_ref === row.id)
}
const visible = computed(() => filterAccounts(groups.value, search.value, category.value, status.value,
  props.editor.lastSavedRef ?? pinned.value, row => [
    ...row.project_ids.map(projectName), ...uses(row).map(use => use.profile_display_name),
  ]))
const count = computed(() => visible.value.reduce((sum, group) => sum + group.connections.length, 0))
function filtersChanged() {
  pinned.value = null
  props.editor.clearSavedRef()
}
function clear() {
  filtersChanged()
  status.value = ''
  category.value = ''
  search.value = ''
}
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
    class="inventory"
    :aria-label="connections ? 'Services' : 'Accounts by service'"
  >
    <UiLoadingState
      v-if="!loaded && (busy || !unavailable)"
      :label="connections ? 'Loading connections' : 'Loading Accounts'"
      shape="rows"
      size="lg"
    />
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
            @click="$emit('retry')"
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
        :count="rows.length"
        :connections="!!connections"
        :attention="attention"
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
        class="account-grid"
      >
        <div
          class="columns captions"
          aria-hidden="true"
        >
          <span>Service</span><span>Account</span><span>Account status</span><span>Last test</span>
          <span>{{ connections ? 'Connection method' : 'Projects' }}</span><span class="text-right">Actions</span>
        </div>
        <section
          v-for="group in visible"
          :key="group.providerKey"
          class="provider"
          :aria-label="serviceName(group)"
        >
          <ul :aria-label="serviceName(group) + (connections ? ' connections' : ' Accounts')">
            <li
              v-for="(row, index) in group.connections"
              :key="row.id"
              class="account-row"
              :data-attention="accountRowNeedsAttention(row) || undefined"
            >
              <div class="columns">
                <div
                  class="service flex items-center gap-2.5"
                  :class="{ continuation: index > 0 }"
                >
                  <ProviderMark
                    :name="serviceName(group)"
                    :provider-key="group.providerKey"
                    :plugin-slug="group.provider?.plugin_slug"
                    size="xs"
                  />
                  <div>
                    <strong :title="group.provider?.description">{{ serviceName(group) }}</strong>
                    <small v-if="connections && group.provider">{{ providerGroupLabel(group.provider) }}</small>
                  </div>
                  <UiIconButton
                    :aria-label="connections ? 'Add ' + serviceName(group) + ' connection' : 'Add another ' + serviceName(group) + ' Account'"
                    size="sm"
                    variant="ghost"
                    class="add-more"
                    :disabled="!available"
                    @click="$emit('add', group.providerKey)"
                  >
                    <UiIcon
                      name="plus"
                      class="size-4"
                      aria-hidden="true"
                    />
                  </UiIconButton>
                </div>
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
                  <small v-else-if="!connections">{{ group.provider ? methodLabel(group.provider, row.auth_method_key) : formatAuthType(row.auth_type) }}</small>
                </div>
                <div class="status">
                  <StatusBadge
                    domain="connection"
                    :status="connectionStatusKey(row)"
                  />
                  <small v-if="telegramAuthorizationSaved(row)">{{ row.auth_method_key === 'tdlib-user-session' ? 'Sign-in saved' : 'Authorization saved' }}</small>
                  <small
                    v-if="row.expires_at"
                    :title="formatAbsoluteDateTime(row.expires_at)"
                  >expires {{ formatRelativeDateTime(row.expires_at) }}</small>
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
                  <small :title="formatAbsoluteDateTime(row.last_tested_at ?? row.last_test?.checked_at)">
                    {{ editor.busyAction === connectionActionKey(row.id,'test') ? 'Checking…' :
                      row.last_tested_at || row.last_test?.checked_at ? formatRelativeDateTime(row.last_tested_at ?? row.last_test?.checked_at) : 'No test yet' }}
                  </small>
                </div>
                <span
                  v-if="connections"
                  class="method"
                >{{ group.provider ? methodLabel(group.provider, row.auth_method_key) : formatAuthType(row.auth_type) }}</span>
                <div
                  v-else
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
        <footer class="summary">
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
      </div>
    </template>
  </section>
</template>

<style scoped>
.inventory { container-type: inline-size; border-radius: var(--radius); background: var(--panel); overflow-wrap: anywhere; }
.account-grid { margin: 0 20px; font-size: 13px; }
.columns { display: grid; grid-template-columns: minmax(160px,1.1fr) minmax(140px,1.35fr) minmax(112px,.86fr) minmax(84px,.78fr) minmax(90px,.84fr) 183px; gap: 12px; align-items: center; padding: 0 14px; }
.captions { color: var(--muted); background: var(--soft); padding-block: 12px; border-radius: 12px; font-weight: 500; }
.account-row { padding: 15px 0; }
.account-row:hover { background: var(--soft); border-radius: 12px; }
.account-row:hover .actions :deep([data-variant=secondary]) { background: var(--panel); }
.provider + .provider, .account-row + .account-row { border-top: 1px solid var(--line); }
.columns > * { min-width: 0; }
.columns strong, .account-name { font-weight: 595; }
.account-name { text-align: left; min-height: 24px; }
.account-name:hover, .check-result button:hover, a:hover { text-decoration: underline; text-underline-offset: 3px; }
.account-row small { display: block; margin-top: 3px; color: var(--muted); font-size: 12px; }
.add-more { opacity: 0; margin-left: auto; }
.account-row:hover .add-more, .add-more:focus-visible { opacity: 1; }
@media (hover: none) { .add-more { opacity: 1; } }
.continuation { visibility: hidden; }
.status :deep(.ui-badge) { background: none; padding: 0; font-size: 13px; }
.projects { display: grid; justify-items: start; gap: 4px; }
a { display: inline-flex; align-items: center; gap: 5px; min-height: 26px; color: var(--teal); font-size: 13px; font-weight: 480; }
.actions { display: flex; align-items: center; gap: 3px; justify-content: flex-end; }
.row-hint { display: flex; gap: 7px; font-size: 13px; margin: 8px 14px 0; line-height: 1.55; }
.row-hint:has(a) { flex-wrap: wrap; color: var(--muted); }
.summary { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px; color: var(--muted); border-top: 1px solid var(--line); padding: 16px 14px; font-size: 12px; }
@container (min-width: 700px) and (max-width: 945px) {
  .account-grid { margin-inline: 10px; }
  .columns {
    grid-template-columns: minmax(0,1.17fr) minmax(0,1.25fr) minmax(104px,.9fr) minmax(78px,.7fr) minmax(0,.88fr) 148px;
    gap: 8px;
    padding-inline: 9px;
  }
  .service { gap: 6px; position: relative; }
  .service:has(.provider-mark--wordmark) { align-items: flex-start; flex-direction: column; }
  .add-more { position: absolute; left: 0; background: var(--soft); }
  .service:not(:hover) .add-more:not(:focus-visible) { opacity: 0; }
  .add-more:focus-visible { background: var(--hover); }
  .row-hint { margin-inline: 9px; }
  .actions > button { padding-inline: 8px; }
}
@container (min-width: 700px) and (max-width: 800px) {
  .columns { grid-template-columns: minmax(0,1.14fr) minmax(0,1.22fr) 100px 73px minmax(0,.87fr) 120px; }
  .actions :deep(.ui-button > .ui-button__icon) { display: none; }
}
@container (max-width: 699px) {
  .account-grid { margin-inline: 10px; }
  .captions { display: none; }
  .account-row .columns { grid-template-columns: minmax(0,1fr) minmax(0,1fr) auto; gap: 11px 9px; padding-inline: 10px; }
  .service { grid-column: span 2; visibility: visible; }
  .service small { display: none; }
  .actions { grid-area: 1/3; }
  .method, .projects { grid-area: 2/3; max-width: 190px; }
  .identity { grid-column: span 2; }
  .check-result { grid-column: 2/-1; justify-self: end; }
  .status, .check-result { display: flex; gap: 7px; align-items: center; flex-wrap: wrap; }
  .status small, .check-result small { margin-top: 0; }
  .account-row { padding: 17px 0; }
  .provider { border-top: 1px solid var(--line); }
  .status::before, .check-result::before { color: var(--muted); font-size: 12px; }
  .status::before { content: "Account status"; }
  .check-result::before { content: "Last test"; }
}
@container (max-width: 515px) {
  .account-row .columns { grid-template-columns: minmax(0,1fr) minmax(0,1fr); gap: 10px; }
  .service { grid-area: 1/1/2/-1; }
  .add-more { opacity: 1; }
  .identity { grid-column: 1/-1; }
  .status { grid-column: 1; }
  .status, .check-result { flex-direction: column; align-items: start; gap: 3px; }
  .check-result { grid-column: 2; align-items: end; }
  .method, .projects { grid-area: 4/1/5/-1; display: flex; flex-wrap: wrap; max-width: none; gap: 8px; }
  .actions { grid-area: 5/1/6/-1; }
  .row-hint { margin-inline: 10px; }
}
</style>
