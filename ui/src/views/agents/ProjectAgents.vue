<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, ref, toRef } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, routerKey } from 'vue-router'
import ProjectPageHeader from '@/components/domain/ProjectPageHeader.vue'
import { reasoningOptions, reconcileReasoning } from '@/components/domain/agentSelection'
import AgentDirectory from './AgentDirectory.vue'
import { isDesktopShell } from '@/lib/desktop'
import { UiButton, UiCallout, UiConfirmDialog, UiFormField, UiIcon, UiIconButton, UiInput, UiLoadingState, UiSelect, UiSidePanel, UiTextarea } from '@/components/ui'
import { useProjectFolder } from '@/composables/useProjectFolder'
import { useHomeAgentHostStatuses } from '@/views/home/useHomeAgentHostStatuses'
import { agentError, agentIdentity, agentTitle as title, useProjectAgents, type AgentSummary, type AgentFields } from './useProjectAgents'
import ProjectRoleSettings from './ProjectRoleSettings.vue'

const props = defineProps<{ projectId: number; standalone?: boolean }>()
const page = ref<HTMLElement | null>(null)
const roleSettings = ref<InstanceType<typeof ProjectRoleSettings> | null>(null)
let reloadAgents = () => {}
const { projectDir, folderIssue, folderReady, folderStatus, folderTitle, folderLoading, refreshFolder } = useProjectFolder(toRef(props, 'projectId'), () => reloadAgents())
const features = ref('null')
const skills = ref('null')
const customModel = ref(false)
const { hostStatuses, loadHostStatuses } = useHomeAgentHostStatuses(isDesktopShell())
let catalogRequested = false
function resetEditorOptions(fields: AgentFields | null) {
  optionsError.value = ''
  if (!fields && editor.value) {
    // The shared overlay returns focus to its opener. A denied or removed
    // source no longer has one, so restore a stable control on the same page.
    const closing = editor.value.closest('[role="dialog"]')
    void nextTick(() => {
      if (!page.value || draft.value || requestedSource.value) return
      // During a leave transition Chromium may still report the inert panel
      // (or its disabled trigger) as active until the next layout.
      const active = document.activeElement
      if (active && active !== document.body && !closing?.contains(active) &&
          !active.closest('[inert],[aria-hidden="true"],:disabled')) return
      const search = page.value.querySelector<HTMLElement>('input[aria-label="Find an agent"]')
      const retry = page.value.querySelector<HTMLElement>('[data-agent-retry]:not(:disabled)')
      const fallback = search ?? retry ?? page.value
      fallback.focus({ preventScroll: true })
    })
  }
  features.value = JSON.stringify(fields?.features ?? null, null, 2)
  skills.value = JSON.stringify(fields?.skills ?? null, null, 2)
  customModel.value = false
  if (fields && !catalogRequested) {
    catalogRequested = true
    void loadHostStatuses()
  }
}
const { items, diagnostics, nativeReasoningEfforts, loading, loaded, ready, reading, saving, error, errorContext, message, selected, requestedSource, readOnly, draft, dirty, refresh, edit, add, close, save } = useProjectAgents(toRef(props, 'projectId'), projectDir, resetEditorOptions, folderReady)
reloadAgents = () => { void refresh(); void nextTick(() => roleSettings.value?.refresh()) }
type PendingAction = { action: () => void; kind: 'refresh' | 'discard' }
const pending = ref<PendingAction | null>(null)
const refreshingDraft = computed(() => pending.value?.kind === 'refresh')
let cancelNavigation: (() => void) | null = null
function cancelDiscard() { pending.value = null; cancelNavigation?.(); cancelNavigation = null }
function protect(action: () => void, kind: PendingAction['kind']) { if (saving.value) return; if (dirty.value) pending.value = { action, kind }; else action() }
function discard() { const action = pending.value?.action; pending.value = null; action?.() }
const editor = ref<HTMLElement | null>(null)
const optionsError = ref('')
const modelCatalog = computed(() => hostStatuses.value.items.find(host => host.host_key === (selected.value?.source_ref.host_key ?? 'codex'))?.agent_execution)
const modelOptions = computed(() => {
  const models = [...new Set(modelCatalog.value?.models ?? [])]
  const retained = [...new Set([selected.value?.fields?.model, draft.value?.model])]
    .filter((model): model is string => typeof model === 'string' && model.length > 0 && !models.includes(model))
  return [
    { value: '', label: 'Default (inherited)' },
    ...models.map(model => ({ value: model, label: model })),
    ...retained.map(model => ({ value: model, label: modelCatalog.value ? `${model} (not in catalog)` : model })),
    { value: '__custom__', label: 'Custom model…' },
  ]
})
const catalogIssue = computed(() => hostStatuses.value.kind === 'error'
  ? hostStatuses.value.message
  : hostStatuses.value.kind === 'loaded' && !modelCatalog.value?.models.length
    ? 'This app version did not return a Codex model catalog.' : '')
function selectModel(value: string | number | null) {
  customModel.value = value === '__custom__'
  if (!customModel.value) changeModel(value)
}
function changeModel(value: string | number | null) {
  const model = String(value ?? '') || null
  if (!draft.value || model === draft.value.model) return
  draft.value.model = model
  draft.value.model_reasoning_effort = reconcileReasoning(modelCatalog.value, model, draft.value.model_reasoning_effort, true, nativeEfforts.value)
}
const nativeEfforts = computed(() => selected.value?.native_reasoning_efforts ?? nativeReasoningEfforts.value)
const effortOptions = computed(() => reasoningOptions(modelCatalog.value, draft.value?.model ?? null, draft.value?.model_reasoning_effort ?? null, 'Default (inherited)', nativeEfforts.value))
const effortHelp = computed(() => modelCatalog.value?.reasoning_efforts?.[draft.value?.model ?? '']
  ? "Choices come from this model's capabilities. An unverified retained value is preserved until you change it."
  : 'Native syntax choices do not verify the inherited or custom model. An unverified retained value is preserved until you change it.')
async function submit() {
  if (!draft.value || !ready.value || reading.value || saving.value || readOnly.value) return
  optionsError.value = ''
  try {
    for (const key of ['features', 'skills'] as const) {
      const value: unknown = JSON.parse(key === 'features' ? features.value : skills.value)
      if (value !== null && (typeof value !== 'object' || Array.isArray(value))) throw new Error(`${key} must be a JSON object or null.`)
      draft.value[key] = value as AgentFields[typeof key]
    }
    await save()
  } catch (cause) { optionsError.value = agentError(cause) }
}
const optionsDirty = computed(() => draft.value !== null && (features.value !== JSON.stringify(draft.value.features ?? null, null, 2) || skills.value !== JSON.stringify(draft.value.skills ?? null, null, 2)))
const hasChanges = computed(() => dirty.value || optionsDirty.value)
if (inject(routerKey, null)) {
  const protectNavigation = () => {
    if (saving.value) return false
    if (!hasChanges.value) return true
    cancelNavigation?.()
    return new Promise<boolean>(resolve => { pending.value = { kind: 'discard', action: () => { cancelNavigation = null; resolve(true) } }; cancelNavigation = () => resolve(false) })
  }
  onBeforeRouteLeave(protectNavigation)
  onBeforeRouteUpdate(protectNavigation)
}
function guarded(action: () => void, kind: PendingAction['kind'] = 'discard') { if (saving.value) return; if (optionsDirty.value && !dirty.value) pending.value = { action, kind }; else protect(action, kind) }
function refreshFolderSafely() { if (!roleSettings.value?.saving) void refreshFolder() }
function guardedRefresh() { guarded(refreshFolderSafely, 'refresh') }
const settings: { key: 'model_reasoning_summary' | 'model_verbosity'; label: string; values: string[] }[] = [
  { key: 'model_reasoning_summary', label: 'Reasoning summary', values: ['auto', 'concise', 'detailed', 'none'] },
  { key: 'model_verbosity', label: 'Verbosity', values: ['low', 'medium', 'high'] },
]
function beforeUnload(event: BeforeUnloadEvent) { if (hasChanges.value) { event.preventDefault(); event.returnValue = '' } }
window.addEventListener('beforeunload', beforeUnload)
onBeforeUnmount(() => { cancelNavigation?.(); window.removeEventListener('beforeunload', beforeUnload) })
const agentName = computed(() => selected.value ? title(selected.value.source_ref.native_name) : requestedSource.value ? title(requestedSource.value.native_name) : 'Add agent')
function select(row: Pick<AgentSummary, 'source_ref'>) { guarded(() => { void edit(row).then(async accepted => {
  if (accepted) await nextTick()
  if (accepted && selected.value && agentIdentity(selected.value.source_ref) === agentIdentity(row.source_ref)) editor.value?.querySelector<HTMLInputElement>('input')?.focus({ preventScroll: true })
}) }) }
</script>

<template>
  <section
    ref="page"
    tabindex="-1"
    class="project-agents"
    :class="{ 'space-y-[var(--space)]': standalone }"
    aria-label="Project agents"
  >
    <ProjectPageHeader
      v-if="standalone"
      :project-id="projectId"
      title="Agents"
      description="Project agent files and defaults for new work."
    >
      <template #actions>
        <UiIconButton
          icon-left="refresh"
          aria-label="Refresh agents"
          title="Refresh agents"
          :disabled="loading || folderLoading || reading || saving || roleSettings?.saving || !projectDir"
          @click="guardedRefresh"
        >
          <span class="sr-only">Refresh</span>
        </UiIconButton>
        <UiButton
          icon-left="plus"
          variant="primary"
          :disabled="saving || !ready"
          @click="guarded(add)"
        >
          Add agent
        </UiButton>
      </template>
    </ProjectPageHeader>
    <div
      v-if="!standalone"
      class="mb-3 flex gap-2 justify-end"
    >
      <UiButton
        icon-left="refresh"
        :disabled="loading || folderLoading || reading || saving || roleSettings?.saving || !projectDir"
        @click="guardedRefresh"
      >
        Refresh
      </UiButton>
      <UiButton
        variant="primary"
        icon-left="plus"
        :disabled="saving || !ready"
        @click="guarded(add)"
      >
        Add agent
      </UiButton>
    </div>
    <UiLoadingState
      v-if="folderLoading && !projectDir"
      label="Loading project folder…"
    />
    <UiCallout
      v-if="!folderLoading && folderIssue && !projectDir"
      :tone="folderStatus === 'directoryless' ? 'info' : 'warning'"
      :title="folderTitle"
    >
      {{ folderIssue }}
      <UiButton
        @click="guarded(refreshFolderSafely)"
      >
        Retry project folder
      </UiButton>
    </UiCallout>
    <UiCallout
      v-if="error && !loaded"
      tone="danger"
      title="Agent source requires attention"
    >
      {{ error }}
      <UiButton
        data-agent-retry
        :disabled="loading || folderLoading"
        @click="guardedRefresh"
      >
        Retry
      </UiButton>
    </UiCallout>
    <UiCallout
      v-for="(diagnostic, index) in diagnostics"
      :key="index"
      tone="warning"
      title="Project source unavailable"
    >
      {{ diagnostic.code }} {{ diagnostic.repair }}
    </UiCallout>
    <div
      class="agents-layout"
      :class="{ 'agents-layout--editing': draft || requestedSource }"
    >
      <ProjectRoleSettings
        :key="projectId"
        ref="roleSettings"
        :project-id="projectId"
        :project-dir="projectDir"
        :sources="items"
        :folder-ready="folderReady"
        @retry-folder="guardedRefresh"
      />
      <AgentDirectory
        v-if="projectDir && (loaded || loading || !error)"
        :key="projectId"
        :items="items"
        :selected="selected"
        :loaded="loaded"
        :ready="ready"
        :loading="loading || folderLoading"
        :busy="saving"
        :error="error"
        :folder-issue="folderIssue"
        @retry="guardedRefresh"
        @select="select"
      />
    </div>
    <UiSidePanel
      :model-value="!!(draft || requestedSource)"
      :title="agentName"
      hide-close
      size="wide"
      @close="guarded(close)"
    >
      <template #header="{ titleId }">
        <div class="flex items-start gap-3">
          <div class="min-w-0 flex-1">
            <h2
              :id="titleId"
              class="ui-sidepanel__title"
            >
              {{ agentName }}
            </h2>
            <p class="mt-1 text-sm text-fg-muted">
              Codex project file
            </p>
          </div>
          <UiIconButton
            aria-label="Close agent editor"
            :disabled="saving"
            @click="guarded(close)"
          >
            <UiIcon name="close" />
          </UiIconButton>
        </div>
      </template>
      <div
        ref="editor"
        class="agent-editor"
        role="region"
        aria-label="Agent editor"
        :aria-busy="reading"
      >
        <div class="flex flex-wrap items-center gap-3">
          <div class="min-w-0 flex-[1_1_17.5rem]">
            <p class="mt-1 break-all font-mono text-xs text-fg-muted">
              {{ selected?.source_ref.source_path ?? requestedSource?.source_path ?? (draft?.name ? `.codex/agents/${draft.name}.toml` : '.codex/agents/') }}
            </p>
          </div>
          <UiButton
            icon-left="refresh"
            size="sm"
            :disabled="reading || saving || !projectDir"
            :loading="loading || folderLoading"
            @click="guardedRefresh"
          >
            Refresh
          </UiButton>
        </div>
        <p
          v-if="reading && requestedSource"
          class="mb-2 text-xs text-fg-muted"
          role="status"
        >
          Opening {{ title(requestedSource.native_name) }}. {{ selected ? `Last loaded agent: ${title(selected.source_ref.native_name)}.` : '' }}
        </p>
        <UiLoadingState
          v-if="reading && !draft"
          label="Reading full project instructions…"
        />
        <UiCallout
          v-if="error && ready && errorContext?.operation === 'read' && errorContext.source"
          tone="danger"
          title="Agent could not be opened"
          role="alert"
        >
          {{ title(errorContext.source.native_name) }}: {{ error }} {{ selected ? `Last loaded agent: ${title(selected.source_ref.native_name)}.` : '' }}
          <UiButton
            size="sm"
            @click="select({ source_ref: errorContext.source })"
          >
            Retry
          </UiButton>
        </UiCallout>
        <UiCallout
          v-if="!ready && !loading && !folderLoading"
          tone="warning"
          title="Refresh required"
        >
          {{ error || folderIssue || 'Recheck the folder before making changes.' }}
        </UiCallout>
        <UiCallout
          v-else-if="readOnly"
          title="Read only"
        >
          This project file cannot be edited.
        </UiCallout>
        <form
          v-if="draft"
          id="agent-definition"
          @submit.prevent="submit"
        >
          <fieldset
            class="min-w-0 space-y-4"
            :disabled="reading || saving || !ready"
          >
            <UiFormField
              label="Name"
              required
              :help="selected && draft.name !== selected.fields?.name ? 'Changing the native name keeps this file in place. Reassign saved assignments and automations before renaming a referenced agent.' : undefined"
            >
              <UiInput
                v-model="draft.name"
                :disabled="saving || readOnly"
                required
                pattern="[a-zA-Z0-9_][a-zA-Z0-9_\-]*"
              />
            </UiFormField>
            <UiFormField
              label="Description"
              required
            >
              <UiTextarea
                v-model="draft.description"
                :rows="2"
                required
                :disabled="saving || readOnly"
              />
            </UiFormField>
            <UiFormField label="Model">
              <UiSelect
                :model-value="customModel ? '__custom__' : draft.model ?? ''"
                :options="modelOptions"
                :disabled="saving || readOnly"
                @update:model-value="selectModel"
              />
              <p
                v-if="hostStatuses.kind === 'loading'"
                class="mt-1 text-xs text-fg-muted"
                role="status"
              >
                Loading model catalog… You can keep editing.
              </p>
              <div
                v-else-if="catalogIssue"
                class="mt-2 space-y-2"
                role="status"
              >
                <p class="text-xs text-warning-fg">
                  Model catalog unavailable. {{ catalogIssue }} Inherited, saved and custom values remain available.
                </p>
                <UiButton
                  size="sm"
                  @click="loadHostStatuses"
                >
                  Retry models
                </UiButton>
              </div>
            </UiFormField>
            <UiFormField
              v-if="customModel"
              label="Custom model"
              help="Exact native model name. Blank inherits execution settings."
            >
              <UiInput
                :model-value="draft.model ?? ''"
                :disabled="saving || readOnly"
                @update:model-value="changeModel"
              />
            </UiFormField>
            <UiFormField
              label="Instructions"
              required
              help="Full instructions from the project file."
            >
              <UiTextarea
                v-model="draft.developer_instructions"
                :rows="9"
                required
                :disabled="saving || readOnly"
              />
            </UiFormField>
            <details class="border-y border-subtle py-3">
              <summary class="focus-ring cursor-pointer rounded-sm text-sm font-semibold text-fg-default">
                More options
              </summary>
              <div class="mt-4 space-y-4">
                <UiFormField
                  label="Reasoning effort"
                  :help="effortHelp"
                >
                  <UiSelect
                    :model-value="draft.model_reasoning_effort ?? ''"
                    :options="effortOptions"
                    :disabled="saving || readOnly"
                    @update:model-value="draft.model_reasoning_effort = String($event ?? '') || null"
                  />
                </UiFormField>
                <UiFormField
                  v-for="setting in settings"
                  :key="setting.key"
                  :label="setting.label"
                >
                  <UiSelect
                    :model-value="draft[setting.key] ?? ''"
                    :options="[{ value: '', label: 'Default (inherited)' }, ...setting.values.map(value => ({ value, label: value }))]"
                    :disabled="saving || readOnly"
                    @update:model-value="draft[setting.key] = String($event ?? '') || null"
                  />
                </UiFormField>
                <UiFormField
                  label="Feature restrictions"
                  help="Native JSON object or null to inherit. Only supported restrictions can be saved."
                >
                  <UiTextarea
                    v-model="features"
                    :rows="3"
                    :disabled="saving || readOnly"
                  />
                </UiFormField>
                <UiFormField
                  label="Skill restrictions"
                  help="Native JSON object or null to inherit. File settings cannot grant permissions or credentials."
                >
                  <UiTextarea
                    v-model="skills"
                    :rows="3"
                    :disabled="saving || readOnly"
                  />
                </UiFormField>
                <p
                  v-if="selected?.unsupported_fields?.length"
                  class="break-words text-xs text-warning-fg"
                >
                  Preserved native fields with unsupported execution settings: {{ selected.unsupported_fields.join(', ') }}. Their execution support is not implied.
                </p>
                <p class="text-xs text-fg-muted">
                  Blank model and Default options inherit task, project, then agent app settings. Untouched native options and comments are preserved. Permissions, providers and MCP configuration remain execution context.
                </p>
              </div>
            </details>
            <UiCallout
              v-if="optionsError"
              tone="danger"
              title="Check native options"
            >
              {{ optionsError }}
            </UiCallout>
            <UiCallout
              v-if="error && ready && errorContext?.operation !== 'read'"
              tone="danger"
              :title="errorContext?.operation === 'save' ? 'Agent could not be saved' : 'Agent source requires attention'"
              role="alert"
            >
              <template v-if="errorContext?.source">
                {{ title(errorContext.source.native_name) }}:
              </template>{{ error }}
            </UiCallout>
          </fieldset>
        </form>
      </div>
      <template #footer>
        <p
          v-if="draft"
          class="mr-auto text-xs text-fg-muted"
          role="status"
        >
          {{ hasChanges ? 'Unsaved changes' : 'No changes' }} · {{ message || 'Saving starts nothing. Changes apply to future runs.' }}
        </p>
        <UiButton
          variant="ghost"
          :disabled="saving"
          @click="guarded(close)"
        >
          Close
        </UiButton>
        <UiButton
          v-if="draft"
          type="submit"
          form="agent-definition"
          variant="primary"
          :loading="saving"
          :disabled="!ready || !hasChanges || reading || readOnly"
        >
          {{ selected ? 'Save changes' : 'Add agent' }}
        </UiButton>
      </template>
    </UiSidePanel>
    <UiConfirmDialog
      :model-value="Boolean(pending)"
      :title="refreshingDraft ? 'Refresh project sources?' : 'Discard unsaved changes?'"
      :description="refreshingDraft ? 'Your draft will be retained for the same project folder. A changed folder or denied access clears incompatible content.' : 'Your draft has not been saved to the project file.'"
      :confirm-label="refreshingDraft ? 'Refresh sources' : 'Discard changes'"
      @update:model-value="!$event && cancelDiscard()"
      @confirm="discard"
      @cancel="cancelDiscard"
    />
  </section>
</template>

<style scoped>
.project-agents { container-type: inline-size; }
.agents-layout { display: grid; grid-template-columns: minmax(275px, .76fr) minmax(0, 2.12fr); gap: var(--space); align-items: start; min-width: 0; }
.agent-editor { display: grid; gap: 20px; min-width: 0; overflow-wrap: anywhere; }
@container (max-width: 820px) {
  .agents-layout { grid-template-columns: minmax(0, 1fr); }
}
</style>
