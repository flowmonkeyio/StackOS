<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { UiButton, UiCard, UiPageShell, UiSkeleton } from '@/components/ui'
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
const launchOpen = ref(false)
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
const description = computed(() => currentProject.value?.domain || 'Current project work')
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
      :description="description"
      :refresh-scope="refreshScope"
    >
      <template #actions>
        <div class="home-setup-action">
          <UiButton
            v-if="setupState?.eligible"
            variant="primary"
            :disabled="setupWriting"
            @click="openSetup"
          >
            {{ actionLabel }}<span
              v-if="setupState.update_count"
              class="ml-1"
              :aria-label="`${setupState.update_count} workflow updates available`"
            > · {{ setupState.update_count }}</span>
          </UiButton>
        </div>
      </template>
      <template #reminder>
        <div class="home-setup-slot">
          <UiCard
            v-if="!setupState && !reminder && !setupError"
            aria-label="Loading project setup"
            aria-busy="true"
            class="home-setup-placeholder"
          >
            <UiSkeleton
              :height="16"
              width="12rem"
            />
            <UiSkeleton
              :height="12"
              width="16rem"
              class="mt-2 max-w-full"
            />
          </UiCard>
          <UiCard
            v-if="reminder"
            aria-label="Project setup reminder"
          >
            <div class="home-setup-reminder-body flex flex-wrap items-center justify-between gap-3">
              <div class="min-w-0">
                <h2 class="t-h3">
                  {{ reminder === 'setup' ? 'Set up this project' : 'Workflow updates available' }}
                </h2>
                <p class="mt-1 text-fg-muted">
                  {{ reminder === 'setup' ? 'Let your agent prepare the workflows you need.' : `${reminderUpdateCount} workflows have new setup guidance.` }}
                </p>
              </div>
              <div class="flex flex-wrap items-center gap-2">
                <UiButton
                  variant="ghost"
                  size="sm"
                  :loading="setupWriting"
                  @click="setup.dismiss(reminder)"
                >
                  Don't show again
                </UiButton>
                <UiButton
                  variant="primary"
                  size="sm"
                  :disabled="setupWriting"
                  @click="openSetup"
                >
                  {{ reminder === 'setup' ? 'Set up project' : 'Review updates' }}
                </UiButton>
              </div>
            </div>
          </UiCard>
          <div
            v-if="setupError || setupState?.folder_status === 'unavailable'"
            role="status"
            class="flex flex-wrap items-center gap-2 text-xs text-fg-muted"
          >
            <span>{{ setupError || 'The project folder is unavailable. Setup history is retained. Restore access to the folder, then check again.' }}</span>
            <UiButton
              size="sm"
              :loading="setup.running.value"
              @click="setup.refresh"
            >
              Check again
            </UiButton>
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
      :error="setupError"
      :start="setup.start"
      @close="launchOpen = false"
      @started="viewSetup"
    />
  </UiPageShell>
</template>

<style scoped>
.home-console {
  container: home-console / inline-size;
}
.home-setup-action {
  min-height: 35px;
  min-width: 112px;
}
/* A delayed setup check reserves room for its reminder. The settled page
   releases the slot when there is no prompt or error to act on. */
.home-setup-slot:empty,
.home-setup-action:empty { display: none; }
.home-setup-slot,
.home-setup-placeholder {
  box-sizing: border-box;
  min-height: 5rem;
}
@container home-console (max-width: 40rem) {
  .home-setup-reminder-body {
    flex-direction: column;
    align-items: flex-start;
  }
  .home-setup-slot,
  .home-setup-placeholder {
    min-height: 7.5rem;
  }
}
@container home-console (max-width: 26rem) {
  .home-setup-slot,
  .home-setup-placeholder {
    min-height: 10rem;
  }
}
@container home-console (max-width: 20rem) {
  .home-setup-slot,
  .home-setup-placeholder {
    min-height: 11rem;
  }
  .home-setup-reminder-body > div:last-child {
    flex-direction: column;
    align-items: flex-start;
  }

}
</style>
