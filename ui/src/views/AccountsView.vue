<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted } from 'vue'
import { onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'

import { UiButton, UiCallout, UiPageHeader, UiPageShell } from '@/components/ui'
import { formatAbsoluteDateTime } from '@/lib/stackos/time'
import { useProjectsStore } from '@/stores/projects'
import AccountInventory from './accounts/AccountInventory.vue'
import AddAccountPanel from './accounts/AddAccountPanel.vue'
import { useAccountCredentials } from './accounts/useAccountCredentials'
import type { OAuthReturnStatus } from './connections/types'

const route = useRoute()
const router = useRouter()
const projects = useProjectsStore()
const editor = useAccountCredentials(computed(() => null))
const issues = computed(() => [
  { title: 'Could not refresh Accounts', text: editor.loaded && editor.accountsError, at: editor.accountsReadAt },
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
      <template #actions>
        <UiButton
          icon-left="refresh"
          :loading="editor.loading"
          :disabled="!!editor.busyAction"
          @click="load"
        >
          Refresh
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
          @click="load"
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
