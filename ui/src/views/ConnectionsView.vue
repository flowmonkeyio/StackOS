<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'

import ComputerConnection from '@/components/domain/ComputerConnection.vue'
import ProjectPageHeader from '@/components/domain/ProjectPageHeader.vue'
import SubNav from '@/components/SubNav.vue'
import { UiButton, UiCallout, UiConfirmDialog, UiPageShell, UiSkeleton } from '@/components/ui'
import { useConnectedComputers } from '@/composables/useConnectedComputers'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'
import { useProjectScopedLoader } from '@/composables/useProjectScopedLoader'
import { useAuthStore } from '@/stores/auth'
import AddAccountPanel from './accounts/AddAccountPanel.vue'
import { useAccountCredentials } from './accounts/useAccountCredentials'
import AttachAccountPanel from './connections/AttachAccountPanel.vue'
import BotsPanel from './connections/BotsPanel.vue'
import ChannelsPanel from './connections/ChannelsPanel.vue'
import ConnectedServicesPanel from './connections/ConnectedServicesPanel.vue'
import ConnectionDiagnosticsPanel from './connections/ConnectionDiagnosticsPanel.vue'
import ConnectivityPanel from './connections/ConnectivityPanel.vue'
import ConnectivitySetupPanel from './connections/ConnectivitySetupPanel.vue'
import DestinationsPanel from './connections/DestinationsPanel.vue'
import HandoffRulesPanel from './connections/HandoffRulesPanel.vue'
import SlackBotSidePanel from './connections/SlackBotSidePanel.vue'
import { useCommunicationTopology } from './connections/useCommunicationTopology'
import { useConnectionCredentials } from './connections/useConnectionCredentials'
import { useIngressEndpointEditor } from './connections/useIngressEndpointEditor'
import { useSlackProfileEditor } from './connections/useSlackProfileEditor'
import type {
  CommunicationProfile,
  ConnectionSection,
  OAuthReturnStatus,
} from './connections/types'

const SECTION_KEYS: ConnectionSection[] = [
  'services',
  'computers',
  'bots',
  'channels',
  'destinations',
  'handoff-rules',
  'connectivity',
  'diagnostics',
]
const SERVER_SECTION_KEYS: ConnectionSection[] = ['services', 'computers']
const OAUTH_RETURN_STATUSES = new Set<OAuthReturnStatus>([
  'connected',
  'denied',
  'expired',
  'repair-required',
  'error',
])

const auth = useAuthStore()
const isServerMode = computed(() => auth.mode === 'server')
const route = useRoute()
const router = useRouter()

const { projectId, changesProjectScope } = useProjectRouteScope(route)
const accountAttachProjectId = computed<number | null>(() => projectId.value)
const computersState = useConnectedComputers({
  projectId,
  enabled: () => isServerMode.value,
  fallbackError: 'Computer status unavailable.',
})
const authorizedComputerCount = computed(
  () => computersState.computers.value.filter((item) => item.status === 'authorized').length,
)
const initialLoadComplete = ref(false)
const {
  authStatus,
  loading,
  error,
  attachPanelOpen,
  selectedAccountRef,
  providerFilter,
  busyAction,
  connectionMessages,
  pendingDetach,
  accountOptions,
  activeConnections,
  connectedConnections,
  attentionConnections,
  serviceGroups,
  connectedServiceCount,
  load: loadCredentials,
  openAddConnection,
  closeAttachPanel,
  selectAccount,
  attachSelectedAccount,
  requestDetach,
  confirmDetach,
} = useConnectionCredentials(projectId)
const {
  panelOpen: accountPanelOpen,
  busyAction: accountBusyAction,
  providerMessages,
  accountMessages,
  oauthReturnMessage,
  fieldErrors,
  editing,
  editingSecretPresent,
  nativeAuthorization,
  nativeAuthorizationActive,
  nativeAuthorizationMode,
  nativeAuthorizationAllowsQr,
  nativeAuthorizationBusy,
  nativeSession,
  nativeSessionActive,
  nativeSessionBusy,
  nativeAccountDraftDirty,
  telegramApplicationConfigured,
  telegramApplicationBusy,
  telegramApplicationError,
  refreshTelegramApplicationStatus,
  authMethods,
  selectedMethodKey,
  selectedMethod,
  setSelectedMethod,
  supportsCredential,
  inputType,
  isSecretField,
  methodFields,
  fieldOptions,
  hasFieldOptions,
  fieldValue,
  setFieldValue,
  displayNameValue,
  setDisplayNameValue,
  setSelectedProvider,
  visibleAuthProviders,
  providerOptions,
  selectedProvider,
  openAddAccount,
  openEditAccount,
  resetNativeAccountDraft,
  saveAccount: saveAccountAction,
  saveAndContinueNativeAuthorization: saveAndContinueNativeAuthorizationAction,
  startProvider: startProviderAction,
  restartNativeAuthorization,
  setNativeAuthorizationMode,
  refreshNativeAuthorization,
  refreshNativeSession,
  connectNativeSession,
  disconnectNativeSession,
  submitNativeAuthorization,
  cancelNativeAuthorization,
  applyOAuthReturn,
} = useAccountCredentials(accountAttachProjectId)
const activeSection = ref<ConnectionSection>('services')
const {
  profiles: communicationProfiles,
  targets: communicationTargets,
  surfaces: communicationSurfaces,
  routes: communicationRoutes,
  loading: communicationTopologyLoading,
  states: topologyReads,
  load: loadCommunicationTopology,
} = useCommunicationTopology(projectId)
const {
  status: ingressStatus,
  loading: ingressLoading,
  panelOpen: ingressSetupOpen,
  message: ingressMessage,
  form: ingressForm,
  load: loadIngressStatus,
  openPanel: openIngressSetup,
  save: saveIngressSetup,
  sync: syncIngress,
} = useIngressEndpointEditor({
  projectId,
  busyAction,
  onTopologyChanged: loadCommunicationTopology,
})
const communicationSetupLoading = computed(
  () => communicationTopologyLoading.value || ingressLoading.value,
)
const {
  panelOpen: slackProfilePanelOpen,
  message: slackProfileMessage,
  isNew: isNewSlackProfile,
  form: slackProfileForm,
  connections: slackConnections,
  connectionOptions: slackConnectionOptions,
  teamLabel: slackProfileTeamLabel,
  openAdd: openAddSlackProfile,
  edit: editSlackProfile,
  save: saveSlackProfile,
} = useSlackProfileEditor({
  projectId,
  profiles: communicationProfiles,
  connectedConnections,
  busyAction,
  reload: loadCommunicationSetup,
})

const subNavGroups = computed(() => {
  if (isServerMode.value) {
    return [
      {
        label: 'Connections',
        items: [
          { key: 'services', label: 'Services', icon: 'plug', count: authStatus.value ? activeConnections.value.length : undefined },
          {
            key: 'computers',
            label: 'Computers',
            icon: 'chip',
            count: computersState.loaded.value ? authorizedComputerCount.value : undefined,
          },
        ],
      },
    ]
  }
  return [
    {
      label: 'Service setup',
      items: [
        { key: 'services', label: 'Services', icon: 'plug', count: authStatus.value ? activeConnections.value.length : undefined },
      ],
    },
    {
      label: 'Messaging setup',
      items: [
        { key: 'bots', label: 'Bots', icon: 'chat', count: topologyReads.value.profiles.loaded ? communicationProfiles.value.length : undefined },
        {
          key: 'channels',
          label: 'Channels',
          icon: 'megaphone',
          count: topologyReads.value.surfaces.loaded ? communicationSurfaces.value.length : undefined,
        },
        {
          key: 'destinations',
          label: 'Destinations',
          icon: 'arrow-right',
          count: topologyReads.value.targets.loaded ? communicationTargets.value.length : undefined,
        },
        {
          key: 'handoff-rules',
          label: 'Handoff rules',
          icon: 'git-branch',
          count: topologyReads.value.routes.loaded ? communicationRoutes.value.length : undefined,
        },
      ],
    },
    {
      label: 'Inbound',
      items: [
        {
          key: 'connectivity',
          label: 'Connectivity',
          icon: 'globe',
          count: ingressStatus.value?.routes?.length,
        },
      ],
    },
    {
      label: 'Advanced',
      items: [{ key: 'diagnostics', label: 'Technical diagnostics', icon: 'lifebuoy' }],
    },
  ]
})

function isConnectionSection(value: unknown): value is ConnectionSection {
  if (typeof value !== 'string') return false
  const allowed = isServerMode.value ? SERVER_SECTION_KEYS : SECTION_KEYS.filter((key) => key !== 'computers')
  return allowed.includes(value as ConnectionSection)
}

function setActiveSection(value: string): void {
  if (!isConnectionSection(value) || value === activeSection.value) return
  activeSection.value = value
  void router.replace({ query: { ...route.query, section: value } })
}

function applySectionFromQuery(value: unknown): void {
  if (isConnectionSection(value)) activeSection.value = value
  else if (!isConnectionSection(activeSection.value)) activeSection.value = 'services'
}

let retired = false
onBeforeUnmount(() => { retired = true })
async function load(): Promise<void> {
  if (retired || !projectId.value || Number.isNaN(projectId.value)) return
  const requestedProjectId = projectId.value
  try {
    applySectionFromQuery(route.query.section)
    await Promise.all([
      loadCredentials(),
      isServerMode.value ? computersState.refresh() : loadCommunicationSetup(),
    ])
    if (retired || requestedProjectId !== projectId.value) return
    if (!handleOAuthReturnQuery(route.query.oauth_status, route.query.provider_key)) {
      const providerKey =
        typeof route.query.provider_key === 'string' ? route.query.provider_key : undefined
      if (providerKey) openAddConnection(providerKey)
    }
  } finally {
    initialLoadComplete.value = true
  }
}

async function loadCommunicationSetup(): Promise<void> {
  if (isServerMode.value) return
  await Promise.all([loadCommunicationTopology(), loadIngressStatus()])
}

/** Slack is the remaining profile-managed HTTP ingress editor. */
function editBot(profile: CommunicationProfile): void {
  if (profile.provider_facets?.['slack-bot']) {
    editSlackProfile(profile)
  }
}

function openAddBot(provider: string): void {
  if (provider === 'slack-bot') openAddSlackProfile()
}

function clearProviderQuery(): void {
  if (!route.query.provider_key) return
  const nextQuery = { ...route.query }
  delete nextQuery.provider_key
  void router.replace({ query: nextQuery })
}

function oauthReturnStatus(value: unknown): OAuthReturnStatus | null {
  if (value === 'stale-attempt') return 'expired'
  return typeof value === 'string' && OAUTH_RETURN_STATUSES.has(value as OAuthReturnStatus)
    ? (value as OAuthReturnStatus)
    : null
}

function handleOAuthReturnQuery(statusValue: unknown, providerValue: unknown): boolean {
  const status = oauthReturnStatus(statusValue)
  if (!status) return false
  applyOAuthReturn(status, typeof providerValue === 'string' ? providerValue : null)
  clearOAuthReturnQuery()
  return true
}

function clearOAuthReturnQuery(): void {
  const nextQuery = { ...router.currentRoute.value.query }
  delete nextQuery.oauth_status
  delete nextQuery.provider_key
  void router.replace({ query: nextQuery })
}

function setAccountPanelOpen(open: boolean): void {
  accountPanelOpen.value = open
  if (!open) {
    resetNativeAccountDraft()
    clearProviderQuery()
  }
}

function openCreateAccount(): void {
  openAddAccount(providerFilter.value || undefined)
}

async function saveProjectAccount(...args: Parameters<typeof saveAccountAction>): Promise<void> {
  const credentialRef = await saveAccountAction(...args)
  if (credentialRef) await refreshSavedProjectAccount(credentialRef)
  if (!accountPanelOpen.value) clearProviderQuery()
}

async function saveProjectAccountAndContinue(
  ...args: Parameters<typeof saveAndContinueNativeAuthorizationAction>
): Promise<void> {
  const credentialRef = await saveAndContinueNativeAuthorizationAction(...args)
  if (credentialRef) await refreshSavedProjectAccount(credentialRef)
  if (!accountPanelOpen.value) clearProviderQuery()
}

async function refreshSavedProjectAccount(credentialRef: string): Promise<void> {
  const accountMessage = accountMessages.value[credentialRef]
  if (accountMessage) {
    connectionMessages.value = {
      ...connectionMessages.value,
      [credentialRef]: accountMessage,
    }
  }
  closeAttachPanel()
  await loadCredentials()
}

async function startProvider(...args: Parameters<typeof startProviderAction>): Promise<void> {
  const authorizationUrl = await startProviderAction(...args)
  if (authorizationUrl) {
    window.open(authorizationUrl, '_self', 'noopener,noreferrer')
  }
}

async function refreshOAuthReturn(statusValue: unknown, providerValue: unknown): Promise<void> {
  await loadCredentials()
  handleOAuthReturnQuery(statusValue, providerValue)
}

useProjectScopedLoader({
  projectId,
  load,
})
onBeforeRouteUpdate((to) => {
  if (changesProjectScope(to)) return
  applySectionFromQuery(to.query.section)
  if (oauthReturnStatus(to.query.oauth_status)) {
    void refreshOAuthReturn(to.query.oauth_status, to.query.provider_key)
    return
  }
  if (typeof to.query.provider_key === 'string') openAddConnection(to.query.provider_key)
})
</script>

<template>
  <UiPageShell>
    <ProjectPageHeader
      :project-id="projectId"
      title="Connections"
      :description="
        isServerMode
          ? 'Choose which reusable Accounts and connected computers this project can use. Credentials stay stored on the StackOS server.'
          : 'Choose which reusable Accounts this project can use. Messaging profiles reference explicit Account bindings, while Telegram bot and user sessions run through TDLib.'
      "
      :breadcrumbs="[{ label: 'Connections' }]"
    >
      <template #actions>
        <UiButton
          variant="secondary"
          size="sm"
          icon-left="refresh"
          :loading="loading || (isServerMode ? computersState.loading.value : communicationSetupLoading)"
          @click="load"
        >
          Refresh
        </UiButton>
        <UiButton variant="primary" size="sm" icon-left="plus" @click="openAddConnection()">
          Add connection
        </UiButton>
      </template>
    </ProjectPageHeader>

    <UiCallout v-if="error" tone="danger">
      {{ error }}
    </UiCallout>

    <UiCallout v-if="oauthReturnMessage" :tone="oauthReturnMessage.tone">
      {{ oauthReturnMessage.text }}
    </UiCallout>

    <section
      v-if="initialLoadComplete && authStatus"
      class="overflow-hidden rounded-lg border border-strong bg-bg-surface"
      aria-labelledby="connection-state-title"
    >
      <div class="grid gap-4 p-5 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center">
        <div>
          <p class="t-overline text-fg-subtle">Connection state</p>
          <h2
            id="connection-state-title"
            class="mt-1 text-xl font-semibold tracking-tight text-fg-strong"
          >
            {{
              attentionConnections.length > 0
                ? `${attentionConnections.length} ${attentionConnections.length === 1 ? 'connection needs' : 'connections need'} attention`
                : `${connectedServiceCount} ${connectedServiceCount === 1 ? 'service connected' : 'services connected'}`
            }}
          </h2>
          <p class="mt-2 max-w-3xl text-sm leading-6 text-fg-muted">
            <template v-if="attentionConnections.length > 0">
              Review these Accounts and their verification guidance before an agent depends on them.
              Other connected services remain available.
            </template>
            <template v-else-if="isServerMode">
              Secrets remain stored on the StackOS server. Connected agents and runtimes receive
              only safe credential references.
            </template>
            <template v-else>
              Secrets remain in the local daemon. Connected agents receive only safe credential
              references.
            </template>
          </p>
        </div>
        <div v-if="attentionConnections.length > 0" class="flex flex-wrap gap-2 lg:justify-end">
          <UiButton @click="setActiveSection('services')"> Review services </UiButton>
        </div>
      </div>
      <div
        v-if="isServerMode"
        class="grid border-t border-border-subtle bg-bg-surface-alt sm:grid-cols-2"
      >
        <button
          type="button"
          class="focus-ring-inset border-b border-border-subtle px-4 py-3 text-left transition hover:bg-bg-surface sm:border-b-0 sm:border-r"
          @click="setActiveSection('services')"
        >
          <span class="block text-2xs font-medium uppercase tracking-wide text-fg-subtle"
            >Services</span
          >
          <span class="mt-1 block text-sm font-semibold text-fg-strong"
            >{{ connectedServiceCount }} connected</span
          >
        </button>
        <button
          type="button"
          class="focus-ring-inset px-4 py-3 text-left transition hover:bg-bg-surface"
          @click="setActiveSection('computers')"
        >
          <span class="block text-2xs font-medium uppercase tracking-wide text-fg-subtle"
            >Computers</span
          >
          <span class="mt-1 block text-sm font-semibold text-fg-strong">
            {{
              computersState.loaded.value
                ? `${authorizedComputerCount} authorized`
                : computersState.error.value
                  ? 'Unavailable'
                  : 'Checking…'
            }}
          </span>
        </button>
      </div>
      <div
        v-else
        class="grid border-t border-border-subtle bg-bg-surface-alt sm:grid-cols-4"
      >
        <button
          type="button"
          class="focus-ring-inset border-b border-border-subtle px-4 py-3 text-left transition hover:bg-bg-surface sm:border-b-0 sm:border-r"
          @click="setActiveSection('services')"
        >
          <span class="block text-2xs font-medium uppercase tracking-wide text-fg-subtle"
            >Services</span
          >
          <span class="mt-1 block text-sm font-semibold text-fg-strong"
            >{{ connectedServiceCount }} connected</span
          >
        </button>
        <button
          type="button"
          class="focus-ring-inset border-b border-border-subtle px-4 py-3 text-left transition hover:bg-bg-surface sm:border-b-0 sm:border-r"
          @click="setActiveSection('bots')"
        >
          <span class="block text-2xs font-medium uppercase tracking-wide text-fg-subtle"
            >Messaging identities</span
          >
          <span class="mt-1 block text-sm font-semibold text-fg-strong"
            >{{ topologyReads.profiles.loaded ? `${communicationProfiles.length} configured` : 'Unavailable' }}</span
          >
        </button>
        <button
          type="button"
          class="focus-ring-inset border-b border-border-subtle px-4 py-3 text-left transition hover:bg-bg-surface sm:border-b-0 sm:border-r"
          @click="setActiveSection('channels')"
        >
          <span class="block text-2xs font-medium uppercase tracking-wide text-fg-subtle"
            >Places</span
          >
          <span class="mt-1 block text-sm font-semibold text-fg-strong"
            >{{ topologyReads.surfaces.loaded ? `${communicationSurfaces.length} visible` : 'Unavailable' }}</span
          >
        </button>
        <button
          type="button"
          class="focus-ring-inset px-4 py-3 text-left transition hover:bg-bg-surface"
          @click="setActiveSection('connectivity')"
        >
          <span class="block text-2xs font-medium uppercase tracking-wide text-fg-subtle"
            >Inbound messaging</span
          >
          <span
            class="mt-1 block text-sm font-semibold"
            :class="!ingressStatus ? 'text-fg-muted' : ingressStatus.ready ? 'text-success-fg' : 'text-warning-fg'"
          >
            {{ !ingressStatus ? 'Unavailable' : ingressStatus.ready ? 'Reachable' : 'Needs setup' }}
          </span>
        </button>
      </div>
    </section>

    <section
      v-else-if="!initialLoadComplete"
      class="grid gap-3 rounded-lg border border-strong bg-bg-surface p-5"
      aria-label="Loading connection state"
    >
      <UiSkeleton class="h-3 w-32" />
      <UiSkeleton class="h-7 w-72 max-w-full" />
      <UiSkeleton class="h-4 w-full max-w-2xl" />
    </section>

    <div class="flex flex-col gap-5 lg:flex-row lg:items-start">
      <SubNav
        class="lg:sticky lg:top-4 lg:w-52 lg:shrink-0"
        :groups="subNavGroups"
        :active-key="activeSection"
        aria-label="Connection sections"
        @change="setActiveSection"
      />

      <div class="min-w-0 flex-1">
        <div
          role="tabpanel"
          aria-labelledby="cs-subnav-services"
          :hidden="activeSection !== 'services'"
        >
          <ConnectedServicesPanel
            :loading="loading"
            :loaded="authStatus !== null"
            :error="error"
            :service-groups="serviceGroups"
            :connections-count="activeConnections.length"
            :connection-messages="connectionMessages"
            :busy-action="busyAction"
            @add-connection="openAddConnection"
            @manage-account="openEditAccount"
            @detach-connection="requestDetach"
            @refresh="loadCredentials"
          />
        </div>

        <div
          v-if="isServerMode"
          role="tabpanel"
          aria-labelledby="cs-subnav-computers"
          :hidden="activeSection !== 'computers'"
        >
          <ComputerConnection
            :project-id="projectId"
            :state="computersState"
          />
        </div>

        <template v-if="!isServerMode">
          <div role="tabpanel" aria-labelledby="cs-subnav-bots" :hidden="activeSection !== 'bots'">
            <BotsPanel
              :bots="communicationProfiles"
              :slack-connections="slackConnections"
              :loading="topologyReads.profiles.loading"
              :loaded="topologyReads.profiles.loaded"
              :credentials-loaded="authStatus !== null"
              :message="slackProfileMessage ?? topologyReads.profiles.message"
              @add-connection="openAddConnection"
              @add-bot="openAddBot"
              @edit-bot="editBot"
            />
          </div>

          <div
            role="tabpanel"
            aria-labelledby="cs-subnav-channels"
            :hidden="activeSection !== 'channels'"
          >
            <ChannelsPanel
              :channels="communicationSurfaces"
              :loading="topologyReads.surfaces.loading"
              :loaded="topologyReads.surfaces.loaded"
              :message="topologyReads.surfaces.message"
              @refresh="loadCommunicationTopology('surfaces')"
            />
          </div>

          <div
            role="tabpanel"
            aria-labelledby="cs-subnav-destinations"
            :hidden="activeSection !== 'destinations'"
          >
            <DestinationsPanel
              :destinations="communicationTargets"
              :loading="topologyReads.targets.loading"
              :loaded="topologyReads.targets.loaded"
              :message="topologyReads.targets.message"
              @refresh="loadCommunicationTopology('targets')"
            />
          </div>

          <div
            role="tabpanel"
            aria-labelledby="cs-subnav-handoff-rules"
            :hidden="activeSection !== 'handoff-rules'"
          >
            <HandoffRulesPanel
              :routes="communicationRoutes"
              :loading="topologyReads.routes.loading"
              :loaded="topologyReads.routes.loaded"
              :message="topologyReads.routes.message"
              @refresh="loadCommunicationTopology('routes')"
            />
          </div>

          <div
            role="tabpanel"
            aria-labelledby="cs-subnav-connectivity"
            :hidden="activeSection !== 'connectivity'"
          >
            <ConnectivityPanel
              :ingress-status="ingressStatus ?? null"
              :loading="ingressLoading"
              :syncing="busyAction === 'ingress:sync'"
              :message="ingressMessage"
              @refresh="loadIngressStatus"
              @configure="openIngressSetup"
              @sync="syncIngress"
              @confirm-manual="syncIngress"
            />
          </div>

          <div
            role="tabpanel"
            aria-labelledby="cs-subnav-diagnostics"
            :hidden="activeSection !== 'diagnostics'"
          >
            <ConnectionDiagnosticsPanel :auth-status="authStatus" />
          </div>
        </template>
      </div>
    </div>

    <AttachAccountPanel
      :model-value="attachPanelOpen"
      :selected-account-ref="selectedAccountRef"
      :account-options="accountOptions"
      :message="selectedAccountRef ? (connectionMessages[selectedAccountRef] ?? null) : null"
      :busy="Boolean(selectedAccountRef && busyAction === `${selectedAccountRef}:attach`)"
      @update:model-value="(open) => (open ? (attachPanelOpen = true) : closeAttachPanel())"
      @update:selected-account-ref="selectAccount(String($event ?? ''))"
      @attach="attachSelectedAccount"
      @create-account="openCreateAccount"
    />

    <AddAccountPanel
      :model-value="accountPanelOpen"
      :selected-provider="selectedProvider"
      :visible-auth-providers="visibleAuthProviders"
      :provider-options="providerOptions"
      :provider-messages="providerMessages"
      :field-errors="fieldErrors"
      :busy-action="accountBusyAction"
      :editing="editing"
      :secret-present="editingSecretPresent"
      :native-authorization-active="nativeAuthorizationActive"
      :native-authorization-state="nativeAuthorization"
      :native-authorization-mode="nativeAuthorizationMode"
      :native-authorization-allows-qr="nativeAuthorizationAllowsQr"
      :native-authorization-busy="nativeAuthorizationBusy"
      :native-session-active="nativeSessionActive"
      :native-session-state="nativeSession"
      :native-session-busy="nativeSessionBusy"
      :native-account-draft-dirty="nativeAccountDraftDirty"
      :telegram-application-configured="telegramApplicationConfigured"
      :telegram-application-busy="telegramApplicationBusy"
      :telegram-application-error="telegramApplicationError"
      :auth-methods="authMethods"
      :selected-method-key="selectedMethodKey"
      :selected-method="selectedMethod"
      :supports-credential="supportsCredential"
      :input-type="inputType"
      :is-secret-field="isSecretField"
      :method-fields="methodFields"
      :has-field-options="hasFieldOptions"
      :field-options="fieldOptions"
      :display-name-value="displayNameValue"
      :set-display-name-value="setDisplayNameValue"
      :field-value="fieldValue"
      :set-field-value="setFieldValue"
      @update:model-value="setAccountPanelOpen"
      @select-provider="setSelectedProvider"
      @select-method="setSelectedMethod"
      @start-provider="startProvider"
      @save-account="saveProjectAccount"
      @save-and-continue="saveProjectAccountAndContinue"
      @update:native-authorization-mode="setNativeAuthorizationMode"
      @start-native-authorization="restartNativeAuthorization"
      @submit-native-authorization="submitNativeAuthorization"
      @cancel-native-authorization="cancelNativeAuthorization"
      @refresh-native-authorization="refreshNativeAuthorization"
      @connect-native-session="connectNativeSession"
      @disconnect-native-session="disconnectNativeSession"
      @refresh-native-session="refreshNativeSession"
      @refresh-telegram-application="refreshTelegramApplicationStatus"
      @go-plugins="router.push(`/projects/${projectId}/plugins`)"
    />

    <SlackBotSidePanel
      v-if="!isServerMode"
      v-model="slackProfilePanelOpen"
      v-model:form="slackProfileForm"
      :is-new="isNewSlackProfile"
      :slack-connection-options="slackConnectionOptions"
      :team-label="slackProfileTeamLabel"
      :message="slackProfileMessage"
      :busy-action="busyAction"
      @save="saveSlackProfile"
    />

    <ConnectivitySetupPanel
      v-if="!isServerMode"
      v-model="ingressSetupOpen"
      v-model:form="ingressForm"
      :busy-action="busyAction"
      :message="ingressMessage"
      @save="saveIngressSetup"
    />

    <UiConfirmDialog
      :model-value="Boolean(pendingDetach)"
      title="Detach this Account?"
      :description="
        pendingDetach
          ? `${pendingDetach.display_name} will stop being available to this project. The Account remains available elsewhere.`
          : undefined
      "
      confirm-label="Detach Account"
      cancel-label="Keep attached"
      tone="danger"
      :loading="Boolean(pendingDetach && busyAction === `${pendingDetach.credential_ref}:detach`)"
      @update:model-value="
        (open) => {
          if (!open) pendingDetach = null
        }
      "
      @confirm="confirmDetach"
      @cancel="pendingDetach = null"
    />
  </UiPageShell>
</template>
