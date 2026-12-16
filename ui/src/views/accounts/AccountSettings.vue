<script setup lang="ts">
import { computed } from 'vue'

import type { SchemaAuthProviderOut } from '@/api'
import { UiButton, UiCallout, UiIcon } from '@/components/ui'
import { useProjectsStore } from '@/stores/projects'
import { providerSetupGuidance } from '@/views/connections/providerSetup'
import ConnectionCredentialFields from '@/views/connections/ConnectionCredentialFields.vue'
import ConnectionProviderSetupGuidance from '@/views/connections/ConnectionProviderSetupGuidance.vue'
import type { AuthMethod } from '@/views/connections/types'
import AccountSetupFlow, { type AccountSetupStep } from './AccountSetupFlow.vue'
import NativeAccountAuthorizationPanel from './NativeAccountAuthorizationPanel.vue'
import NativeAccountSessionPanel from './NativeAccountSessionPanel.vue'
import TelegramApplicationSetupSection from './TelegramApplicationSetupSection.vue'
import TelegramProxySetupSection from './TelegramProxySetupSection.vue'
import type { AccountCredentials } from './useAccountCredentials'

const props = defineProps<{
  editor: AccountCredentials
  telegramStage: 'details' | 'signin' | 'ready'
}>()
const emit = defineEmits<{ submit: [] }>()
const editor = props.editor
const projects = useProjectsStore()
const attachedProjects = computed(() => editor.managedAccount?.project_ids.map(id =>
  projects.items.find(project => project.id === id)?.name ?? 'Project ' + id) ?? [])
const currentMethod = computed(() => editor.selectedProvider ? editor.selectedMethod(editor.selectedProvider) : null)
const isTelegram = computed(() => editor.selectedProvider?.key === 'telegram')
const isTelegramUser = computed(() => isTelegram.value && currentMethod.value?.config?.account_kind === 'user')
const isTelegramBot = computed(() => isTelegram.value && currentMethod.value?.config?.account_kind === 'bot')
const isTelegramNative = computed(() => isTelegramUser.value || isTelegramBot.value)

const setupSteps = computed<AccountSetupStep[]>(() => {
  if (!isTelegramNative.value) return []
  return [
    {
      key: 'details',
      label: 'Account details',
      state: props.telegramStage === 'details' ? 'current' : 'complete',
    },
    {
      key: 'signin',
      label: isTelegramBot.value ? 'Verify bot' : 'Sign in',
      state:
        props.telegramStage === 'signin'
          ? 'current'
          : props.telegramStage === 'ready'
            ? 'complete'
            : 'upcoming',
    },
    {
      key: 'ready',
      label: 'Ready',
      state: props.telegramStage === 'ready' ? 'current' : 'upcoming',
    },
  ]
})
const accountFields = computed(() =>
  editor
    .methodFields(currentMethod.value)
    .filter(
      (field) =>
        !isTelegram.value ||
        (!field.key.startsWith('proxy_') && !['api_id', 'api_hash'].includes(field.key)),
    ),
)
const proxyFields = computed(() =>
  isTelegram.value
    ? editor.methodFields(currentMethod.value).filter((field) => field.key.startsWith('proxy_'))
    : [],
)

function accountMethodDescription(method: AuthMethod): string {
  if (method.config?.account_kind === 'user')
    return 'Sign in with a phone number and the challenge Telegram requests.'
  if (method.config?.account_kind === 'bot')
    return 'Use the token issued by BotFather for this bot.'
  return method.description ?? ''
}

function credentialFieldValues(provider: SchemaAuthProviderOut, method: AuthMethod | null) {
  if (!method) return {}
  return Object.fromEntries(
    (method.fields ?? []).map((field) => [
      field.key,
      editor.fieldValue(provider.key, method.key, field.key),
    ]),
  )
}

function updateCredentialField(
  provider: SchemaAuthProviderOut,
  method: AuthMethod,
  update: { fieldKey: string; value: string | number | null },
) {
  editor.setFieldValue(provider.key, method.key, update.fieldKey, update.value)
}
</script>

<template>
  <AccountSetupFlow
    :steps="setupSteps"
    aria-label="Telegram Account setup"
  >
    <form
      v-if="!isTelegramNative || telegramStage === 'details'"
      id="account-credential-form"
      autocomplete="off"
      novalidate
      @submit.prevent="emit('submit')"
    >
      <fieldset
        :disabled="Boolean(editor.busyAction)"
        class="grid min-w-0 gap-4"
      >
        <UiCallout
          v-if="editor.editing && attachedProjects.length > 1"
          tone="warning"
          density="compact"
        >
          Used by {{ attachedProjects.join(', ') }}. Changes affect every attached project.
        </UiCallout>
        <UiCallout
          v-if="editor.authorizationPending"
          tone="warning"
        >
          Account saved. Reconnect to continue authorization with these settings.
        </UiCallout>
        <UiCallout
          v-if="isTelegramNative && editor.nativeAccountDraftDirty"
          tone="warning"
          density="compact"
        >
          Save your changes before continuing Telegram authorization.
        </UiCallout>
        <div
          v-if="editor.selectedProvider"
          class="grid gap-4"
        >
          <template v-if="editor.supportsCredential(editor.selectedProvider)">
            <ConnectionCredentialFields
              :auth-methods="editor.authMethods(editor.selectedProvider)"
              :selected-method-key="editor.selectedMethodKey(editor.selectedProvider)"
              :selected-method="currentMethod"
              :display-name-value="editor.displayNameValue(editor.selectedProvider.key, currentMethod?.key ?? '')"
              :fields="accountFields"
              :input-type="editor.inputType"
              :is-secret-field="editor.isSecretField"
              :has-field-options="editor.hasFieldOptions"
              :field-options="editor.fieldOptions"
              :field-values="credentialFieldValues(editor.selectedProvider, currentMethod)"
              :field-errors="editor.fieldErrors"
              :editing="editor.editing"
              :secret-present="editor.editingSecretPresent"
              :method-description="isTelegram ? accountMethodDescription : undefined"
              :show-selected-method-description="!isTelegram"
              :show-editing-method-hint="!isTelegram"
              @select-method="editor.setSelectedMethod(editor.selectedProvider.key, $event)"
              @update:display-name="
                editor.setDisplayNameValue(editor.selectedProvider.key, currentMethod?.key ?? '', $event)
              "
              @update:field="
                currentMethod && updateCredentialField(editor.selectedProvider, currentMethod, $event)
              "
            >
              <template
                v-if="isTelegramNative && !editor.editing"
                #before-account-fields
              >
                <UiCallout
                  v-if="editor.telegramApplicationConfigured === null"
                  :tone="editor.telegramApplicationError ? 'danger' : 'info'"
                  density="compact"
                >
                  {{ editor.telegramApplicationError ?? 'Checking saved Telegram application setup…' }}
                  <template
                    v-if="editor.telegramApplicationError"
                    #actions
                  >
                    <UiButton
                      size="sm"
                      variant="secondary"
                      :loading="editor.telegramApplicationBusy"
                      @click="editor.refreshTelegramApplicationStatus()"
                    >
                      Retry
                    </UiButton>
                  </template>
                </UiCallout>
                <TelegramApplicationSetupSection
                  v-else-if="!editor.telegramApplicationConfigured && currentMethod"
                  :api-id="editor.fieldValue(editor.selectedProvider.key, currentMethod.key, 'api_id')"
                  :api-hash="editor.fieldValue(editor.selectedProvider.key, currentMethod.key, 'api_hash')"
                  :errors="editor.fieldErrors"
                  @update:api-id="
                    editor.setFieldValue(editor.selectedProvider.key, currentMethod.key, 'api_id', $event)
                  "
                  @update:api-hash="
                    editor.setFieldValue(editor.selectedProvider.key, currentMethod.key, 'api_hash', $event)
                  "
                />
                <p
                  v-if="isTelegramUser"
                  class="text-xs leading-5 text-fg-muted"
                >
                  Your phone number and sign-in challenge come after saving this Account.
                </p>
              </template>
            </ConnectionCredentialFields>

            <p
              v-if="isTelegram && editor.editing"
              class="text-xs leading-5 text-fg-muted"
            >
              This Account keeps its {{ currentMethod?.label ?? 'selected' }} sign-in method. Create
              another Account to switch between bot and user.
            </p>

            <TelegramProxySetupSection
              v-if="isTelegram && currentMethod"
              :key="`${editor.selectedProvider.key}:${currentMethod.key}:${editor.editing ? 'edit' : 'new'}`"
              :fields="proxyFields"
              :input-type="editor.inputType"
              :is-secret-field="editor.isSecretField"
              :has-field-options="editor.hasFieldOptions"
              :field-options="editor.fieldOptions"
              :field-values="credentialFieldValues(editor.selectedProvider, currentMethod)"
              :field-errors="editor.fieldErrors"
              :editing="editor.editing"
              :secret-present="editor.editingSecretPresent"
              @update:field="updateCredentialField(editor.selectedProvider, currentMethod, $event)"
            />

            <UiCallout
              v-if="editor.providerMessages[editor.selectedProvider.key]"
              :tone="editor.providerMessages[editor.selectedProvider.key].tone"
              density="compact"
            >
              {{ editor.providerMessages[editor.selectedProvider.key].text }}
            </UiCallout>

            <UiCallout
              v-if="isTelegramUser && editor.nativeSession?.desired_connected"
              tone="warning"
              density="compact"
            >
              Disconnect the Telegram session before changing application or proxy settings. An
              Account name change can be saved while connected.
            </UiCallout>
          </template>
          <UiCallout
            v-else
            tone="info"
          >
            No credential required.
          </UiCallout>
          <details
            v-if="!isTelegram && providerSetupGuidance(editor.selectedProvider)"
            class="border-t border-subtle pt-3"
          >
            <summary class="focus-ring flex min-h-9 w-fit cursor-pointer items-center gap-2 rounded text-[13px] font-medium text-fg-link">
              <UiIcon
                name="chevron-down"
                class="size-4"
                aria-hidden="true"
              />
              Setup and permissions
            </summary>
            <ConnectionProviderSetupGuidance
              :provider="editor.selectedProvider"
              :editing="editor.editing"
            />
          </details>
        </div>
      </fieldset>
    </form>

    <div
      v-else
      class="grid gap-4"
    >
      <div class="flex items-start justify-between gap-3">
        <p class="text-xs leading-5 text-fg-muted">
          {{
            telegramStage === 'ready'
              ? 'Your authorization is saved on this device.'
              : isTelegramBot
                ? 'Retry verification with the saved bot token.'
                : 'Complete the challenge Telegram requests.'
          }}
        </p>
      </div>
      <UiCallout
        v-if="editor.selectedProvider && editor.providerMessages[editor.selectedProvider.key]"
        :tone="editor.providerMessages[editor.selectedProvider.key].tone"
        density="compact"
      >
        {{ editor.providerMessages[editor.selectedProvider.key].text }}
      </UiCallout>
      <NativeAccountAuthorizationPanel
        :key="`${editor.nativeAuthorization?.credential_ref ?? 'pending'}:${editor.nativeAuthorization?.challenge?.generation ?? editor.nativeAuthorization?.generation ?? 'none'}:${editor.nativeAuthorization?.challenge?.kind ?? editor.nativeAuthorization?.status ?? 'none'}`"
        :state="editor.nativeAuthorization"
        :account-kind="isTelegramBot ? 'bot' : 'user'"
        :mode="editor.nativeAuthorizationMode"
        :allows-qr="editor.nativeAuthorizationAllowsQr"
        :busy="editor.nativeAuthorizationBusy"
        :session-available="editor.nativeSessionActive"
        :dirty="editor.nativeAccountDraftDirty"
        @update:mode="editor.setNativeAuthorizationMode($event)"
        @start="editor.restartNativeAuthorization($event)"
        @submit="editor.submitNativeAuthorization($event)"
        @cancel="editor.cancelNativeAuthorization($event)"
        @refresh="editor.refreshNativeAuthorization()"
      />
      <NativeAccountSessionPanel
        v-if="telegramStage === 'ready' && editor.nativeSessionActive"
        :state="editor.nativeSession"
        :busy="editor.nativeSessionBusy"
        :dirty="editor.nativeAccountDraftDirty"
        @connect="editor.connectNativeSession()"
        @disconnect="editor.disconnectNativeSession()"
        @refresh="editor.refreshNativeSession()"
      />
    </div>
  </AccountSetupFlow>
</template>
