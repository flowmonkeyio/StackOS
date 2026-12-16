<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'

import StatusBadge from '@/components/StatusBadge.vue'
import ProviderMark from '@/components/domain/ProviderMark.vue'
import {
  UiBadge, UiButton, UiCallout, UiConfirmDialog, UiIcon, UiInput, UiLoadingState, UiSelect, UiSidePanel,
} from '@/components/ui'
import { useProjectsStore } from '@/stores/projects'
import AttachAccountPanel from '../connections/AttachAccountPanel.vue'
import ConnectionServiceSelect from '../connections/ConnectionServiceSelect.vue'
import {
  connectionStatusKey,
} from '../connections/formatters'
import type { ConnectionCredentials } from '../connections/useConnectionCredentials'
import AccountOverview from './AccountOverview.vue'
import AccountSettings from './AccountSettings.vue'
import type { AccountCredentials } from './useAccountCredentials'
import { useAccountDrawer } from './useAccountDrawer'
import { categoryOptions } from './viewModel'

const props = defineProps<{ editor: AccountCredentials; connections?: ConnectionCredentials }>()
const emit = defineEmits<{ close: []; updated: [] }>()
const editor = props.editor
const connections = props.connections
const projects = useProjectsStore()
const router = useRouter()
const {
  discard, details, savedHere, search, category, accountSearch, account, managed, busy, testing,
  editing, provider, method, title, subtitle, editLabel, canSave, telegramStage, page, eligible,
  canAttach, reveal, select, chooseExisting, edit, close, confirmDiscard, requestClose, back,
  resetList, submit, test, attach, remove,
} = useAccountDrawer(editor, connections, event => {
  if (event === 'close') emit('close')
  else emit('updated')
})
const saveLabel = computed(() => {
  if (method.value?.interactive) return editor.editing ? 'Reconnect' : 'Connect'
  if (editor.editing) return 'Save changes'
  return method.value?.config?.account_kind === 'user' ? 'Save and continue' : 'Save and verify'
})
function plugins() {
  const id = editor.scope ?? projects.activeProject?.id
  close()
  void router.push(id ? '/projects/' + id + '/plugins' : '/?view=projects')
}
</script>

<template>
  <UiSidePanel
    ref="panel"
    :model-value="editor.panelOpen || !!connections?.attachPanelOpen"
    size="wide"
    :title="title"
    :description="subtitle"
    :back="back"
    @update:model-value="requestClose"
  >
    <template #header="{ titleId, descriptionId }">
      <div class="flex min-w-0 items-center gap-3">
        <ProviderMark
          v-if="account"
          :name="subtitle"
          :provider-key="account.provider_key"
          :plugin-slug="provider?.plugin_slug"
        />
        <div class="min-w-0">
          <h2
            :id="titleId"
            class="ui-sidepanel__title truncate"
            :title="title"
          >
            {{ title }}
          </h2>
          <p
            v-if="subtitle"
            :id="descriptionId"
            class="truncate text-[13px] text-fg-muted"
            :title="subtitle"
          >
            {{ subtitle }}
          </p>
        </div>
      </div>
    </template>
    <template
      v-if="!managed || account"
      #toolbar
    >
      <div class="account-tools">
        <template v-if="page === 'overview'">
          <h3 class="mr-auto font-medium">
            {{ savedHere ? 'Account saved' : 'Account overview' }}
          </h3>
          <UiBadge
            v-if="testing"
            tone="info"
            dot
          >
            Testing
          </UiBadge>
          <StatusBadge
            v-else-if="account"
            domain="connection"
            :status="connectionStatusKey(account)"
          />
        </template>
        <template v-else-if="page === 'settings' && provider">
          <ProviderMark
            v-if="!managed"
            :name="provider.name"
            :provider-key="provider.key"
            :plugin-slug="provider.plugin_slug"
            size="xs"
          />
          <h3
            class="mr-auto min-w-0 truncate font-medium"
            :title="provider.name"
          >
            {{ managed ? telegramStage === 'details' ? 'Connection settings' : 'Telegram sign-in' : provider.name }}
          </h3>
          <StatusBadge
            v-if="account && telegramStage === 'details'"
            domain="connection"
            :status="connectionStatusKey(account)"
          />
          <UiButton
            v-if="telegramStage !== 'details'"
            data-details
            size="sm"
            :disabled="busy"
            @click="details = true; resetList()"
          >
            Edit details
          </UiButton>
          <UiButton
            v-else-if="!managed && !editor.editing"
            size="sm"
            :disabled="busy"
            @click="back"
          >
            Change service
          </UiButton>
        </template>
        <h3
          v-else-if="connections && page === 'attach' && !connections.availableAccounts.length"
          class="font-medium"
        >
          Existing Accounts
        </h3>
        <template v-else-if="connections && page === 'attach'">
          <UiInput
            v-model="accountSearch"
            class="min-w-0 flex-1"
            data-autofocus
            type="search"
            aria-label="Find an account"
            placeholder="Find an account"
            @update:model-value="resetList"
          >
            <template #prefix>
              <UiIcon
                name="search"
                class="size-4"
                aria-hidden="true"
              />
            </template>
          </UiInput>
          <UiButton
            class="shrink-0 whitespace-nowrap"
            icon-left="plus"
            :disabled="busy"
            aria-label="New Account"
            @click="chooseExisting(false)"
          >
            New<span class="long"> Account</span>
          </UiButton>
        </template>
        <template v-else>
          <UiInput
            v-model="search"
            type="search"
            class="min-w-0 flex-1"
            data-autofocus
            aria-label="Find a service or method"
            placeholder="Find service"
            @update:model-value="resetList"
          >
            <template #prefix>
              <UiIcon
                name="search"
                class="size-4"
                aria-hidden="true"
              />
            </template>
          </UiInput>
          <UiSelect
            v-model="category"
            class="category"
            :options="categoryOptions(editor.visibleAuthProviders)"
            aria-label="Service category"
            @update:model-value="resetList"
          />
        </template>
      </div>
    </template>
    <UiLoadingState
      v-if="managed && !account && (connections?.loading || editor.loading)"
      label="Loading Account"
      shape="detail"
    />
    <UiCallout
      v-else-if="managed && !account"
      tone="warning"
    >
      {{ savedHere ? 'Account saved. Retry to load the latest details.' : '' }}
      {{ connections?.error || editor.error || (!savedHere ? 'This Account is no longer available.' : '') }}
      <template #actions>
        <UiButton
          size="sm"
          @click="connections ? connections.load() : editor.load()"
        >
          Retry
        </UiButton>
      </template>
    </UiCallout>
    <div
      v-else
      :key="page"
      class="account-step"
    >
      <UiCallout
        v-if="page === 'overview' && (editor.accountsError || connections?.authError)"
        class="mb-4"
        tone="warning"
      >
        The latest Account details could not be loaded. {{ editor.accountsError || connections?.authError }}
        <template #actions>
          <UiButton
            size="sm"
            :loading="connections?.loading ?? editor.loading"
            @click="connections ? connections.load() : editor.load()"
          >
            Retry
          </UiButton>
        </template>
      </UiCallout>
      <AccountOverview
        v-if="account && page === 'overview'"
        :account="account"
        :provider="provider || undefined"
        :project-id="editor.scope"
        :testing="testing"
        :busy="busy"
        :dirty="editor.draftDirty"
        :message="connections?.connectionMessages[account.id] ?? editor.accountMessages[account.id]"
        :retained-test="editor.accountTests[account.id]"
        :uses="editor.communicationAccountUses.filter(use => use.credential_ref === account?.id)"
        @remove="connections ? connections.requestDetach(account) : editor.requestRevoke(account)"
      />
      <AttachAccountPanel
        v-else-if="connections && page === 'attach'"
        :connections="connections"
        :accounts="eligible"
        @clear="accountSearch = ''"
      />
      <ConnectionServiceSelect
        v-else-if="page === 'catalog'"
        :providers="editor.visibleAuthProviders"
        :search="search"
        :category="category"
        @select="select"
        @plugins="plugins"
        @clear="search = ''; category = ''; reveal()"
      />
      <template v-else>
        <AccountSettings
          :editor="editor"
          :telegram-stage="telegramStage"
          @submit="submit"
        />
        <p
          v-if="telegramStage === 'details'"
          class="mt-5 flex items-center gap-2 text-[13px] text-fg-muted"
        >
          <UiIcon
            name="lock"
            class="size-4 shrink-0"
            aria-hidden="true"
          />
          Credentials stay in the local daemon.
        </p>
      </template>
    </div>
    <template #footer>
      <template v-if="page === 'overview'">
        <UiButton
          variant="ghost"
          :disabled="busy"
          @click="requestClose"
        >
          Close
        </UiButton>
        <template v-if="account">
          <UiButton
            v-if="!connections"
            :loading="testing"
            :disabled="busy || !!account.revoked_at || account.status === 'revoked'"
            aria-label="Test Account"
            @click="test"
          >
            Test<span class="long"> Account</span>
          </UiButton>
          <UiButton
            data-edit-account
            class="edit-account"
            variant="primary"
            :loading="editing"
            :disabled="busy || !provider || !!account.revoked_at"
            @click="edit"
          >
            {{ editLabel }}
          </UiButton>
        </template>
      </template>
      <template v-else-if="connections && page === 'attach'">
        <UiButton
          class="account-return"
          variant="ghost"
          :disabled="busy"
          @click="requestClose"
        >
          Cancel
        </UiButton>
        <UiButton
          v-if="!connections.availableAccounts.length"
          class="connection-submit"
          variant="primary"
          :disabled="busy"
          @click="chooseExisting(false)"
        >
          Create another Account
        </UiButton>
        <UiButton
          v-else
          class="connection-submit"
          variant="primary"
          :disabled="!canAttach || busy"
          :loading="!!connections.busyAction"
          @click="attach"
        >
          Attach Account
        </UiButton>
      </template>
      <template v-else-if="telegramStage !== 'details'">
        <UiButton
          v-if="managed"
          variant="ghost"
          :disabled="busy"
          @click="back"
        >
          Back
        </UiButton>
        <UiButton
          variant="primary"
          :disabled="busy"
          @click="requestClose"
        >
          {{ telegramStage === 'ready' ? 'Done' : 'Close' }}
        </UiButton>
      </template>
      <template v-else>
        <UiButton
          data-back
          class="account-return"
          variant="ghost"
          :disabled="busy"
          @click="back"
        >
          {{ page === 'catalog' && !connections || editor.editing && !managed && !editor.nativeAuthorizationActive ? 'Cancel' : 'Back' }}
        </UiButton>
        <UiButton
          :class="connections ? 'connection-submit' : 'account-submit'"
          variant="primary"
          type="submit"
          form="account-credential-form"
          :loading="!!editor.busyAction"
          :disabled="!canSave || busy"
          @click.prevent="submit"
        >
          {{ page === 'catalog' ? 'Save Account' : saveLabel }}
        </UiButton>
      </template>
    </template>
  </UiSidePanel>
  <UiConfirmDialog
    v-model="discard"
    title="Discard Account changes?"
    description="Closing this panel will clear the changes you have not saved."
    confirm-label="Discard changes"
    cancel-label="Keep editing"
    tone="danger"
    @confirm="confirmDiscard"
  />
  <UiConfirmDialog
    v-if="connections"
    :model-value="!!connections.pendingDetach"
    title="Detach this Account?"
    :description="connections.pendingDetach?.display_name + ' will stop being available to this project. The Account remains available elsewhere.'"
    confirm-label="Detach Account"
    cancel-label="Keep attached"
    tone="danger"
    :loading="busy"
    @update:model-value="!busy && (connections.pendingDetach = null)"
    @confirm="remove"
  />
  <UiConfirmDialog
    v-else
    :model-value="!!editor.pendingRevoke"
    :title="editor.pendingRevoke?.provider_key === 'cfobooth' ? 'Disconnect local Account?' : 'Revoke this Account?'"
    :description="editor.pendingRevoke?.provider_key === 'cfobooth'
      ? 'Remove ' + editor.pendingRevoke.display_name + ' and its key from this StackOS installation. This does not revoke the remote key. Use API key management in your CFOBooth organization to revoke it remotely.'
      : editor.pendingRevoke?.display_name + ' will stop working everywhere. This cannot be undone.'"
    :confirm-label="editor.pendingRevoke?.provider_key === 'cfobooth' ? 'Disconnect' : 'Revoke Account'"
    cancel-label="Keep Account"
    tone="danger"
    :loading="busy"
    @update:model-value="!busy && (editor.pendingRevoke = null)"
    @confirm="remove"
  />
</template>

<style scoped>
.account-tools { display: flex; min-height: 76px; gap: 12px; align-items: center; padding: 14px 22px; }
.category { flex: 0 0 31%; min-width: 132px; }
.edit-account { width: 164px; }
/* Reserve the widest label through service selection, details and Back. */
.account-return { min-inline-size: min(80px, 100%); }
.account-submit { min-inline-size: min(164px, 100%); }
.connection-submit { min-inline-size: min(196px, 100%); }
.account-step { animation: account-step-in 190ms cubic-bezier(.18,.76,.22,1); }
@keyframes account-step-in { from { opacity: .4; transform: translateX(10px); } }
@media (prefers-reduced-motion: reduce) { .account-step { animation: none; } }
@media (max-width: 560px) {
  .account-tools { gap: 8px; padding: 12px 15px; min-height: 70px; }
  .long { display: none; }
  .edit-account { width: 146px; }
}
@media (max-width: 360px) {
  .category { min-width: 119px; }
  .edit-account { width: 137px; }
}
@media (max-height: 480px) { .account-tools { min-height: 48px; padding-block: 5px; } }
</style>
