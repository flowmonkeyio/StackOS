<script setup lang="ts">
import { computed, inject, onBeforeUnmount, ref, toRef } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, routerKey } from 'vue-router'
import type { SchemaWorkflowTemplateListOut } from '@/api'
import { UiButton, UiCallout, UiCheckbox, UiConfirmDialog, UiDialog, UiFormField, UiInput, UiLoadingState, UiRadioGroup, UiSelect, UiTextarea } from '@/components/ui'
import { useProjectFolder } from '@/composables/useProjectFolder'
import { formatApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import { useAuthStore } from '@/stores/auth'
import { useSchedulesStore, type ScheduledJob, type ScheduleConfiguration } from '@/stores/schedules'

const props = defineProps<{ projectId: number; job: ScheduledJob | null }>()
const emit = defineEmits<{ close: []; saved: [] }>()
const store = useSchedulesStore()
const catalogue = useAuthStore().clientMode === 'desktop-catalogue'
const current = store.capture(props.projectId)
const editorProjectId = props.projectId
const scopeChanged = computed(() => editorProjectId !== props.projectId || props.job !== job || !current())
const { projectDir: configuredDir, folderIssue, folderLoading, refreshFolder } = catalogue
  ? { projectDir: ref(''), folderIssue: ref(''), folderLoading: ref(false), refreshFolder: async () => {} }
  : useProjectFolder(toRef(props, 'projectId'), undefined, cause => { if (current()) store.retireAuthority(cause) })
const job = props.job
const kind = job?.kind ?? `automation-${crypto.randomUUID()}`
const name = ref(job?.name ?? '')
const templateKey = ref(job?.template_key ?? '')
const mode = ref(job?.template_key ? 'workflow' : 'prompt')
const goal = ref(job?.goal ?? '')
const cron = ref(job?.cron_expr ?? '0 9 * * *')
const timezone = ref(job?.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone)
const savedTarget = ref(job?.execution_json?.project_dir ?? null)
const connectionId = ref(job?.execution_json?.connection_id ?? '')
const projectDir = computed(() => scopeChanged.value ? '' : savedTarget.value ?? (connectionId.value ? '' : configuredDir.value))
const targetMismatch = computed(() => !!savedTarget.value && !!configuredDir.value && savedTarget.value !== configuredDir.value)
const confirmTargetChange = ref(false)
function reconcileTarget() {
  if (!scopeChanged.value && configuredDir.value) savedTarget.value = configuredDir.value
  confirmTargetChange.value = false
}
const enabled = ref(job?.enabled ?? false)
// Saved inputs are context for the main agent, independent of workflow schemas.
const inputs = job?.inputs_json ?? null
const submitted = ref(false)
function changeMode(value: string | number) {
  mode.value = String(value)
  if (mode.value === 'prompt') templateKey.value = ''
}
const executionOptions = { ...job?.execution_json }
delete executionOptions.project_dir
if (catalogue) { delete executionOptions.connection_id; delete executionOptions.mcp_config_ref }
type Computer = { connection_id: string; status: 'authorized' | 'revoked' | 'expired'; connection_state: string }
const computers = ref<Computer[]>([])
const computerError = ref<string | null>(null)
const computersLoading = ref(false)
let computerGeneration = 0
const computerOptions = computed(() => {
  const options = computers.value.map(item => ({ value: item.connection_id, label: `${item.connection_id} · ${item.status === 'authorized' ? item.connection_state === 'connected' ? 'Connected' : item.connection_state === 'needs_attention' ? 'Needs attention' : 'Offline' : item.status}`, disabled: item.status !== 'authorized' }))
  if (connectionId.value && !options.some(item => item.value === connectionId.value)) options.push({ value: connectionId.value, label: `${connectionId.value} · Unavailable`, disabled: true })
  return [{ value: '', label: 'Choose a computer', disabled: false }, ...options]
})
async function refreshComputers() {
  const request = ++computerGeneration
  computersLoading.value = true
  computerError.value = null
  try {
    const result = await callOperation<{ items: Computer[] }>('localRuntime.list', { project_id: editorProjectId })
    if (!disposed && request === computerGeneration && !scopeChanged.value && current()) computers.value = result.items
  } catch (cause) {
    if (!disposed && request === computerGeneration && !scopeChanged.value && current() && !store.retireAuthority(cause)) computerError.value = formatApiError(cause)
  } finally { if (!disposed && request === computerGeneration && !scopeChanged.value && current()) computersLoading.value = false }
}
const error = ref<string | null>(null)
const workflows = ref<SchemaWorkflowTemplateListOut['templates']>([])
const workflowError = ref<string | null>(null)
const workflowOptions = computed(() => {
  const options = workflows.value.map(item => ({ value: item.key, label: item.name }))
  if (templateKey.value && !options.some(item => item.value === templateKey.value)) options.push({ value: templateKey.value, label: templateKey.value })
  return options
})
const workflowsLoading = ref(false)
let disposed = false
let workflowGeneration = 0
onBeforeUnmount(() => { disposed = true })
async function refreshWorkflows() {
  const request = ++workflowGeneration
  workflowsLoading.value = true
  workflowError.value = null
  try {
    const result = await callOperation<SchemaWorkflowTemplateListOut>('workflowTemplate.list', { project_id: editorProjectId })
    if (!disposed && request === workflowGeneration && !scopeChanged.value && current()) workflows.value = result.templates ?? []
  } catch (cause) {
    if (!disposed && request === workflowGeneration && !scopeChanged.value && current() && !store.retireAuthority(cause)) workflowError.value = formatApiError(cause)
  } finally { if (!disposed && request === workflowGeneration && !scopeChanged.value && current()) workflowsLoading.value = false }
}
void refreshWorkflows()
if (catalogue) void refreshComputers()
const goalError = computed(() => submitted.value && enabled.value && !goal.value.trim() ? 'Enter a goal before enabling this automation.' : undefined)
const templateError = computed(() => submitted.value && mode.value === 'workflow' && !templateKey.value ? 'Choose a workflow or switch to Prompt.' : undefined)

const draftIdentity = () => JSON.stringify([name.value, mode.value, templateKey.value, goal.value, cron.value, timezone.value, enabled.value, savedTarget.value, connectionId.value])
const baseline = ref(draftIdentity())
const dirty = computed(() => draftIdentity() !== baseline.value)
const discardAction = ref<(() => void) | null>(null)
let cancelNavigation: (() => void) | null = null
function requestClose() {
  if (!current()) { emit('close'); return }
  if (store.saving) return
  if (dirty.value) discardAction.value = () => emit('close')
  else emit('close')
}
function discard() {
  const action = discardAction.value
  discardAction.value = null
  action?.()
}
function cancelDiscard() { cancelNavigation?.(); cancelNavigation = null; discardAction.value = null }
if (inject(routerKey, null)) {
  const protectNavigation = () => {
    if (!current()) return true
    if (store.saving) return false
    if (!dirty.value) return true
    cancelNavigation?.()
    return new Promise<boolean>(resolve => {
      cancelNavigation = () => resolve(false)
      discardAction.value = () => { cancelNavigation = null; resolve(true) }
    })
  }
  onBeforeRouteLeave(protectNavigation)
  onBeforeRouteUpdate(protectNavigation)
}
function beforeUnload(event: BeforeUnloadEvent) { if (current() && dirty.value) { event.preventDefault(); event.returnValue = '' } }
window.addEventListener('beforeunload', beforeUnload)
onBeforeUnmount(() => { cancelNavigation?.(); window.removeEventListener('beforeunload', beforeUnload) })

async function save(): Promise<void> {
  if (store.saving) return
  error.value = null
  submitted.value = true
  try {
    if (scopeChanged.value || disposed || !current()) throw new Error('Project changed. Reopen this automation from the current project.')
    if (catalogue && enabled.value && !computers.value.some(item => item.connection_id === connectionId.value && item.status === 'authorized')) throw new Error('Choose an authorized computer before enabling this automation.')
    if (!catalogue && enabled.value && !connectionId.value && folderLoading.value) throw new Error('Wait for the project folder to load.')
    if (!catalogue && enabled.value && !connectionId.value && folderIssue.value) throw new Error(folderIssue.value)
    if (!catalogue && enabled.value && !connectionId.value && !projectDir.value) throw new Error(folderIssue.value || 'Set the project folder once in project setup before enabling this automation.')
    if (goalError.value || templateError.value) return
    const configuration: ScheduleConfiguration = {
      kind,
      name: name.value.trim() || null,
      template_key: templateKey.value || null,
      goal: goal.value.trim() || null,
      cron_expr: cron.value.trim(), timezone: timezone.value.trim(), enabled: enabled.value,
      inputs_json: inputs,
      execution_json: catalogue ? { ...executionOptions, ...(connectionId.value ? { connection_id: connectionId.value } : {}) } : savedTarget.value || Object.keys(executionOptions).length ? {
        ...executionOptions, ...(savedTarget.value ? { project_dir: savedTarget.value } : {}),
      } : null,
    }
    await store.save(editorProjectId, configuration)
    if (!disposed && !scopeChanged.value && current()) { baseline.value = draftIdentity(); emit('saved') }
  } catch (cause) { if (!disposed && !scopeChanged.value && current()) error.value = formatApiError(cause) }
}
</script>

<template>
  <UiDialog
    :model-value="true"
    :title="job ? 'Edit automation' : 'New automation'"
    :description="catalogue ? 'Changes apply to future runs.' : 'Runs only while StackOS is open. Missed runs are skipped.'"
    size="lg"
    layout="detail"
    @update:model-value="!$event && requestClose()"
  >
    <UiCallout
      v-if="scopeChanged"
      tone="warning"
      :title="store.accessDenied ? 'Project access unavailable' : 'Project changed'"
    >
      {{ store.accessDenied ? 'Return to projects or refresh to check access.' : 'Reopen this automation from the current project.' }}
    </UiCallout>
    <form
      v-else
      id="schedule-editor"
      class="space-y-4"
      novalidate
      @submit.prevent="save"
    >
      <p
        v-if="catalogue"
        class="text-sm text-fg-muted"
      >
        The server manages this schedule. Runs start when the selected computer is connected and StackOS is open. Missed runs are skipped.
      </p>
      <UiCallout
        v-if="error"
        tone="danger"
        title="Could not save automation"
      >
        {{ error }}
      </UiCallout>
      <UiFormField label="Name">
        <UiInput
          v-model="name"
          required
          :disabled="store.saving"
        />
      </UiFormField>
      <UiRadioGroup
        :model-value="mode"
        name="automation-mode"
        aria-label="Automation type"
        orientation="horizontal"
        :options="[{ value: 'workflow', label: 'Workflow' }, { value: 'prompt', label: 'Prompt' }]"
        :disabled="store.saving"
        @update:model-value="changeMode"
      />
      <UiFormField
        v-if="mode === 'workflow'"
        label="Workflow"
        :error="templateError"
      >
        <UiSelect
          v-model="templateKey"
          :options="workflowOptions"
          placeholder="Choose a workflow"
          searchable
          :disabled="store.saving || workflowsLoading"
        />
        <UiLoadingState
          v-if="workflowsLoading"
          label="Loading workflows…"
        />
        <UiCallout
          v-else-if="workflowError"
          tone="warning"
          title="Workflows unavailable"
        >
          {{ workflowError }}
          <UiButton
            :disabled="store.saving"
            @click="refreshWorkflows"
          >
            Retry workflows
          </UiButton>
        </UiCallout>
      </UiFormField>
      <UiFormField
        label="Goal / instructions"
        :error="goalError"
        help="Describe what the project agent should accomplish."
      >
        <UiTextarea
          v-model="goal"
          :rows="5"
          :disabled="store.saving"
        />
      </UiFormField>
      <div class="grid grid-cols-2 gap-4">
        <UiFormField
          label="Schedule"
          help="Five-field cron: minute hour day month weekday. Monday = 0."
        >
          <UiInput
            v-model="cron"
            required
            :disabled="store.saving"
          />
        </UiFormField>
        <UiFormField
          label="Timezone"
          help="IANA name, for example America/Los_Angeles."
        >
          <UiInput
            v-model="timezone"
            required
            :disabled="store.saving"
          />
        </UiFormField>
      </div>
      <UiFormField
        v-if="catalogue"
        label="Computer"
        help="Changes apply to future runs. Existing runs keep their original computer."
      >
        <UiSelect
          v-model="connectionId"
          :options="computerOptions"
          placeholder="Choose a computer"
          :disabled="store.saving || computersLoading"
          searchable
        />
        <p
          v-if="!computersLoading && !computers.length && !computerError"
          class="text-fg-muted"
        >
          No computer is authorized for this project. Connect a computer using the existing setup instructions.
        </p>
        <UiCallout
          v-if="computerError"
          tone="warning"
          title="Computers unavailable"
        >
          {{ computerError }}
        </UiCallout>
        <UiButton
          :disabled="store.saving || computersLoading"
          @click="refreshComputers"
        >
          Refresh computers
        </UiButton>
      </UiFormField>
      <UiLoadingState
        v-else-if="!connectionId && folderLoading"
        label="Loading project folder…"
      />
      <UiCallout
        v-else-if="!connectionId && folderIssue"
        tone="warning"
        title="Project folder needs setup"
      >
        {{ folderIssue }}
        <UiButton @click="refreshFolder">
          Retry project folder
        </UiButton>
        <RouterLink
          to="/setup"
          class="focus-ring rounded-sm text-accent-fg"
        >
          Open setup
        </RouterLink>
        Ask your agent to select this project's existing workspace binding.
      </UiCallout>
      <UiCallout
        v-else-if="targetMismatch"
        tone="warning"
        title="Automation uses a different folder"
      >
        Confirm the selected project's folder before enabling this automation. Other edits keep its saved context.
        <UiButton
          :disabled="store.saving"
          @click="confirmTargetChange = true"
        >
          Use project folder
        </UiButton>
      </UiCallout>
      <UiCheckbox
        v-model="enabled"
        label="Enabled"
        :disabled="store.saving"
      />
      <p class="text-xs text-fg-muted">
        Uses the selected project's context. Disabled drafts stay saved. Existing approvals still apply.
      </p>
    </form>
    <template #footer>
      <UiButton
        variant="ghost"
        :disabled="store.saving"
        @click="requestClose"
      >
        Cancel
      </UiButton>
      <UiButton
        type="submit"
        form="schedule-editor"
        variant="primary"
        :loading="store.saving"
        :disabled="scopeChanged || store.uncertain"
      >
        Save automation
      </UiButton>
    </template>
  </UiDialog>
  <UiConfirmDialog
    :model-value="confirmTargetChange && !scopeChanged"
    title="Use the configured project folder?"
    description="Use the selected project's folder for future runs when you save. Existing runs keep their original context."
    confirm-label="Use project folder"
    @confirm="reconcileTarget"
    @update:model-value="confirmTargetChange = $event"
  />
  <UiConfirmDialog
    :model-value="!!discardAction && !scopeChanged"
    title="Discard automation edits?"
    description="Your unsaved automation changes will be lost."
    confirm-label="Discard edits"
    @confirm="discard"
    @update:model-value="!$event && cancelDiscard()"
  />
</template>
