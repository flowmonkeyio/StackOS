<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import ProjectCreateDialog from '@/components/ProjectCreateDialog.vue'
import { UiButton, UiCallout, UiCard, UiConfirmDialog, UiEmptyState, UiPageHeader, UiPageShell, UiSectionHeader, UiSegmentedControl, UiSkeleton } from '@/components/ui'
import { useAuthStore } from '@/stores/auth'
import { isDesktopShell } from '@/lib/desktop'
import { GETTING_STARTED_URL } from '@/lib/externalLinks'
import { useStackOsCatalogStore } from '@/stores/plugins'
import { useProjectsStore, type Project } from '@/stores/projects'
import ActiveTaskList from './home/ActiveTaskList.vue'
import DeliveryCapacityControl from './home/DeliveryCapacityControl.vue'
import HomeConnectionsSection from './home/HomeConnectionsSection.vue'
import HomeSystemStatusCard from './home/HomeSystemStatusCard.vue'
import { useHomeAgentHostStatuses } from './home/useHomeAgentHostStatuses'
import { useHomeSystemStatus } from './home/useHomeSystemStatus'
import { useHomeSubscriptions } from './home/useHomeSubscriptions'
import AgentActivitySection from './home/AgentActivitySection.vue'
import { useAgentStats } from './home/useAgentStats'

const isShell = isDesktopShell()
const auth = useAuthStore()
const router = useRouter()
const isServerMode = computed(() => auth.mode === 'server')
const repairOpen = ref(false)
const createProjectOpen = ref(false)
const activeTasks = ref<InstanceType<typeof ActiveTaskList> | null>(null)
const capacityControl = ref<InstanceType<typeof DeliveryCapacityControl> | null>(null)
const catalog = useStackOsCatalogStore()
const projects = useProjectsStore()
const accounts = computed(() => catalog.homeAccounts)
const agents = useAgentStats(undefined, { enabled: auth.mode !== 'server' })
const usageVisibility = ref<boolean | null>(true)
function setUsageVisibility(value: string | number): void {
  usageVisibility.value = value === 'all' ? null : value === 'active'
  void agents.setVisibility(usageVisibility.value)
}
const { summary: agentSummary, loading: agentsLoading, error: agentsError, filters: agentFilters } = agents
const { hostStatuses, hostStatusSummary, loadHostStatuses, applyHostStatuses } =
  useHomeAgentHostStatuses(isShell, false)
const quotas = useHomeSubscriptions()
async function refreshHostPanel(): Promise<void> {
  await Promise.all([loadHostStatuses(), quotas.load(true)])
}
const { health, systemBusy, statusTone, statusLabel, systemFacts, loadHealth, runSystemAction } =
  useHomeSystemStatus({ onDoctorResult: applyHostStatuses, onRepairComplete: refreshHostPanel })

let unmounted = false
onBeforeUnmount(() => { unmounted = true })

onMounted(() => {
  // Queue fast local reads before slow native-CLI quota probes so HTTP/1.1
  // connection slots are not held ahead of primary Overview data. Active-task
  // and usage readers coalesce synchronous mount callers across one microtask,
  // so queue quotas after that microtask boundary with zero timer delay.
  void catalog.refreshHomeAccounts()
  if (auth.mode === 'server') {
    if (auth.hasActiveSession && !projects.catalogLoaded && !projects.loading && !projects.error) {
      void projects.refresh()
    }
  } else {
    void agents.load()
    void loadHealth()
    void loadHostStatuses()
    queueMicrotask(() => {
      if (!unmounted) void quotas.load()
    })
  }
})

const refreshing = ref(false)
async function refresh(): Promise<void> {
  refreshing.value = true
  try {
    await Promise.all([
      projects.loadAll(),
      catalog.refreshHomeAccounts(),
      ...(isServerMode.value
        ? []
        : [activeTasks.value?.refresh(), capacityControl.value?.refresh(), agents.load(), loadHealth(), refreshHostPanel()]),
    ])
  } finally { refreshing.value = false }
}
function onProjectCreated(project: Project): void {
  createProjectOpen.value = false
  projects.setActiveProjectId(project.id)
  void router.push(`/projects/${project.id}`)
}
function confirmRepair(): void {
  repairOpen.value = false
  void runSystemAction('repair')
}
</script>

<template>
  <UiPageShell>
    <UiPageHeader
      title="Overview"
      :description="auth.mode === 'server' ? 'Your private projects' : 'Your local runtime and projects'"
    >
      <template #actions>
        <DeliveryCapacityControl
          v-if="!isServerMode"
          ref="capacityControl"
        />
        <UiButton
          v-if="isServerMode"
          variant="primary"
          size="sm"
          icon-left="plus"
          @click="createProjectOpen = true"
        >
          New project
        </UiButton>
        <UiButton
          variant="secondary"
          size="sm"
          icon-left="refresh"
          :loading="refreshing"
          @click="refresh"
        >
          Refresh
        </UiButton>
        <UiButton
          :href="GETTING_STARTED_URL"
          target="_blank"
          rel="noopener noreferrer"
          variant="ghost"
          size="sm"
          icon-right="external-link"
          aria-label="Open the Getting Started guide in your browser"
        >
          Getting started
        </UiButton>
      </template>
    </UiPageHeader>
    <UiCallout
      v-if="isServerMode && projects.error"
      tone="danger"
      title="Could not load projects"
    >
      {{ projects.error }}
      <template #actions>
        <UiButton
          variant="secondary"
          size="sm"
          :loading="projects.loading"
          @click="projects.loadAll()"
        >
          Retry
        </UiButton>
      </template>
    </UiCallout>
    <UiCard
      v-if="isServerMode && projects.items.length"
      section
      aria-label="Your projects"
    >
      <UiSectionHeader
        title="Projects"
        description="Open a project to inspect work, automations, and connected services."
      />
      <ul class="mt-3 divide-y divide-border-subtle">
        <li
          v-for="project in projects.items"
          :key="project.id"
          class="flex items-center justify-between gap-3 py-2.5 first:pt-0 last:pb-0"
        >
          <div class="min-w-0">
            <p class="truncate text-sm font-medium text-fg-strong">
              {{ project.name }}
            </p>
            <p class="truncate text-xs text-fg-muted">
              {{ project.slug }} · {{ project.domain }}
            </p>
          </div>
          <UiButton
            size="sm"
            variant="secondary"
            icon-right="arrow-right"
            @click="router.push(`/projects/${project.id}`)"
          >
            Open
          </UiButton>
        </li>
      </ul>
    </UiCard>
    <UiCard
      v-else-if="isServerMode && (projects.loading || !projects.catalogLoaded) && projects.items.length === 0 && !projects.error"
      section
      aria-label="Loading projects"
      aria-busy="true"
    >
      <div class="space-y-3">
        <UiSkeleton class="h-5 w-32" />
        <div class="space-y-2.5">
          <UiSkeleton
            v-for="n in 3"
            :key="n"
            shape="block"
            height="52px"
          />
        </div>
      </div>
    </UiCard>
    <UiEmptyState
      v-else-if="isServerMode && projects.catalogLoaded && !projects.loading && !projects.error"
      title="No projects yet"
      description="Create your first project to organize work, connections, and automations."
      icon="folder"
      framed
    >
      <template #actions>
        <UiButton
          variant="primary"
          size="sm"
          icon-left="plus"
          @click="createProjectOpen = true"
        >
          Create project
        </UiButton>
      </template>
    </UiEmptyState>
    <HomeSystemStatusCard
      v-if="!isServerMode"
      :health="health"
      :is-shell="isShell"
      :status-tone="statusTone"
      :status-label="statusLabel"
      :system-facts="systemFacts"
      :system-busy="systemBusy"
      :host-statuses="hostStatuses"
      :host-status-summary="hostStatusSummary"
      :subscriptions="quotas.subscriptions"
      @restart="runSystemAction('restart')"
      @doctor="runSystemAction('doctor')"
      @repair="repairOpen = true"
      @refresh-hosts="refreshHostPanel"
    />
    <ActiveTaskList
      v-if="!isServerMode"
      ref="activeTasks"
    />
    <AgentActivitySection
      v-if="!isServerMode"
      :summary="agentSummary"
      :loading="agentsLoading"
      :error="agentsError"
      :filters="agentFilters"
      global
      @filters="agents.setFilters"
    >
      <template #scope>
        <div class="flex flex-col justify-end gap-1">
          <span class="text-xs text-fg-muted">Projects</span>
          <UiSegmentedControl
            :model-value="usageVisibility === null ? 'all' : usageVisibility ? 'active' : 'archived'"
            :options="[{ key: 'active', label: 'Active' }, { key: 'archived', label: 'Archived' }, { key: 'all', label: 'All' }]"
            label="Project visibility"
            @update:model-value="setUsageVisibility"
          />
        </div>
      </template>
    </AgentActivitySection>
    <HomeConnectionsSection
      :accounts="accounts"
      :loading="catalog.homeAccountsLoading"
      :error="catalog.homeAccountsError"
      :loaded="catalog.homeAccountsLoaded"
    />
    <ProjectCreateDialog
      v-if="isServerMode && createProjectOpen"
      @close="createProjectOpen = false"
      @created="onProjectCreated"
    />
    <UiConfirmDialog
      v-model="repairOpen"
      title="Install or repair StackOS?"
      description="This reinstalls local StackOS assets and restarts the service. It's safe to run, but the service will be briefly unavailable."
      confirm-label="Install or repair"
      cancel-label="Cancel"
      tone="primary"
      @confirm="confirmRepair"
      @cancel="repairOpen = false"
    />
  </UiPageShell>
</template>
