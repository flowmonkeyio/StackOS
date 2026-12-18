<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { UiButton, UiIcon, UiLoadingState, UiPageShell } from '@/components/ui'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'
import { usePolling } from '@/composables/usePolling'
import { useProjectsStore } from '@/stores/projects'
import HomeDashboard from './home/HomeDashboard.vue'
import HomeConnectionsSection from './home/HomeConnectionsSection.vue'
import { useProjectOverview } from './home/useProjectOverview'
import { useProjectSetup } from './project-setup/useProjectSetup'
import ProjectSetupLaunchDialog from './project-setup/ProjectSetupLaunchDialog.vue'

const { projectId } = useProjectRouteScope()
const router = useRouter()
const setup = useProjectSetup(projectId, { retainReminder: true, summaryOnly: true })
const { state: setupState, error: setupError, writing: setupWriting, actionLabel, reminder, reminderUpdateCount } = setup
const retryingSetup = ref(false)
async function retrySetup() {
  retryingSetup.value = true
  try { await setup.refresh() }
  finally { retryingSetup.value = false }
}
const launchOpen = ref(false)
const setupTitle = computed(() => {
  if (setupState.value?.folder_status === 'unavailable') return 'Project folder unavailable'
  if (setupError.value) return 'Couldn’t check project setup'
  if (setupState.value?.attempt_diagnostic) return 'Project setup needs attention'
  if (reminder.value === 'setup') return 'Set up this project'
  if (reminder.value === 'updates') return 'Workflow updates available'
  if (setupState.value?.folder_status === 'directoryless') return 'No project folder'
  if (!setupState.value?.eligible) return 'Project setup unavailable'
  if (setup.ready.value) return 'Project setup complete'
  return 'Project setup'
})
const setupDetail = computed(() => {
  if (setupError.value) return setupError.value
  if (setupState.value?.folder_status === 'unavailable') return 'Setup history is retained. Restore access to the folder, then check again.'
  if (setupState.value?.attempt_diagnostic) return 'Review the retained setup attempt.'
  if (reminderUpdateCount.value && (reminder.value || setupState.value?.eligible)) {
    return `Review ${reminderUpdateCount.value} ${reminderUpdateCount.value === 1 ? 'workflow' : 'workflows'} with updates`
  }
  if (reminder.value === 'setup') return 'Let your agent prepare the workflows you need.'
  if (setupState.value?.folder_status === 'directoryless') return 'This project has no linked workspace.'
  if (!setupState.value?.eligible) return 'Setup is unavailable for this project.'
  if (setup.ready.value) return 'The configured workflows are ready to use.'
  return setupState.value.current_attempt ? 'Review the latest attempt.' : 'Manage your workflows.'
})
function openSetup(): void {
  if (setup.opensLaunch.value && !setupError.value) launchOpen.value = true
  else void router.push(`/projects/${projectId.value}/setup`)
}
function viewSetup(): void {
  launchOpen.value = false
  void router.push(`/projects/${projectId.value}/setup`)
}
const overview = useProjectOverview(projectId)
const { project, accounts, loading, connectionsLoaded, errors } = overview
const projects = useProjectsStore()
const currentProject = computed(() => projects.getById(projectId.value) ?? project.value)
const projectName = computed(() => projects.isProjectDeleted(projectId.value) ? 'Project unavailable'
  : currentProject.value?.name)
usePolling(overview.load, { intervalMs: 30_000 })
function refreshScope() {
  return Promise.all([overview.load(true), setup.refresh()])
}
</script>

<template>
  <UiPageShell class="home-console">
    <HomeDashboard
      :key="projectId"
      :project-id="projectId"
      :project-name="projectName"
      :refresh-scope="refreshScope"
    >
      <template #reminder>
        <div class="home-setup-slot">
          <div
            class="home-setup-body"
            :aria-label="reminder ? 'Project setup reminder' : undefined"
            :role="reminder ? 'region' : undefined"
            :aria-busy="retryingSetup || (!setupState && !setupError && setup.running.value) || undefined"
          >
            <UiLoadingState
              v-if="!setupState && !reminder && !setupError"
              inline
              label="Checking project setup…"
            />
            <div
              v-else
              class="setup-summary"
            >
              <UiIcon
                :name="!setupState?.eligible && !setupError ? 'folder' : 'settings'"
                :size="19"
              />
              <div>
                <h2>{{ setupTitle }}</h2>
                <RouterLink
                  v-if="setupState?.eligible && setupState.folder_status === 'available' && setupState.update_count && !setupError && !setupWriting"
                  :to="`/projects/${projectId}/setup`"
                  class="setup-results-link focus-ring"
                >
                  <span>{{ setupDetail }}</span>
                  <UiIcon
                    name="arrow-up-right"
                    :size="13"
                  />
                </RouterLink>
                <p
                  v-else
                  :role="setupError ? 'alert' : undefined"
                >
                  {{ setupDetail }}
                </p>
              </div>
            </div>
            <div class="home-setup-action">
              <UiButton
                v-if="setupError || setupState?.folder_status === 'unavailable'"
                size="sm"
                :loading="retryingSetup"
                @click="retrySetup"
              >
                Check again
              </UiButton>
              <UiButton
                v-else-if="reminder"
                size="sm"
                variant="ghost"
                :loading="setupWriting"
                :disabled="!setupState"
                @click="setup.dismiss(reminder)"
              >
                Don't show again
              </UiButton>
              <UiButton
                v-if="setupState?.eligible || reminder"
                size="sm"
                variant="primary"
                :disabled="!setupState || setupWriting"
                @click="openSetup"
              >
                {{ reminder === 'setup' ? 'Set up project' : reminder === 'updates' ? 'Review updates' : actionLabel }}<span
                  v-if="!reminder && setupState?.update_count"
                  class="ml-1"
                  :aria-label="setupState.update_count + ' workflow updates available'"
                > · {{ setupState.update_count }}</span>
              </UiButton>
            </div>
          </div>
        </div>
      </template>
    </HomeDashboard>
    <HomeConnectionsSection
      :key="'connections-' + projectId"
      :accounts="accounts"
      :loading="loading"
      :loaded="connectionsLoaded"
      :error="errors.connections"
      :project-id="projectId"
      @refresh="overview.load(false, true)"
    />
    <ProjectSetupLaunchDialog
      v-if="launchOpen && setupState"
      :key="'setup-' + projectId"
      :state="setupState"
      :pending="setupWriting"
      :error="setup.launchError.value"
      :stale="!!setup.readError.value"
      :start="setup.start"
      @read-failure="setup.retire"
      @vue:before-unmount="launchOpen = false; setup.clearLaunchError()"
      @close="launchOpen = false"
      @review="viewSetup"
      @started="viewSetup"
    />
  </UiPageShell>
</template>

<style scoped>
.home-console {
  container: dashboard / inline-size;
}
.home-setup-slot { container: setup-home / inline-size; min-width: 0; }
.home-setup-body, .setup-summary, .home-setup-action {
  display: flex;
  align-items: center;
  gap: 10px;
}
.home-setup-body {
  /* Reserve the resolved reminder while checking setup. Longer messages can grow. */
  min-height: 54px;
  padding: 4px 14px;
  justify-content: space-between;
  background: var(--soft);
  border-radius: var(--radius-md);
}
.setup-summary { min-width: 0; overflow-wrap: anywhere; }
.setup-summary > svg { flex: none; color: var(--muted); }
.setup-results-link { display: flex; width: fit-content; align-items: center; min-height: 24px; gap: 4px; font-size: 12px; color: var(--muted); }
.setup-results-link:hover { color: var(--text); text-decoration: underline; text-underline-offset: 3px; }
h2 { font-size: 14px; line-height: 1.35; font-weight: 555; }
p { margin-top: 2px; color: var(--muted); font-size: 12px; line-height: 1.4; }
p[role=alert] { color: var(--color-danger-fg); }
.home-setup-action { gap: 6px; flex-wrap: wrap; flex: none; max-width: 100%; }
@container setup-home (width >= 595px) {
  .setup-summary > div { display: flex; align-items: baseline; flex-wrap: wrap; gap: 2px 8px; }
}
@container setup-home (595px <= width <= 650px) {
  .home-setup-body { min-height: 66px; }
}
@container setup-home (width < 595px) {
  .home-setup-body { min-height: 108px; padding: 10px 12px; flex-direction: column; align-items: start; justify-content: center; gap: 8px; }
  .home-setup-action { width: 100%; justify-content: end; }
  .home-setup-action:empty { display: none; }
  .setup-summary > svg { display: none; }
  .home-setup-action :deep(.ui-button) { font-size: 12px; padding-inline: 10px; }
}
@container setup-home (width <= 464px) {
  .home-setup-body { min-height: 120px; }
}
</style>
