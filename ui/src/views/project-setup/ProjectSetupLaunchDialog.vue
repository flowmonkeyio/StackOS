<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, useId } from 'vue'
import type { SchemaMainAgentPreferences, SchemaProjectSetupOut, SchemaSetupAttempt } from '@/api'
import { UiButton, UiCallout, UiDialog, UiFormField, UiInput, UiLoadingState, UiSelect } from '@/components/ui'
import { resolveAgentHostLogo } from '@/lib/stackos/agentIdentity'
import type { DesktopMcpHostStatus } from '@/lib/desktop'
import { isDesktopShell } from '@/lib/desktop'
import { useHomeAgentHostStatuses } from '@/views/home/useHomeAgentHostStatuses'
import { executionAvailable, executionStatus, reasoningChoices as capabilityReasoningChoices, reasoningOptions as capabilityReasoningOptions, reconcileReasoning } from '@/components/domain/agentSelection'
import { canStartSetup, readProjectSetup, setupErrorMessage } from './useProjectSetup'
import { matchesReview, reviewLaunch, type SetupReview } from './viewModel'
import SetupLaunchWorkflows from './SetupLaunchWorkflows.vue'

const props = defineProps<{
  state: SchemaProjectSetupOut
  pending: boolean
  error: string | null
  start: (preferences: SchemaMainAgentPreferences, review: SetupReview) => Promise<SchemaSetupAttempt | null>
  updateKey?: string
  updateAll?: boolean
  stale?: boolean
}>()
const emit = defineEmits<{ close: []; started: []; review: []; readFailure: [cause: unknown] }>()
const { hostStatuses, loadHostStatuses } = useHomeAgentHostStatuses(isDesktopShell())
const hosts = computed<DesktopMcpHostStatus[]>(() => hostStatuses.value.items)
const loading = ref(true)
const catalogError = ref<string | null>(null)
// Freeze the reviewed scope. Polling may invalidate it, never replace it.
const initial = props.state
const updating = !!props.updateKey || props.updateAll || initial.status === 'updates_available'
const preview = shallowRef(initial.summary_only ? null : initial)
const details = computed(() => preview.value?.project_id === props.state.project_id ? preview.value : null)
// Show fresh workflow facts for ordinary setup. Updated facts cannot replace
// the reviewed scope, or change the selected versions in an update dialog.
const workflows = computed(() => (!updating && props.state !== initial && !props.state.summary_only
  ? props.state : details.value)?.workflows ?? [])
const review = computed(() => details.value ? reviewLaunch(details.value, updating ? 'update' : 'setup', props.updateKey) : null)
const selection = computed(() => updating ? review.value : null)
const scopeError = computed(() => {
  if (props.stale) return 'Setup could not be refreshed. Close this window and check again.'
  if (!details.value || !review.value || loading.value || props.pending) return null
  if (!canStartSetup(props.state) || !canStartSetup(details.value)
    || initial.binding_id !== props.state.binding_id || initial.binding_id !== details.value.binding_id
    || (!updating && initial.status !== details.value.status)) return 'Project setup changed. Close this window and check the current results.'
  // A first full read can populate an empty Home summary. Subsequent summary
  // polls retain every receipt revision, even when source bodies are omitted.
  const emptySummary = props.state === initial && initial.summary_only && !initial.workflows?.length
  if (!review.value.valid || (!emptySummary && !matchesReview(props.state, review.value))) {
    return updating ? 'Available updates changed. Close this window and review the current results.'
      : 'Project setup changed. Close this window and review the current results.'
  }
  return null
})
const saved = props.state.launch_preferences ?? {}
const hostKey = ref(typeof saved.host_key === 'string' ? saved.host_key : '')
const model = ref(typeof saved.model === 'string' ? saved.model : '')
const reasoning = ref(typeof saved.model_reasoning_effort === 'string' ? saved.model_reasoning_effort : '')
const provider = ref(typeof saved.provider === 'string' ? saved.provider : '')
const profile = ref(typeof saved.profile === 'string' ? saved.profile : '')
const changing = ref(!hostKey.value)
const customModel = ref(false)
const advanced = ref(false)
const CUSTOM_MODEL = '__custom_model__'
const customModelId = `setup-custom-model-${useId()}`
let disposed = false
onBeforeUnmount(() => { disposed = true })
const supported = computed(() => hosts.value.filter(host => host.agent_execution?.sandboxes.includes('workspace-write')))
const host = computed(() => supported.value.find(item => item.host_key === hostKey.value))
const logo = computed(() => resolveAgentHostLogo(hostKey.value))
const catalog = computed(() => host.value?.agent_execution)
const usesCustomModel = computed(() => !!catalog.value?.custom_models && (
  customModel.value || !catalog.value.models.length
  || (!!model.value && !catalog.value.models.includes(model.value))
))
const selectedModel = computed(() => usesCustomModel.value ? CUSTOM_MODEL : model.value)
const reasoningChoices = computed(() => capabilityReasoningChoices(catalog.value, model.value))
const reasoningOptions = computed(() => capabilityReasoningOptions(catalog.value, model.value, reasoning.value, 'Agent default'))
const selectionError = computed(() => reasoning.value && !reasoningChoices.value.includes(reasoning.value)
  ? `Reasoning ${reasoning.value} is unavailable for this model. Choose a supported level or Agent default.` : null)
const ready = computed(() => props.state.folder_status === 'available' && details.value?.folder_status === 'available'
  && !scopeError.value && !props.stale && !catalogError.value && executionAvailable(host.value) && !selectionError.value
  && (!usesCustomModel.value || !!model.value.trim())
  && (!catalog.value?.requires_provider_model || (provider.value.trim() && model.value.trim())))
const hostOptions = computed(() => supported.value.map(item => ({ value: item.host_key, label: item.display_name || item.host_key, disabled: !executionAvailable(item) })))
const modelOptions = computed(() => {
  const options = (catalog.value?.models ?? []).map(value => ({ value, label: value === catalog.value?.recommended_model ? `${value} (Recommended)` : value }))
  if (!catalog.value?.custom_models && model.value && !options.some(option => option.value === model.value)) options.push({ value: model.value, label: model.value })
  if (!catalog.value?.requires_provider_model) options.unshift({ value: '', label: 'Agent default' })
  if (catalog.value?.custom_models) options.push({ value: CUSTOM_MODEL, label: 'Enter custom model' })
  return options
})
function changeModel(value: string | number | null): void {
  if (String(value ?? '') === selectedModel.value) return
  customModel.value = value === CUSTOM_MODEL
  if (!customModel.value) model.value = String(value ?? '')
  else model.value = ''
  reasoning.value = reconcileReasoning(catalog.value, model.value, reasoning.value) ?? ''
}
function changeCustomModel(value: string | number | null): void {
  if (String(value ?? '') === model.value) return
  model.value = String(value ?? '')
  reasoning.value = reconcileReasoning(catalog.value, model.value, reasoning.value) ?? ''
}
function changeHost(value: string | number | null): void {
  const next = String(value ?? '')
  if (next === hostKey.value) return
  hostKey.value = next
  model.value = host.value?.agent_execution?.recommended_model ?? ''
  customModel.value = !!host.value?.agent_execution?.custom_models && !!model.value
    && !host.value.agent_execution.models.includes(model.value)
  provider.value = ''
  profile.value = ''
  // A deliberate harness change retains a compatible explicit effort.
  // Hosts with no reasoning capability cannot accept an old host's override.
  reasoning.value = capabilityReasoningChoices(catalog.value, model.value).includes(reasoning.value) ? reasoning.value : ''
  advanced.value = false
}
async function loadHosts(): Promise<void> {
  loading.value = true
  catalogError.value = null
  const projectId = props.state.project_id
  try {
    const [, fresh] = await Promise.all([
      loadHostStatuses(),
      props.state.summary_only || !hostKey.value ? readProjectSetup(projectId, !hostKey.value) : null,
    ])
    if (disposed || props.state.project_id !== projectId) return
    if (hostStatuses.value.kind === 'error') throw new Error(hostStatuses.value.message)
    if (fresh) {
      if (fresh.project_id !== projectId || fresh.summary_only) throw new Error('Project setup details could not be loaded.')
      preview.value = fresh
    }
    // Initial host inheritance belongs to the launch resolver, not the user
    // change handler (which intentionally clears incompatible selections).
    if (!hostKey.value && fresh) {
      const effective = fresh.launch_preferences ?? {}
      const effectiveHost = typeof effective.host_key === 'string' ? effective.host_key : ''
      if (Object.keys(saved).length) {
        hostKey.value = effectiveHost
        model.value = typeof effective.model === 'string' ? effective.model : ''
        reasoning.value = typeof effective.model_reasoning_effort === 'string' ? effective.model_reasoning_effort : ''
        provider.value = typeof effective.provider === 'string' ? effective.provider : ''
        profile.value = typeof effective.profile === 'string' ? effective.profile : ''
      } else changeHost(effectiveHost)
    }
    // Keep explicit custom entry active when its value is cleared or happens
    // to equal a fixed choice; only selecting a listed option leaves this mode.
    if (catalog.value?.custom_models && model.value && !catalog.value.models.includes(model.value)) customModel.value = true
  } catch (cause) {
    if (!disposed && projectId === props.state.project_id) {
      emit('readFailure', cause)
      catalogError.value = setupErrorMessage(cause, 'Agent apps could not be checked.')
    }
  } finally { if (!disposed) loading.value = false }
}
onMounted(() => { void loadHosts() })
async function submit(): Promise<void> {
  if (props.pending || !ready.value || !review.value || loading.value) return
  const choices = { host_key: hostKey.value, model: model.value.trim() || null,
    model_reasoning_effort: reasoning.value || null, provider: provider.value.trim() || null, profile: profile.value.trim() || null }
  const result = await props.start(choices, review.value)
  if (!disposed && result) emit('started')
}
</script>

<template>
  <UiDialog
    :model-value="true"
    :title="updating ? updateKey ? 'Update workflow' : 'Update all workflows' : 'Set up this project'"
    size="lg"
    layout="detail"
    detail-height="720px"
    :static-backdrop="pending"
    :no-escape="pending"
    :hide-close="pending"
    @update:model-value="!pending && emit('close')"
  >
    <div class="space-y-4 [overflow-wrap:anywhere]">
      <UiCallout
        v-if="state.folder_status !== 'available'"
        tone="warning"
      >
        The project folder is unavailable. Restore access, then return to Home and check again. Your setup history is retained.
      </UiCallout>
      <p class="text-fg-muted">
        {{ updating ? 'Compare guidance and verify changes.' : 'Your agent will prepare your workflows and verify they are ready to use.' }}
      </p>
      <SetupLaunchWorkflows
        v-if="details"
        :workflows="workflows"
        :update="selection"
      />
      <UiLoadingState
        v-if="loading"
        label="Checking agent apps…"
        shape="detail"
      />
      <UiCallout
        v-else-if="catalogError"
        tone="danger"
      >
        {{ catalogError }}
        <UiButton
          size="sm"
          class="mt-2"
          @click="loadHosts"
        >
          Check again
        </UiButton>
      </UiCallout>
      <template v-else>
        <div class="flex flex-wrap items-center gap-3 border-t border-subtle pt-4">
          <img
            v-if="logo"
            :src="logo"
            alt=""
            width="34"
            height="34"
          >
          <p class="min-w-0 flex-[1_1_150px] text-fg-muted">
            <strong class="text-fg-default">{{ host?.display_name || hostKey || 'No supported agent app detected' }}</strong> · Model: {{ model || 'Agent default' }} · Reasoning: {{ reasoning || 'Agent default' }}
            <span v-if="provider"> · {{ provider }}</span>
            <span v-if="profile"> · {{ profile }}</span>
          </p>
          <UiButton
            v-if="saved.host_key && supported.length"
            :aria-expanded="changing"
            :disabled="pending"
            size="sm"
            @click="changing = !changing"
          >
            {{ changing ? 'Done' : 'Change' }}
          </UiButton>
        </div>
        <p
          v-if="host && executionStatus(host)"
          class="text-xs text-fg-muted"
        >
          {{ executionStatus(host) }}
        </p>
        <UiCallout
          v-if="selectionError"
          tone="warning"
        >
          {{ selectionError }}
        </UiCallout>
        <div
          v-if="changing && supported.length"
          class="space-y-3"
        >
          <UiFormField label="Agent app">
            <UiSelect
              :model-value="hostKey"
              :options="hostOptions"
              :disabled="pending"
              @update:model-value="changeHost"
            />
          </UiFormField>
          <UiFormField label="Model">
            <UiSelect
              v-if="!catalog?.custom_models || catalog.models.length"
              :model-value="selectedModel"
              :options="modelOptions"
              :disabled="pending"
              @update:model-value="changeModel"
            />
            <UiInput
              v-if="usesCustomModel"
              :id="catalog?.models.length ? customModelId : undefined"
              :model-value="model"
              :class="catalog?.models.length ? 'mt-2' : ''"
              :disabled="pending"
              placeholder="Enter model name or alias"
              aria-label="Custom model"
              required
              @update:model-value="changeCustomModel"
            />
          </UiFormField>
          <UiFormField
            label="Reasoning"
            :help="reasoningChoices.length ? 'Applies to this launch and its continuations.' : model ? 'This model uses native reasoning; no verified override is available.' : 'Choose a model to see supported reasoning levels.'"
          >
            <UiSelect
              v-model="reasoning"
              :options="reasoningOptions"
              :disabled="pending"
            />
          </UiFormField>
          <UiFormField
            v-if="catalog?.requires_provider_model"
            label="Provider"
            help="Use the provider configured in your agent app. This is a native configuration name, not a credential."
          >
            <UiInput
              v-model="provider"
              :disabled="pending"
            />
          </UiFormField>
          <div
            v-if="(catalog?.provider_selection && !catalog.requires_provider_model) || catalog?.profile_selection"
            class="space-y-3"
          >
            <UiButton
              variant="ghost"
              size="sm"
              :aria-expanded="advanced"
              :disabled="pending"
              @click="advanced = !advanced"
            >
              Advanced options
            </UiButton>
            <template v-if="advanced">
              <UiFormField
                v-if="catalog?.provider_selection && !catalog.requires_provider_model"
                label="Provider"
                help="Optional native provider configuration name; empty uses the agent app default. No credentials."
              >
                <UiInput
                  v-model="provider"
                  :disabled="pending"
                />
              </UiFormField>
              <UiFormField
                v-if="catalog?.profile_selection"
                label="Agent profile"
                help="Optional native agent configuration profile; empty uses the agent app default. No credentials."
              >
                <UiInput
                  v-model="profile"
                  :disabled="pending"
                />
              </UiFormField>
            </template>
          </div>
          <p class="text-xs text-fg-muted">
            Choices apply to this setup only. Saved project defaults are managed separately.
          </p>
        </div>
        <UiCallout
          v-if="!executionAvailable(host)"
          tone="warning"
        >
          {{ hostKey ? 'Your selected agent app is unavailable. Check its setup or choose another detected app.' : 'Install a supported agent app before starting setup.' }}
          <RouterLink
            :to="`/projects/${state.project_id}/agents`"
            class="focus-ring mt-2 block text-fg-link"
          >
            Open agent setup
          </RouterLink>
        </UiCallout>
      </template>
      <p class="text-xs text-fg-muted">
        {{ updating ? 'The agent preserves compatible project customizations and asks about conflicts.' : 'The agent asks for missing project goals or preferences.' }} Project work starts separately.
      </p>
    </div>
    <template #footer>
      <p
        v-if="error || scopeError"
        role="alert"
        class="max-h-[15dvh] w-full overflow-auto text-sm text-danger-fg [overflow-wrap:anywhere]"
      >
        {{ scopeError || error }}
      </p>
      <UiButton
        variant="ghost"
        :disabled="pending"
        @click="scopeError || (updating && error) ? emit('review') : emit('close')"
      >
        {{ scopeError || (updating && error) ? 'Review results' : 'Cancel' }}
      </UiButton>
      <UiButton
        variant="primary"
        :disabled="!ready || loading || !!catalogError"
        :loading="pending"
        @click="submit"
      >
        {{ updating ? updateKey ? 'Update workflow' : selection ? `Update all (${selection.keys.length})` : 'Update all' : 'Start setup' }}
      </UiButton>
    </template>
  </UiDialog>
</template>
