<script setup lang="ts">
import { computed, inject, onBeforeUnmount, ref, toRef } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, routerKey } from 'vue-router'
import { UiButton, UiCallout, UiConfirmDialog, UiFormField, UiIcon, UiInput, UiLoadingState, UiSelect, UiSidePanel, UiSkeleton, UiTextarea } from '@/components/ui'
import { executionAvailable, executionStatus, reasoningOptions, reconcileReasoning } from '@/components/domain/agentSelection'
import { resolveAgentHostLogo } from '@/lib/stackos/agentIdentity'
import { knownAgentHosts } from '@/views/home/agentHostPresentation'
import { isDesktopShell } from '@/lib/desktop'
import { useHomeAgentHostStatuses } from '@/views/home/useHomeAgentHostStatuses'
import { agentTitle, agentIdentity, type AgentSummary } from './useProjectAgents'
import { useRoleSettings, type HarnessRole } from './useRoleSettings'

const props = withDefaults(defineProps<{ projectId: number; projectDir: string; sources: AgentSummary[]; folderReady?: boolean }>(), { folderReady: true })
defineEmits<{ retryFolder: [] }>()
const opened = ref(false)
const settings = useRoleSettings(toRef(props, 'projectId'), toRef(props, 'projectDir'), toRef(props, 'folderReady'))
const { role, defaults, draft, effective, effectiveError, dirty, roleDirty, ready, hostKey, inheritedHost, canSave, importing, scopeChanged, loading, saving, checking, error, message } = settings
const { hostStatuses, loadHostStatuses } = useHomeAgentHostStatuses(isDesktopShell())
const host = computed(() => hostStatuses.value.items.find(item => item.host_key === hostKey.value))
const retryApps = computed(() => hostStatuses.value.kind === 'error' || (hostStatuses.value.kind === 'loaded' &&
  hostStatuses.value.items.some(item => item.agent_execution?.managed_execution &&
    (item.agent_execution.runnable === 'unknown' || (item.available && item.agent_execution.runnable === 'unavailable')))))
const catalog = computed(() => host.value?.agent_execution)
const hostOptions = computed(() => [
  { value: '', label: `Project / native default (${inheritedHost.value})` },
  ...hostStatuses.value.items.map(item => ({
    value: item.host_key, label: `${item.display_name || item.host_key}${executionStatus(item) ? ` · ${executionStatus(item)}` : ''}`,
    disabled: !executionAvailable(item) || !item.agent_execution?.sandboxes.includes('workspace-write'),
  })),
  ...(draft.value.host_key && !hostStatuses.value.items.some(item => item.host_key === draft.value.host_key)
    ? [{ value: draft.value.host_key, label: `${draft.value.host_key} (status unavailable)` }] : []),
])
const customModel = ref(false)
const modelOptions = computed(() => [
  { value: '', label: 'Native default (inherited)' },
  ...[...new Set([...(catalog.value?.models ?? []), ...(draft.value.model ? [draft.value.model] : [])])].map(value => ({ value, label: value })),
  ...(catalog.value?.custom_models ? [{ value: '__custom__', label: 'Custom model…' }] : []),
])
const efforts = computed(() => reasoningOptions(catalog.value, draft.value.model ?? null, draft.value.model_reasoning_effort ?? null, 'Native default (inherited)'))
const sourceOptions = computed(() => [
  { value: '', label: 'Choose a Codex project source' },
  ...props.sources.filter(item => item.source_ref.host_key === 'codex').map(item => ({
    value: agentIdentity(item.source_ref), label: item.source_ref.native_name, disabled: item.capabilities?.read === false,
  })),
])
const linkedSource = computed(() => settings.originals.value[role.value]?.source_ref)
const selectedSource = computed(() => draft.value.source_ref ? agentIdentity(draft.value.source_ref) : '')
const current = computed(() => props.folderReady && !scopeChanged.value ? effective.value[role.value] : undefined)
const effectiveText = computed(() => {
  const value = current.value
  if (!value) return ''
  const effort = value.native_settings?.model_reasoning_effort ?? value.model_reasoning_effort
  const origin = (key: string) => value.setting_sources?.[key] === 'source' ? 'Codex source' : value.setting_sources?.[key] === 'host' || !(key === 'model' ? value.model : effort) ? 'native default' : 'project default'
  return `${value.host_key} · Model: ${value.model || 'native default'} (${origin('model')}) · Reasoning: ${effort || 'native default'} (${origin('model_reasoning_effort')})`
})
const roles = [
  { value: 'delivery_agent', label: 'Delivery' },
  { value: 'review_agent', label: 'Review' },
  { value: 'main_agent', label: 'Main' },
] as const
const cards = computed(() => roles.map(({ value, label }) => {
  const original = settings.originals.value[value]
  const app = original?.host_key || defaults.value.host_key
  const source = original?.source_ref
  return {
    value, label,
    saved: !!original && !scopeChanged.value && (ready.value || saving.value || loading.value),
    logo: app ? resolveAgentHostLogo(app) : null,
    app: app ? knownAgentHosts[app]?.name ?? app : 'Inherited app',
    model: [original?.model || 'Inherited model', original?.model_reasoning_effort].filter(Boolean).join(' · '),
    source: value === 'main_agent' ? 'Setup and automation'
      : source ? agentTitle(source.native_name)
        : original?.instructions ? 'Inline instructions' : 'No project source',
  }
}))
async function open(next: HarnessRole = 'delivery_agent') {
  if (opened.value || !props.folderReady || scopeChanged.value || loading.value || saving.value) return
  opened.value = true
  customModel.value = false
  settings.selectRole(next)
  if (!ready.value) void settings.load()
  await loadHostStatuses()
}
function refresh() { return opened.value ? settings.load() : settings.loadSummary() }
function close() {
  if (saving.value) return
  if (dirty.value) { confirmLeave.value = true; return }
  dismiss()
}
function dismiss() {
  opened.value = false
  settings.discard()
  if (scopeChanged.value) void settings.loadSummary()
}
defineExpose({ saving, refresh })
function selectRole(value: string | number | null) { customModel.value = false; settings.selectRole(value as HarnessRole) }
function changeHost(value: string | number | null) { customModel.value = false; void settings.changeHost(String(value ?? '')) }
function changeModel(value: string | number | null) {
  customModel.value = value === '__custom__'
  if (customModel.value) return
  const model = String(value ?? '') || null
  settings.set('model', model)
  settings.set('model_reasoning_effort', reconcileReasoning(catalog.value, model, draft.value.model_reasoning_effort ?? null))
}
function changeSource(value: string | number | null) {
  const source = props.sources.find(item => agentIdentity(item.source_ref) === value && item.capabilities?.read !== false)
  if (hostKey.value === 'codex') settings.set('source_ref', source?.source_ref ?? null)
  else if (source) void settings.importSource(source.source_ref)
}
const confirmLeave = ref(false)
let navigation: ((value: boolean) => void) | null = null
function finishNavigation(discard: boolean) {
  confirmLeave.value = false
  if (navigation) navigation(discard)
  else if (discard) dismiss()
  navigation = null
}
if (inject(routerKey, null)) {
  const protect = () => saving.value ? false : !dirty.value ? true : new Promise<boolean>(resolve => { navigation?.(false); navigation = resolve; confirmLeave.value = true })
  onBeforeRouteLeave(protect); onBeforeRouteUpdate(protect)
}
function beforeUnload(event: BeforeUnloadEvent) { if (dirty.value) { event.preventDefault(); event.returnValue = '' } }
window.addEventListener('beforeunload', beforeUnload)
onBeforeUnmount(() => { navigation?.(false); window.removeEventListener('beforeunload', beforeUnload) })
</script>

<template>
  <section
    v-show="folderReady || projectDir || opened"
    class="role-defaults"
    aria-label="Role defaults"
  >
    <div class="flex min-h-10 items-center justify-between gap-2">
      <h2 class="t-h2">
        Role defaults
      </h2>
      <span
        v-if="loading"
        role="status"
        class="text-xs text-fg-muted"
      >Loading…</span>
    </div>
    <div class="role-cards">
      <button
        v-for="card in cards"
        :key="card.value"
        class="role-card focus-ring"
        type="button"
        :disabled="!folderReady || scopeChanged || loading || saving"
        aria-haspopup="dialog"
        @click="open(card.value)"
      >
        <strong>{{ card.label }} agent <UiIcon name="arrow-up-right" /></strong>
        <template v-if="card.saved">
          <span class="flex items-center gap-2">
            <img
              v-if="card.logo"
              :src="card.logo"
              alt=""
              width="22"
              height="22"
            >
            {{ card.app }}
          </span>
          <span class="role-model">{{ card.model }}</span>
          <small>{{ card.source }}</small>
        </template>
        <template v-else-if="loading">
          <UiSkeleton
            :height="22"
            width="60%"
          />
          <UiSkeleton :height="18" />
          <UiSkeleton
            :height="18"
            width="70%"
          />
        </template>
        <small v-else>{{ error ? 'Defaults unavailable' : 'Open role settings' }}</small>
      </button>
    </div>
    <p
      v-if="error && !opened"
      role="status"
      class="mt-3 text-warning-fg"
    >
      {{ error }}
    </p>
    <UiButton
      class="configure"
      icon-left="settings"
      :disabled="!folderReady || scopeChanged || loading || saving"
      @click="open()"
    >
      Configure roles
    </UiButton>
    <p class="text-sm text-fg-muted">
      Active and resumed sessions keep their saved settings.
    </p>
    <UiSidePanel
      :model-value="opened"
      title="Role defaults"
      size="wide"
      description="Choose agent apps and settings for new work."
      @close="close"
    >
      <UiCallout
        v-if="opened && !folderReady"
        tone="warning"
        class="mt-3"
      >
        The project folder is being checked or is unavailable. Your role drafts are retained. Refresh the folder before saving.
        <UiButton
          size="sm"
          @click="$emit('retryFolder')"
        >
          Retry project folder
        </UiButton>
      </UiCallout>
      <UiCallout
        v-else-if="opened && scopeChanged"
        tone="warning"
        class="mt-3"
      >
        The project folder changed. Your role drafts are retained. Close this panel and reopen role defaults to use the selected folder.
      </UiCallout>
      <form
        v-if="opened"
        id="project-role-settings"
        class="space-y-4"
        aria-label="Role settings"
        @submit.prevent="settings.save"
      >
        <UiFormField label="Role">
          <UiSelect
            :model-value="role"
            :disabled="saving || loading || !folderReady || scopeChanged"
            :options="[...roles]"
            @update:model-value="selectRole"
          />
        </UiFormField>
        <UiLoadingState
          v-if="loading"
          :inline="!!settings.originals.value[role]"
          label="Loading saved settings…"
        />
        <template v-if="!loading || settings.originals.value[role]">
          <p
            v-if="checking"
            class="text-xs text-fg-muted"
          >
            Checking effective saved configuration…
          </p>
          <p
            v-else-if="current"
            aria-label="Effective saved configuration"
            class="break-words text-xs text-fg-muted"
          >
            Effective saved: {{ effectiveText }}
          </p>
          <p
            v-if="effectiveError && (!roleDirty || !ready)"
            role="alert"
            class="text-xs text-danger-fg"
          >
            {{ effectiveError }}
          </p>
          <p
            v-if="hostStatuses.kind === 'error'"
            role="alert"
            class="text-xs text-danger-fg"
          >
            {{ hostStatuses.message }}
          </p>
          <UiButton
            v-if="retryApps"
            size="sm"
            @click="loadHostStatuses"
          >
            Retry agent apps
          </UiButton>
          <div class="grid grid-cols-1 gap-3 md:grid-cols-2">
            <UiFormField
              label="Agent app"
              help="Changing the app clears incompatible launch choices. Returning restores this role's draft."
            >
              <UiSelect
                :model-value="draft.host_key || ''"
                :options="hostOptions"
                :disabled="!ready"
                @update:model-value="changeHost"
              />
            </UiFormField>
            <UiFormField
              label="Model fallback"
              help="An explicit Codex source model takes precedence over this fallback."
            >
              <UiSelect
                :model-value="customModel ? '__custom__' : draft.model || ''"
                :options="modelOptions"
                :disabled="!ready"
                @update:model-value="changeModel"
              />
              <UiInput
                v-if="customModel"
                :model-value="draft.model || ''"
                aria-label="Custom role model"
                :disabled="!ready"
                @update:model-value="settings.set('model', String($event) || null)"
              />
            </UiFormField>
            <UiFormField
              label="Reasoning fallback"
              help="An explicit Codex source effort takes precedence. Empty uses native inheritance."
            >
              <UiSelect
                :model-value="draft.model_reasoning_effort || ''"
                :options="efforts"
                :disabled="!ready"
                @update:model-value="settings.set('model_reasoning_effort', String($event) || null)"
              />
            </UiFormField>
            <UiFormField
              v-if="catalog?.provider_selection"
              label="Provider"
              help="Use the native configuration name. Omit credentials."
            >
              <UiInput
                :model-value="draft.provider || ''"
                :disabled="!ready"
                @update:model-value="settings.set('provider', String($event) || null)"
              />
            </UiFormField>
            <UiFormField
              v-if="catalog?.profile_selection"
              label="Agent profile"
              help="Leave blank to inherit the native profile."
            >
              <UiInput
                :model-value="draft.profile || ''"
                :disabled="!ready"
                @update:model-value="settings.set('profile', String($event) || null)"
              />
            </UiFormField>
          </div>
          <p
            v-if="role === 'main_agent'"
            class="text-xs text-fg-muted"
          >
            The setup or automation supplies the main agent contract. These defaults change its launch choices.
          </p>
          <template v-else>
            <UiFormField
              v-if="hostKey === 'codex' && !(!ready && draft.instructions)"
              label="Codex role source"
              required
              :help="sources.length ? 'Codex reads the selected file instead of inline instructions. Saving leaves the file unchanged.' : 'Add a Codex file in Project agents, then select it here.'"
            >
              <UiSelect
                :model-value="selectedSource"
                :options="sourceOptions"
                :disabled="!ready"
                @update:model-value="changeSource"
              />
            </UiFormField>
            <template v-else>
              <UiCallout
                v-if="linkedSource && ready"
                tone="warning"
              >
                Saving will unlink <code class="break-all">{{ linkedSource.source_path }}</code>.
                The file stays unchanged. Future edits to it won’t update this role.
              </UiCallout>
              <UiFormField
                v-if="sources.length && ready"
                label="Import from Codex"
                help="Choosing a file replaces the draft name and instructions with a one-time copy."
              >
                <UiSelect
                  model-value=""
                  :options="sourceOptions"
                  :disabled="importing"
                  @update:model-value="changeSource"
                />
              </UiFormField>
              <p
                v-if="importing"
                role="status"
                class="text-xs text-fg-muted"
              >
                Reading project file…
              </p>
              <UiFormField
                label="Agent name"
                required
              >
                <UiInput
                  :model-value="draft.name || ''"
                  :disabled="!ready || importing"
                  @update:model-value="settings.set('name', String($event))"
                />
              </UiFormField>
              <UiFormField
                label="Role instructions"
                required
                :help="!draft.name?.trim() || !draft.instructions?.trim()
                  ? 'Enter an agent name and instructions to save this role.'
                  : 'These instructions are saved with the project role.'"
              >
                <UiTextarea
                  :model-value="draft.instructions || ''"
                  :disabled="!ready || importing"
                  :rows="5"
                  @update:model-value="settings.set('instructions', String($event))"
                />
              </UiFormField>
            </template>
          </template>
          <UiCallout
            v-if="error"
            tone="danger"
          >
            {{ error }}
          </UiCallout>
          <p
            v-if="message && ready"
            role="status"
            class="text-xs text-success-fg"
          >
            {{ message }}
          </p>
          <p class="text-xs text-fg-muted">
            {{ dirty ? 'Unsaved changes' : 'No changes' }} · Saving never starts work.
          </p>
        </template>
      </form>
      <UiButton
        class="mt-3"
        size="sm"
        :disabled="loading || saving || !folderReady || scopeChanged"
        @click="settings.load()"
      >
        {{ dirty ? 'Reload and retain edits' : 'Reload saved settings' }}
      </UiButton>
      <template #footer>
        <UiButton
          variant="ghost"
          :disabled="saving"
          @click="close"
        >
          Close
        </UiButton>
        <UiButton
          form="project-role-settings"
          type="submit"
          variant="primary"
          :disabled="!canSave"
          :loading="saving"
        >
          Save role
        </UiButton>
      </template>
    </UiSidePanel>
    <UiConfirmDialog
      :model-value="confirmLeave"
      title="Discard role changes?"
      description="Your unsaved role settings will be discarded."
      confirm-label="Discard changes"
      @confirm="finishNavigation(true)"
      @cancel="finishNavigation(false)"
      @update:model-value="!$event && finishNavigation(false)"
    />
  </section>
</template>
<style scoped>
.role-defaults { min-width: 0; overflow-wrap: anywhere; padding: var(--inset); border-radius: var(--radius); background: var(--panel); }
.role-defaults h2 { font-size: 19px; font-weight: 550; }
.role-cards { margin-top: 22px; display: grid; gap: 11px; min-width: 0; }
.role-card { display: grid; gap: 7px; width: 100%; min-width: 0; padding: 15px 16px; background: var(--soft); border-radius: 15px; text-align: left; font-weight: 450; font-size: 14px; cursor: pointer; }
.role-card:disabled { cursor: default; }
.role-card:hover:not(:disabled) { background: var(--hover); }
.role-card strong { display: flex; align-items: center; justify-content: space-between; gap: 4px; font-size: 16px; font-weight: 560; margin-bottom: 6px; }
.role-card small { color: var(--muted); }
.role-card small, .role-model { font-size: 13px; }
.configure { margin: 16px 0 12px; width: 100%; }
@container (max-width: 820px) {
  .role-cards { grid-template-columns: repeat(3,minmax(0,1fr)); margin-top: 10px; }
  .configure { width: auto; }
}
@container (max-width: 555px) {
  .role-cards { grid-template-columns: minmax(0,1fr); }
  .role-card { grid-template-columns: minmax(0,1fr) auto; gap: 4px 12px; padding: 12px 14px; }
  .role-card strong { margin-bottom: 0; font-size: 15px; }
  .role-card strong svg { display: none; }
  .role-card small, .role-model { grid-column: 1 / -1; }
  .configure { width: 100%; }
}
</style>
