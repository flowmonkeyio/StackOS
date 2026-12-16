<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onBeforeUpdate, onUpdated, ref } from 'vue'

import {
  UiButton, UiEmptyState, UiIcon, UiLoadingState, UiSkeleton,
} from '@/components/ui'
import { canFocusControl, modalRoot, onModalChange } from '@/components/ui/overlayStack'
import { useProjectsStore } from '@/stores/projects'
import { connectionActionKey } from '../connections/formatters'
import type { ServiceGroup } from '../connections/types'
import type { ConnectionCredentials } from '../connections/useConnectionCredentials'
import type { AccountCredentials, AccountRow } from './useAccountCredentials'
import AccountFilters from './AccountFilters.vue'
import AccountServiceCard from './AccountServiceCard.vue'
import { accountGroups, accountOptions, categoryOptions, currentOption, filterAccounts, type AccountOption } from './viewModel'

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
const available = computed(() => !props.editor.busyAction && !props.connections?.busyAction && (props.connections?.ready ?? props.editor.loaded))
const messages = computed(() => ({ ...props.connections?.connectionMessages, ...props.editor.accountMessages }))

function projectName(id: number) {
  return projects.items.find(item => item.id === id)?.name ?? 'Project ' + id
}
const options = computed(() => accountOptions(groups.value,
  props.connections ? [] : props.editor.communicationAccountUses, projectName, messages.value, props.editor.accountTests))
// A fresh selection can target the same saved ID once it starts matching again.
type Choice = { value: string }
const preferences = ref(new Map<string, Choice>())
// Attention decides the first visible account once. A later warning belongs
// on the switcher and must not silently retarget Test or Manage.
const defaults = computed<Map<string, string>>(previous => {
  const selected = new Map<string, string>()
  for (const { providerKey, connections } of groups.value) {
    const active = currentOption(connections.map(row => options.value.get(row.id)!), previous?.get(providerKey))
    if (active) selected.set(providerKey, active.value)
  }
  return selected
})
const keepVisible = computed(() => props.editor.lastSavedRef ?? pinned.value)
// Filter before choosing a card's visible account. Filter counts never include a
// saved or tested exception unless the row also satisfies the requested filter.
const visible = computed(() => filterAccounts(groups.value, search.value, category.value, status.value,
  keepVisible.value, options.value))
const choices = computed(() => search.value || category.value
  ? filterAccounts(groups.value, search.value, category.value, '', null, options.value).flatMap(group => group.connections)
  : rows.value)
const filters = computed(() => [search.value, category.value, status.value])
type Card = { group: ServiceGroup; matches: AccountOption[]; active: AccountOption; choice?: Choice }
// Resolve the directory even when the grid is empty, so missing accounts
// and revoked access retire the old selection before a subsequent read.
const directory = computed<{ cards: Card[]; total: number; filters: string[] }>(previous => {
  const displayed = new Map(previous?.filters === filters.value
    ? previous.cards.map(card => [card.group.providerKey, card]) : [])
  const cards = visible.value.map(group => {
    const key = group.providerKey
    const matches = group.connections.map(row => options.value.get(row.id)!)
    const choice = preferences.value.get(key)
    const last = displayed.get(key)
    // Keep the current match across reads, even if a hidden preference starts
    // matching again. A new filter or an explicit choice starts a fresh selection.
    const retained = last && (!choice || last.choice === choice)
      ? matches.find(item => item.value === last.active.value) : undefined
    const active = matches.find(item => item.value === keepVisible.value) ?? retained ??
      currentOption(matches, choice?.value ?? defaults.value.get(key))!
    return { group, matches, active, choice }
  })
  return { cards, total: defaults.value.size, filters: filters.value }
})
const count = computed(() => visible.value.reduce((sum, group) => sum + group.connections.length, 0))
const serviceCount = computed(() => {
  const { total, cards } = directory.value
  const shown = cards.length
  return (shown === total ? total : shown + ' of ' + total) + (total === 1 ? ' service' : ' services')
})
function filtersChanged() {
  const saved = keepVisible.value && options.value.get(keepVisible.value)
  if (saved) preferences.value.set(saved.row.provider_key, { value: saved.value })
  pinned.value = null
  props.editor.clearSavedRef()
}
function choose(provider: string, value: string) {
  if (!available.value || options.value.get(value)?.row.provider_key !== provider) return
  if (keepVisible.value && options.value.get(keepVisible.value)?.row.provider_key === provider) filtersChanged()
  preferences.value.set(provider, { value })
}
function focusSearch() {
  const target = inventory.value?.querySelector<HTMLElement>('input[type="search"]') ??
    inventory.value?.querySelector<HTMLElement>('button:not(:disabled)')
  target?.focus({ preventScroll: true })
}
defineExpose({ focusSearch })
function clear() {
  filtersChanged()
  status.value = ''
  category.value = ''
  search.value = ''
  void nextTick(focusSearch)
}
let restoreRetryFocus = false
function retry(event: MouseEvent) {
  restoreRetryFocus = document.activeElement === event.currentTarget
  emit('retry')
}
onBeforeUpdate(() => {
  // A refresh may replace the picker when its search field appears or
  // disappears. The portaled search and its trigger control the same list.
  const active = document.activeElement
  if (active?.getAttribute('role') === 'combobox') {
    const trigger = inventory.value?.querySelector<HTMLButtonElement>('.service-head button[role="combobox"]:is(:focus, [aria-expanded="true"])')
    if (trigger && trigger.getAttribute('aria-controls') === active.getAttribute('aria-controls')) {
      const restore = rememberFocus(trigger, true)
      void nextTick(() => { if (!trigger.isConnected) restore?.() })
    }
  }
  if (busy.value) return
  for (const [provider, choice] of preferences.value) {
    if (options.value.get(choice.value)?.row.provider_key !== provider) preferences.value.delete(provider)
  }
  if (pinned.value && !options.value.has(pinned.value)) pinned.value = null
})
onUpdated(() => {
  if (!restoreRetryFocus || busy.value) return
  restoreRetryFocus = false
  if (document.activeElement !== document.body || inventory.value?.closest('[hidden]')) return
  focusSearch()
})
// Account controls are keyed by identity. Keep the service heading as a safe
// keyboard destination when a read or a detach removes the original control.
function rememberFocus(button: EventTarget | null, picker = false) {
  if (!(button instanceof HTMLButtonElement) || (!picker && document.activeElement !== button) || !inventory.value?.contains(button)) return
  const service = button.closest('.provider')
  const heading = service?.querySelector('h3')
  const neighbor = picker && (service?.nextElementSibling ?? service?.previousElementSibling)?.querySelector('h3')
  return (afterClose = false) => {
    // The closing confirmation or drawer may still hold focus between the
    // overlay's leave hook and the browser's blur of its inert content.
    const active = document.activeElement
    const leaving = afterClose && active?.closest('[aria-hidden="true"] > [role="dialog"][aria-modal="true"][inert]')
    if (active !== document.body && !leaving) return
    if (!inventory.value?.isConnected || inventory.value.closest('[hidden],[inert],[aria-hidden="true"]') ||
      !canFocusControl(inventory.value)) return
    const replacement = picker && service?.querySelector<HTMLButtonElement>('.service-head button[role="combobox"]:enabled')
    if (button.isConnected && !button.disabled) button.focus({ preventScroll: true })
    else if (replacement && replacement.isConnected) replacement.focus({ preventScroll: true })
    else if (heading?.isConnected) heading.focus({ preventScroll: true })
    else if (neighbor && neighbor.isConnected) neighbor.focus({ preventScroll: true })
    else focusSearch()
  }
}
let afterManage: ReturnType<typeof rememberFocus>
onBeforeUnmount(onModalChange(() => {
  if (!afterManage) return
  // Let the shared overlay restore its opener before supplying a fallback.
  void nextTick(() => {
    if (props.editor.panelOpen || modalRoot()) return
    afterManage?.(true)
    afterManage = undefined
  })
}))
function manage(row: AccountRow) {
  if (!available.value) return
  afterManage = rememberFocus(document.activeElement)
  filtersChanged()
  pinned.value = row.id
  props.editor.openManageAccount(row.id)
}
async function test(row: AccountRow, button: EventTarget | null) {
  if (!available.value) return
  const restore = rememberFocus(button)
  filtersChanged()
  pinned.value = row.id
  await props.editor.testAccount(row)
  await nextTick()
  restore?.()
}
</script>

<template>
  <section
    ref="inventory"
    class="inventory"
    :class="{ directory: (directory.total && loaded) || cold, global: !connections }"
    :aria-label="connections ? 'Services' : 'Accounts by service'"
  >
    <UiLoadingState
      v-if="cold"
      class="directory-loading"
      :label="connections ? 'Loading connections' : 'Loading Accounts'"
      shape="rows"
      size="lg"
    >
      <template #default>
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
            <div class="service-heading flex items-center gap-3">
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
                  v-if="!connections"
                  class="project-line"
                  width="56%"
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
        :attention="choices.filter(row => options.get(row.id)?.needsAttention).length"
        :untested="choices.filter(row => options.get(row.id)?.untested).length"
        :unattached="choices.filter(row => !row.project_ids.length).length"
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
        class="service-grid"
      >
        <AccountServiceCard
          v-for="{ group, active, matches } in directory.cards"
          :key="group.providerKey"
          :group="group"
          :choices="matches"
          :active="active"
          :project="!!connections"
          :available="available"
          :testing="editor.busyAction === connectionActionKey(active.value, 'test')"
          :project-name="projectName"
          @add="$emit('add', $event)"
          @choose="choose(group.providerKey, $event)"
          @manage="manage"
          @test="test"
        />
      </div>
      <footer
        v-if="count"
        class="summary"
      >
        <span>{{ count }} of {{ rows.length }} Accounts · {{ serviceCount }}</span>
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
.directory { background: transparent; }
.directory-loading { padding: 0; gap: 0; }
.directory-loading :deep([role=status]) { grid-area: 1/1; align-self: start; justify-self: start; z-index: 1; min-height: 40px; padding-inline: 16px; font-size: 13px; }
.directory-head { grid-area: 1/1; display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; gap: 12px; margin-bottom: var(--space); }
.directory-head :deep(.service-search) { display: grid; grid-template-columns: minmax(220px, 1fr) minmax(154px, .65fr); gap: 8px; flex: 1 1 390px; max-width: 515px; }
.global .pending-filters { width: 484px; }
.pending-filters { width: 360px; height: 40px; border-radius: 24px; background: var(--panel); }
.service-placeholder .service-heading { min-height: 50px; }
.service-placeholder .actions { height: 30px; }
@media (max-width: 740px), (pointer: coarse) {
  .pending-filters, .directory-loading :deep([role=status]) { min-height: 44px; }
  .service-placeholder .service-heading { min-height: 59px; }
  .service-placeholder .actions { height: 36px; }
}
@container (max-width: 950px) {
  .global .directory-head :deep(.service-search) { max-width: none; flex-basis: 100%; }
}
@container (max-width: 520px) {
  .global .pending-filters, .global .directory-loading :deep([role=status]) { min-height: 82px; width: 100%; border-radius: var(--radius); }
}
@container (max-width: 815px) {
  .directory-head :deep(.service-search) { max-width: none; flex-basis: 100%; }
}
@container (max-width: 420px) {
  .directory-head :deep(.service-search) { grid-template-columns: minmax(0, 1fr); }
  .pending-filters { width: 100%; }
}
@container (max-width: 365px) {
  .pending-filters, .directory-loading :deep([role=status]) { min-height: 82px; border-radius: var(--radius); }
}
.service-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 294px), 1fr));
  gap: var(--space);
}
.service-grid .provider {
  container: service / inline-size;
  display: flex; flex-direction: column; gap: 16px; min-width: 0;
  padding: var(--inset); border-radius: var(--radius); background: var(--panel);
}
.service-placeholder .connection-details {
  display: grid; grid-template-columns: minmax(0,1fr) auto; gap: 10px;
  align-items: start;
}
.service-placeholder .project-line { grid-column: 1/-1; }
.service-placeholder .check-result { align-self: center; }
.service-placeholder .actions { justify-self: end; }
.global .service-placeholder .actions { width: 132px; }
@container service (max-width: 246px) {
  .service-placeholder .identity, .service-placeholder .status { grid-column: 1/-1; }
}
.summary { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px; color: var(--muted); margin-top: var(--space); padding-inline: 4px; font-size: 12.5px; }
.summary a { display: inline-flex; align-items: center; gap: 5px; min-height: 26px; color: var(--teal); font-size: 13px; font-weight: 480; }
.summary a:hover { text-decoration: underline; text-underline-offset: 3px; }
</style>
