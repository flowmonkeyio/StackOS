<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, useTemplateRef } from 'vue'
import { onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'

import { UiButton, UiCallout, UiIcon, UiPageHeader, UiPageShell, UiPopover } from '@/components/ui'
import { formatAbsoluteDateTime } from '@/lib/stackos/time'
import { useProjectsStore } from '@/stores/projects'
import AccountInventory from './accounts/AccountInventory.vue'
import AddAccountPanel from './accounts/AddAccountPanel.vue'
import { useAccountCredentials } from './accounts/useAccountCredentials'
import type { OAuthReturnStatus } from './connections/types'

const route = useRoute()
const router = useRouter()
const projects = useProjectsStore()
const inventory = useTemplateRef<InstanceType<typeof AccountInventory>>('inventory')
const editor = useAccountCredentials(computed(() => null))
const stale = computed(() => editor.loaded && !!editor.accountsError)
const issues = computed(() => [
  { title: 'Could not check which bots use these Accounts', text: editor.usageError, at: editor.usageReadAt },
  { title: 'Could not load project names', text: projects.error, at: null },
].filter(issue => issue.text))
let retired = false
onBeforeUnmount(() => { retired = true })

function handleOAuthReturn(): void {
  const rawStatus = route.query.oauth_status
  const statuses = new Set<OAuthReturnStatus>([
    'connected',
    'denied',
    'expired',
    'repair-required',
    'error',
  ])
  const status =
    rawStatus === 'stale-attempt'
      ? 'expired'
      : typeof rawStatus === 'string' && statuses.has(rawStatus as OAuthReturnStatus)
        ? (rawStatus as OAuthReturnStatus)
        : null
  if (!status) return
  editor.applyOAuthReturn(
    status,
    typeof route.query.provider_key === 'string' ? route.query.provider_key : null,
  )
  const query = { ...route.query }
  delete query.oauth_status
  delete query.provider_key
  void router.replace({ query })
}

function clearQuery() {
  if (!route.query.account || retired) return
  const query = { ...route.query }
  delete query.account
  void router.replace({ query })
}
async function load() {
  await Promise.all([editor.load(), projects.refresh()])
  if (retired || editor.panelOpen || !editor.loaded) return
  handleOAuthReturn()
  if (typeof route.query.account === 'string') editor.openManageAccount(route.query.account)
}
async function refresh(event: MouseEvent) {
  const button = event.currentTarget
  const restore = button instanceof HTMLButtonElement && document.activeElement === button
  const path = route.fullPath
  await load()
  await nextTick()
  if (!restore || retired || route.fullPath !== path || editor.panelOpen || document.activeElement !== document.body) return
  if (!button.isConnected) inventory.value?.focusSearch()
  else if (!button.disabled) button.focus({ preventScroll: true })
}
onMounted(load)
onBeforeRouteUpdate(to => {
  if (!editor.panelOpen && typeof to.query.account === 'string' && editor.loaded)
    editor.openManageAccount(to.query.account)
})
</script>

<template>
  <UiPageShell>
    <UiPageHeader
      title="Accounts"
      description="Set up provider Accounts once, then reuse them across projects."
    >
      <template #titleMeta>
        <span
          class="sr-only"
          role="status"
        >
          <template v-if="stale">
            Could not refresh Accounts.
            <template v-if="editor.accountsReadAt">Showing data from <time :datetime="editor.accountsReadAt">{{ formatAbsoluteDateTime(editor.accountsReadAt) }}</time>.</template>
          </template>
        </span>
        <UiPopover
          v-if="stale"
          aria-label="Could not refresh Accounts"
          :width="340"
        >
          <template #trigger="{ toggle, open }">
            <button
              type="button"
              data-popover-trigger
              class="focus-ring flex min-h-7 items-center gap-1 text-[13px] font-medium text-warning-fg hover:underline"
              aria-label="Stale data · Refresh details"
              aria-haspopup="dialog"
              :aria-expanded="open"
              @click="toggle"
            >
              <UiIcon
                name="alert-triangle"
                class="size-4"
              />
              Stale data
              <UiIcon
                name="chevron-down"
                class="size-4"
              />
            </button>
          </template>
          <div class="grid gap-2 p-3 text-sm">
            <strong>Could not refresh Accounts</strong>
            <p v-if="editor.accountsReadAt">
              Showing data from <time :datetime="editor.accountsReadAt">{{ formatAbsoluteDateTime(editor.accountsReadAt) }}</time>.
            </p>
            <p class="text-fg-muted">
              {{ editor.accountsError }}
            </p>
          </div>
        </UiPopover>
      </template>
      <template #actions>
        <UiButton
          :key="stale ? 'retry' : 'refresh'"
          icon-left="refresh"
          :variant="stale ? 'secondary' : 'ghost'"
          :icon-only="!stale"
          :aria-label="stale ? undefined : 'Refresh accounts'"
          :title="stale ? undefined : 'Refresh accounts'"
          :loading="editor.loading"
          :disabled="!!editor.busyAction"
          @click="refresh"
        >
          <span :class="{ 'sr-only': !stale }">{{ stale ? 'Retry' : 'Refresh' }}</span>
        </UiButton>
        <UiButton
          variant="primary"
          icon-left="plus"
          :disabled="!editor.loaded || !!editor.busyAction"
          @click="editor.openAddAccount()"
        >
          Add Account
        </UiButton>
      </template>
    </UiPageHeader>
    <UiCallout
      v-for="issue in issues"
      :key="issue.title"
      :title="issue.title"
      :tone="issue.at ? 'warning' : 'danger'"
    >
      <span v-if="issue.at"> Showing data from <time :datetime="issue.at">{{ formatAbsoluteDateTime(issue.at) }}</time>.</span>
      <details>
        <summary class="focus-ring min-h-6 w-fit cursor-pointer">
          Technical details
        </summary>{{ issue.text }}
      </details>
      <template #actions>
        <UiButton
          size="sm"
          :loading="editor.loading"
          @click="refresh"
        >
          Retry
        </UiButton>
      </template>
    </UiCallout>
    <UiCallout
      v-if="editor.oauthReturnMessage"
      :tone="editor.oauthReturnMessage.tone"
    >
      {{ editor.oauthReturnMessage.text }}
    </UiCallout>
    <AccountInventory
      ref="inventory"
      :editor="editor"
      @add="editor.openAddAccount"
      @retry="load"
    />
    <AddAccountPanel
      :key="editor.drawerVisit"
      :editor="editor"
      @close="clearQuery"
    />
  </UiPageShell>
</template>
