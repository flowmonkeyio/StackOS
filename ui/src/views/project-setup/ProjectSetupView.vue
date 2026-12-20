<script setup lang="ts">
import { computed, nextTick, provide, ref } from 'vue'
import type { SchemaSetupAttempt } from '@/api'
import StatusBadge from '@/components/StatusBadge.vue'
import { ProjectPageHeader } from '@/components/domain'
import RunAbortAction from '@/components/domain/RunAbortAction.vue'
import RunAbortDialog from '@/components/domain/RunAbortDialog.vue'
import { UiButton, UiCheckbox, UiDialog, UiIcon, UiLoadingState, UiPageShell, UiSkeleton } from '@/components/ui'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'
import { runAbortPageKey, useRunAbort } from '@/composables/useRunAbort'
import { useProjectSetup } from './useProjectSetup'
import { setupRows } from './viewModel'
import SetupProgress from './SetupProgress.vue'
import SetupAttemptSummary from './SetupAttemptSummary.vue'
import SetupWorkflowResults from './SetupWorkflowResults.vue'
import SetupQuestionForm from './SetupQuestionForm.vue'
import ProjectSetupLaunchDialog from './ProjectSetupLaunchDialog.vue'

const { projectId } = useProjectRouteScope()
const setup = useProjectSetup(projectId)
const { state, attempt, work, workLink, canStart, ready, preparationOnly, attemptStatus, error, readError, writing, running, refresh } = setup
const rows = computed(() => setupRows(state.value, attemptStatus.value))
const updates = computed(() => rows.value.filter(row => row.updatable).length)
const recoveryStates = ['partial', 'failed', 'interrupted', 'cancelled']
const heading = computed(() => {
  if (state.value?.folder_status === 'unavailable') return 'Project folder unavailable'
  if (state.value?.attempt_diagnostic) return 'Project setup needs attention'
  if (ready.value) return 'Your project is ready'
  if (updates.value && (!attempt.value || attempt.value.status === 'success') && canStart.value) {
    return updates.value === 1 ? '1 workflow update' : `${updates.value} workflow updates`
  }
  if (attemptStatus.value === 'prepared') return 'Project preparation is complete'
  if (attemptStatus.value === 'verifying') return 'Your agent is verifying workflow readiness'
  const headings: Record<string, string> = {
    pausing: 'Setup is pausing', paused: 'Setup is paused', manual: 'Setup is under manual control',
    queued: 'Setup is queued', running: 'Setup is running', preparing: 'Your agent is preparing the project', needs_input: 'Your agent needs your input',
    unfinished: 'Workflow readiness needs attention', partial: 'Setup is partly complete', failed: 'Setup could not finish',
    interrupted: 'Setup stopped', cancelled: 'Setup was cancelled', ready: 'Your project is ready',
  }
  return headings[attemptStatus.value] ?? (attempt.value ? 'Project setup' : 'Set up this project')
})
const pendingQuestion = computed(() => attempt.value?.question?.answer_state === 'pending'
  && !(attempt.value.entry_kind === 'existing_agent' && attempt.value.status !== 'needs_input')
  && ['needs_input', ...recoveryStates].includes(attempt.value.status) ? attempt.value.question : null)
const managed = computed(() => attempt.value?.entry_kind === 'managed_ui')
const available = computed(() => state.value?.folder_status === 'available' && !readError.value)
const retiring = computed(() => work.value ? work.value.busy : !!attempt.value?.managed?.slot_reserved)
const canContinue = computed(() => !!work.value?.can_continue && available.value && !writing.value)
const canAnswer = computed(() => !!work.value?.can_answer && available.value && !writing.value)
const recoveryLabel = computed(() => attemptStatus.value === 'cancelled' ? 'Resume setup' : 'Continue remaining')
const launchLabel = computed(() => (attempt.value && attempt.value.status !== 'success') || ready.value ? 'Set up again' : 'Set up project')
const recoveryMessage = computed(() => {
  if (work.value) return canStart.value
    ? 'Continue only remaining work, or set up again in a new attempt. The agent will recheck completed workflows if their guidance has changed.'
    : 'Continue only remaining work. The agent will recheck completed workflows if their guidance has changed.'
  return canStart.value
    ? 'Completed results are kept. Files may already have changed. Set up again when you are ready; the agent will check the current guidance.'
    : 'This earlier setup is retained as history. Review its recovery information before starting new setup.'
})
const stateHeading = ref<HTMLElement | null>(null)
const abortTarget = computed(() => {
  const run = work.value
  if (!state.value?.eligible || !run || attempt.value?.project_id !== projectId.value || writing.value || readError.value) return null
  // An aborted plan loses can_cancel before the managed stop is confirmed.
  // RunAbortAction keeps only a submitted result or retry and hides the trigger.
  if (!run.can_cancel && run.run_status !== 'aborted') return null
  return {
    projectId: projectId.value, runPlanId: run.run_plan_id, taskKey: run.task_key,
    title: attempt.value.mode === 'update' ? 'Project workflow update' : 'Project setup',
    status: run.run_status, automated: true,
  }
})
const { reconcile } = useRunAbort()
// After submission the page owns reconciliation and focus if the menu disappears.
const abortPage = {
  current: () => abortTarget.value,
  refresh: setup.refreshAfterAbort,
  restoreFocus: () => stateHeading.value?.focus({ preventScroll: true }),
}
provide(runAbortPageKey, abortPage)

const cancelTarget = ref<SchemaSetupAttempt | null>(null)
const externalWorkStopped = ref(false)
const launch = ref<{ key?: string; all?: boolean } | null>(null)
function openLaunch(all = false, key?: string) {
  if (writing.value || !canStart.value) return
  launch.value = { key, all }
}
function confirmCancellation(): void {
  if (!attempt.value) return
  cancelTarget.value = { ...attempt.value }
  externalWorkStopped.value = false
}
function closeLaunch(): void {
  launch.value = null
  setup.clearLaunchError()
}
async function startedAgain(): Promise<void> {
  closeLaunch()
  await nextTick()
  stateHeading.value?.focus({ preventScroll: true })
}
async function sendAnswer(snapshot: SchemaSetupAttempt, text: string): Promise<boolean> {
  const sent = await setup.answer(snapshot, text)
  await nextTick()
  if (sent && !pendingQuestion.value) stateHeading.value?.focus({ preventScroll: true })
  return sent
}
async function continueRemaining(): Promise<void> {
  if (attempt.value && await setup.continueSetup(attempt.value)) {
    await nextTick()
    stateHeading.value?.focus({ preventScroll: true })
  }
}
async function stop(): Promise<void> {
  if (!cancelTarget.value || (cancelTarget.value.entry_kind === 'existing_agent' && !externalWorkStopped.value)) return
  await setup.cancel(cancelTarget.value, externalWorkStopped.value)
  cancelTarget.value = null
  await nextTick()
  stateHeading.value?.focus({ preventScroll: true })
}

const questionKey = computed(() => `${attempt.value?.attempt_ref}:${attempt.value?.request_id}:${pendingQuestion.value?.question_id}:${pendingQuestion.value?.revision}`)
</script>

<template>
  <UiPageShell class="setup-page">
    <RouterLink
      v-slot="{ href, navigate }"
      :to="`/projects/${projectId}`"
      custom
    >
      <UiButton
        :href="href"
        variant="link"
        size="sm"
        icon-left="chevron-left"
        @click="navigate"
      >
        Back to Home
      </UiButton>
    </RouterLink>
    <ProjectPageHeader
      :project-id="projectId"
      title="Project setup"
      description="Workflow configuration and verification for this project."
    >
      <template #actions>
        <UiButton
          icon-left="refresh"
          :variant="readError ? 'secondary' : 'ghost'"
          :icon-only="!readError"
          :aria-label="readError ? undefined : 'Refresh project setup'"
          :title="readError ? undefined : 'Refresh project setup'"
          :loading="running"
          :disabled="writing"
          @click="refresh"
        >
          <span :class="{ 'sr-only': !readError }">{{ readError ? 'Check again' : 'Refresh' }}</span>
        </UiButton>
      </template>
    </ProjectPageHeader>
    <div
      v-if="readError"
      role="alert"
      class="setup-alert"
    >
      <strong>{{ state ? 'Showing the last setup results.' : 'Project setup unavailable.' }}</strong>
      {{ readError }}
    </div>
    <template v-if="state?.eligible">
      <div class="setup-upper">
        <section
          aria-labelledby="setup-state-heading"
          class="setup-status"
        >
          <div class="grid gap-2">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h2
                id="setup-state-heading"
                ref="stateHeading"
                aria-live="polite"
                tabindex="-1"
              >
                {{ heading }}
              </h2>
              <StatusBadge
                v-if="attempt"
                domain="projectSetup"
                :status="attemptStatus"
              />
            </div>
            <p v-if="state.folder_status === 'unavailable'">
              Restore access to the project's bound folder, then refresh. Your setup history and reminder choices are retained.
            </p>
            <p v-else-if="state.attempt_diagnostic">
              {{ state.attempt_diagnostic }}
            </p>
            <p v-else-if="ready">
              Your agent will use the project's configured workflows automatically.
            </p>
            <p v-else-if="attemptStatus === 'queued'">
              Waiting for available agent capacity. This attempt will start when a slot is free.
            </p>
            <p v-else-if="attemptStatus === 'pausing'">
              Open Work to check whether the automated agent has stopped before making changes.
            </p>
            <p v-else-if="attemptStatus === 'paused' || attemptStatus === 'manual'">
              Open Work to resume automated delivery when you’re ready.
            </p>
            <p v-else-if="attempt?.status === 'success' && preparationOnly">
              Preparation was requested. Workflow activation has not been verified. Set up the project to finish when needed.
            </p>
            <p v-else-if="updates && canStart">
              Review the new guidance before updating. Other workflow results are kept.
            </p>
            <p v-else-if="attempt?.status === 'success'">
              Completed results are retained. Review the remaining verification gaps below.
            </p>
            <p v-else-if="!attempt">
              No setup attempt is recorded. Set up this project to prepare its workflows and verify readiness.
            </p>
          </div>
          <SetupProgress
            v-if="rows.length"
            :rows="rows"
            :status="attemptStatus"
          />
          <div
            v-if="attempt?.progress?.message && attempt.status !== 'success'"
            role="status"
          >
            <strong>Agent report</strong>
            <p class="whitespace-pre-wrap">
              {{ attempt.progress.message }}
            </p>
          </div>
          <p v-if="attempt?.recovery_condition">
            {{ attempt.recovery_condition }}
          </p>
          <p v-if="attempt?.partial_changes_possible && attempt.status !== 'success'">
            Before continuing, the agent will check for partial file changes. This is a precaution, not confirmation that files changed. Completed workflow results are kept. No rollback is implied.
          </p>
          <p v-if="work?.reason || (!work && attempt?.managed?.diagnostic)">
            {{ work?.reason || attempt?.managed?.diagnostic }}
          </p>
          <p v-if="attempt && ['queued', 'running', 'preparing', 'verifying'].includes(attemptStatus)">
            You can leave this page. Closing it does not stop setup.
          </p>
          <p v-if="recoveryStates.includes(attemptStatus)">
            {{ recoveryMessage }}
          </p>
          <p
            v-if="error && !readError && !pendingQuestion && !launch"
            role="alert"
            class="text-danger-fg"
          >
            {{ error }}
          </p>
          <div class="setup-actions">
            <UiButton
              v-if="updates && canStart"
              :variant="canContinue ? 'secondary' : 'primary'"
              :disabled="writing"
              @click="openLaunch(true)"
            >
              Update all ({{ updates }})
            </UiButton>
            <UiButton
              v-if="canStart && (state.status !== 'updates_available' || recoveryStates.includes(attemptStatus))"
              :variant="canContinue || updates ? 'secondary' : 'primary'"
              :disabled="writing"
              @click="openLaunch()"
            >
              {{ launchLabel }}
            </UiButton>
            <UiButton
              v-if="work && recoveryStates.includes(attemptStatus) && !pendingQuestion"
              variant="primary"
              :disabled="!canContinue"
              :loading="writing && !launch"
              @click="continueRemaining"
            >
              {{ recoveryLabel }}
            </UiButton>
            <RouterLink
              v-if="workLink"
              v-slot="{ href, navigate }"
              :to="workLink"
              custom
            >
              <UiButton
                :href="href"
                icon-right="arrow-up-right"
                @click="navigate"
              >View work</UiButton>
            </RouterLink>
            <RunAbortAction
              :target="abortTarget"
              @vue:before-update="reconcile(abortPage.current)"
            />
            <UiButton
              v-if="attempt && !work && (['queued', 'running', 'needs_input'].includes(attempt.status) || attempt.managed?.slot_reserved) && !attempt.managed?.cancel_requested"
              variant="danger-ghost"
              :disabled="writing || !!readError"
              @click="confirmCancellation"
            >
              Cancel setup
            </UiButton>
          </div>
          <p v-if="work && recoveryStates.includes(attemptStatus) && !pendingQuestion && !canContinue && !writing && !readError">
            {{ retiring ? 'Waiting for the previous invocation to retire. Refresh before continuing.' : !available ? 'Restore access to the project folder before continuing.' : 'Exact agent-session recovery is unavailable. Refresh to check the recorded recovery condition.' }}
          </p>
        </section>

        <section
          v-if="pendingQuestion && attempt"
          class="setup-question"
          aria-label="Agent question"
        >
          <h2 class="t-h3 flex items-center gap-2">
            <UiIcon
              name="chat"
              :size="21"
            />
            Agent question
          </h2>
          <p class="whitespace-pre-wrap">
            {{ pendingQuestion.prompt }}
          </p>
          <p
            v-if="error && !readError"
            role="alert"
            class="text-danger-fg"
          >
            {{ error }}
          </p>
          <p
            v-if="!managed || pendingQuestion.response_channel === 'existing_agent'"
            class="text-fg-muted"
          >
            Answer in the agent session where you started setup.
          </p>
          <template v-else>
            <p
              v-if="retiring"
              class="text-fg-muted"
            >
              The agent is finishing its previous turn. Check again before sending.
            </p>
            <p
              v-else-if="!work"
              class="text-fg-muted"
            >
              This earlier setup cannot continue here. Its recorded results are retained. Check the recovery information for this attempt.
            </p>
            <SetupQuestionForm
              v-if="work"
              :key="questionKey"
              :attempt="attempt"
              :pending="writing"
              :disabled="!canAnswer"
              :submit="sendAnswer"
            />
          </template>
        </section>
        <SetupAttemptSummary
          v-else
          :state="state"
          :updates="updates"
        />
      </div>
      <SetupWorkflowResults
        :rows="rows"
        :project-id="projectId"
        :can-update="canStart && !writing"
        :checking="running"
        :writing="writing"
        @update="key => openLaunch(false, key)"
        @refresh="refresh"
      />
    </template>
    <section
      v-else-if="state"
      class="setup-status"
    >
      <h2 class="t-h3">
        No project folder
      </h2>
      <p>Repository setup is available for projects with a bound folder. You can still use this project.</p>
    </section>
    <template v-else-if="!error">
      <div
        class="setup-upper"
        aria-busy="true"
      >
        <UiLoadingState
          label="Loading project setup…"
          class="setup-loading"
        >
          <UiSkeleton :lines="2" />
          <UiSkeleton
            shape="block"
            :height="100"
          />
          <UiSkeleton
            width="42%"
            :height="38"
          />
        </UiLoadingState>
        <UiLoadingState
          label="Checking setup preferences…"
          class="setup-loading"
          shape="detail"
        />
      </div>
      <UiLoadingState
        label="Checking workflow results…"
        class="setup-loading"
        size="lg"
      />
    </template>
    <ProjectSetupLaunchDialog
      v-if="launch && state"
      :key="projectId"
      :state="state"
      :update-key="launch.key"
      :update-all="launch.all"
      :pending="writing"
      :stale="!!readError"
      :error="setup.launchError.value"
      :start="setup.start"
      @read-failure="setup.retire"
      @vue:before-unmount="closeLaunch"
      @close="closeLaunch"
      @review="closeLaunch(); refresh()"
      @started="startedAgain"
    />
    <RunAbortDialog
      v-if="abortTarget"
      :key="`${attempt?.attempt_ref}:${attempt?.request_id}:${abortTarget.runPlanId}`"
      :refreshing="running"
    />
    <UiDialog
      v-if="state && !readError && cancelTarget && cancelTarget.request_id === attempt?.request_id"
      :model-value="!!cancelTarget"
      title="Stop project setup?"
      described-by="setup-cancel-description"
      size="sm"
      :static-backdrop="writing"
      :no-escape="writing"
      :hide-close="writing"
      @vue:before-unmount="cancelTarget = null"
      @update:model-value="value => { if (!value && !writing) cancelTarget = null }"
    >
      <div class="space-y-3">
        <p id="setup-cancel-description">
          Completed workflow results are kept. Files may already have changed; stopping setup does not roll them back.
        </p>
        <template v-if="cancelTarget?.entry_kind === 'existing_agent'">
          <p>Stop the previous setup work in your agent app first. StackOS cannot stop that agent or verify that it has exited.</p>
          <UiCheckbox
            v-model="externalWorkStopped"
            :disabled="writing"
            label="I stopped the previous setup work in my agent app."
          />
        </template>
      </div>
      <template #footer>
        <UiButton
          variant="ghost"
          :disabled="writing"
          @click="cancelTarget = null"
        >
          Keep working
        </UiButton>
        <UiButton
          variant="danger"
          :loading="writing"
          :disabled="writing || (cancelTarget?.entry_kind === 'existing_agent' && !externalWorkStopped)"
          @click="stop"
        >
          Stop setup
        </UiButton>
      </template>
    </UiDialog>
  </UiPageShell>
</template>

<style scoped>
.setup-page { container: setup / inline-size; overflow-wrap: anywhere; }
.setup-upper { display: grid; grid-template-columns: minmax(0, 1.3fr) minmax(320px, 1fr); gap: var(--space); }
.setup-status, .setup-loading, .setup-question, .setup-alert { padding: var(--inset); background: var(--panel); border-radius: var(--radius); min-width: 0; }
.setup-status, .setup-question { display: grid; align-content: start; gap: 16px; }
.setup-status h2 { font-size: 22px; font-weight: 560; line-height: 1.28; letter-spacing: -.02em; }
.setup-status p:not([role='alert']) { color: var(--muted); }
.setup-alert { color: var(--red); }
.setup-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 9px; }
.setup-actions:empty { display: none; }
.setup-question { gap: 11px; }
@container setup (max-width: 780px) {
  .setup-upper { grid-template-columns: minmax(0, 1fr); }
  .setup-question { order: -1; }
}
@container setup (max-width: 550px) {
  .setup-status h2 { font-size: 19px; }
}
</style>
