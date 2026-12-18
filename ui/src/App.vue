<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { storeToRefs } from 'pinia'
import { isNavigationFailure, NavigationFailureType, RouterView, useRoute, useRouter } from 'vue-router'
import { appPages, projectsPage } from '@/lib/stackos/appNavigation'
import { isStackOsNavItemActive } from '@/lib/stackos/nav'
import { desktop } from '@/lib/desktop'
import { modalRoot, useModalOpen } from '@/components/ui/overlayStack'
import { UiButton, UiIcon, UiInput, UiLoadingState, UiSidePanel } from '@/components/ui'
import ShellSearch from '@/components/ShellSearch.vue'
import ShellService from '@/components/ShellService.vue'
import HomeProjectsSection from '@/views/home/HomeProjectsSection.vue'
import DesktopUpdatePrompt from '@/components/DesktopUpdatePrompt.vue'
import ProjectSwitcher from '@/components/ProjectSwitcher.vue'
import ProjectRenameDialog from '@/components/ProjectRenameDialog.vue'
import ProjectDeleteDialog from '@/components/ProjectDeleteDialog.vue'
import PluginNavRenderer from '@/components/renderers/PluginNavRenderer.vue'
import UiToast from '@/components/ui/UiToast.vue'
import { useTaskNotifications } from '@/composables/useTaskNotifications'
import { useProjectNavigation } from '@/composables/useProjectNavigation'
import { useToastsStore } from '@/stores/toasts'
import { useHomeSystemStatus } from '@/views/home/useHomeSystemStatus'

const toasts = useToastsStore()
const route = useRoute()
useTaskNotifications()

const { items: toastItems } = storeToRefs(toasts)
const modalOpen = useModalOpen(toasts.setModalOpen)
const visibleToasts = computed(() => toastItems.value.filter(item => !modalOpen.value || !item.deferInModal))
const {
  desktopRail,
  projectItems,
  currentProject,
  projectNavSections,
  navigationProjectId,
  pluginsExpanded,
  pluginsPending,
  pluginError,
  requestPluginLinks,
  loadPluginLinks,
  routeViewKey,
  selectProject,
  projectManagementLoading,
  projectManagementPending,
  projectOrderReady,
  projectManagementError,
  loadProjectCatalog,
  moveProject,
  renameProjectTarget,
  requestProjectRename,
  requestProjectDelete,
  closeProjectRename,
  deleteProjectTarget,
  closeProjectDelete,
  finishProjectDeletion,
  viewProjectWork,
} = useProjectNavigation()

// index.html has already resolved the saved choice or system appearance.
const theme = ref<'light' | 'dark'>(document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light')
const systemAppearance = window.matchMedia?.('(prefers-color-scheme: dark)')

const router = useRouter()
const tool = ref<'pages' | 'service' | 'help' | 'attention' | 'search' | null>(null)
const { health, statusLabel, statusTone, loadHealth } = useHomeSystemStatus()
const serviceVersion = computed(() => health.value.kind === 'ok' && health.value.data.version
  ? 'v' + health.value.data.version : '')
const serviceCaption = computed(() => {
  if (statusTone.value === 'danger') return 'Offline'
  if (statusTone.value === 'warning') return 'Warning'
  if (statusTone.value === 'neutral') return '…'
  return serviceVersion.value || statusLabel.value
})
const serviceFacts = computed(() => [statusLabel.value, serviceVersion.value].filter(Boolean))
const serviceDescription = computed(() => serviceFacts.value.filter(fact => fact !== serviceCaption.value).join(' · '))
const serviceLink = computed(() => route.path === '/' && route.hash === '#local-service')
const pageQuery = ref('')
const mobileExpanded = ref(false)
const compactSections = computed(() => [
  ...projectNavSections.value, { key: 'app', label: 'App', items: appPages },
])
const isDirectory = computed(() => route.path === '/' && route.query.view === 'projects')
const main = ref<HTMLElement>()
function skipToContent() {
  // A fragment visit would refocus main when returning from a dialog.
  main.value?.focus({ preventScroll: true })
  main.value?.scrollIntoView?.({ block: 'start', behavior: 'instant' })
}
function closeTool() {
  tool.value = null
  pageQuery.value = ''
  mobileExpanded.value = false
}
function closeService() {
  closeTool()
  if (serviceLink.value) void router.replace({ path: '/', query: route.query })
}
function toggleMobilePlugins(open: boolean, retry = false) {
  mobileExpanded.value = open
  if (open) loadPluginLinks(retry)
}
function filterPages(value: string | number | null) {
  const filtering = Boolean(pageQuery.value.trim())
  pageQuery.value = String(value ?? '')
  if (!filtering && pageQuery.value.trim()) loadPluginLinks()
}
const removeAfterEach = router.afterEach((to, from, failure) => {
  if ((!failure && to.fullPath !== from.fullPath) || isNavigationFailure(failure, NavigationFailureType.duplicated)) {
    closeTool()
    if (serviceLink.value) tool.value = 'service'
    else if (!failure && from.path === '/' && from.query.view === 'projects' && (window.scrollX || window.scrollY))
      window.scrollTo(0, 0)
  }
})
const projectSwitcher = ref<InstanceType<typeof ProjectSwitcher> | null>(null)
async function onProjectDeleteClosed(): Promise<void> {
  closeProjectDelete()
  await nextTick()
  // The deleted row's action opener no longer exists. Preserve the primitive's
  // normal return focus when it does; otherwise return to the stable selector.
  if (document.activeElement === document.body) projectSwitcher.value?.focusTrigger()
}

function applyTheme(value: 'light' | 'dark') {
  theme.value = value
  document.documentElement.classList.toggle('dark', value === 'dark')
  document.documentElement.dataset.theme = value
  document.documentElement.style.colorScheme = value
}

function followSystemAppearance() {
  applyTheme(systemAppearance ? (systemAppearance.matches ? 'dark' : 'light') : theme.value)
}

function setTheme(value: 'light' | 'dark') {
  systemAppearance?.removeEventListener('change', followSystemAppearance)
  applyTheme(value)
  void desktop.setTheme(value)
  try {
    localStorage.setItem('cs:theme', value)
  } catch {
    // The current window still follows the chosen appearance.
  }
}
function shortcut(event: KeyboardEvent) {
  if (event.defaultPrevented || isAuthErrorRoute.value) return
  if (event.metaKey || event.ctrlKey) {
    if (event.shiftKey && event.key.toLowerCase() === 'l') {
      event.preventDefault()
      setTheme(theme.value === 'dark' ? 'light' : 'dark')
    } else if (event.key.toLowerCase() === 'k' && !modalRoot()) {
      event.preventDefault()
      tool.value = 'search'
    }
  } else if (event.key === '?' && !modalRoot()
    && !(event.target instanceof Element && event.target.closest('input,textarea,[contenteditable]'))) {
    event.preventDefault()
    tool.value = 'help'
  }
}

onMounted(() => {
  // Keep an unset preference linked to macOS, even when the current colors
  // happen to match a previously cached native theme.
  let saved: string | null = null
  try { saved = localStorage.getItem('cs:theme') } catch { /* Storage is optional. */ }
  if (saved === 'light' || saved === 'dark') {
    applyTheme(saved)
    void desktop.setTheme(saved)
  } else {
    systemAppearance?.addEventListener('change', followSystemAppearance)
    followSystemAppearance()
    void desktop.setTheme('system')
  }
  if (serviceLink.value) tool.value = 'service'
  window.addEventListener('keydown', shortcut)
})
onBeforeUnmount(() => {
  removeAfterEach()
  systemAppearance?.removeEventListener('change', followSystemAppearance)
  window.removeEventListener('keydown', shortcut)
})
const isAuthErrorRoute = computed(() => route.name === 'auth-error')
</script>

<template>
  <RouterView v-if="isAuthErrorRoute" />
  <div
    v-else
    class="console"
  >
    <a
      href="#cs-main"
      class="skip-link focus-ring"
      @click.prevent="skipToContent"
    >
      Skip to content
    </a>
    <header class="mast">
      <RouterLink
        to="/"
        class="brand focus-ring"
        aria-label="StackOS overview"
      >
        <img
          class="brand-symbol"
          src="@/assets/stackos-icon.png"
          width="41"
          height="41"
          alt=""
        >
        <span>StackOS</span>
      </RouterLink>
      <nav
        class="capsule app-nav"
        aria-label="App navigation"
      >
        <span>App</span>
        <RouterLink
          v-for="page in appPages"
          :key="page.key"
          :to="page.to"
          class="focus-ring"
          :class="{ active: isStackOsNavItemActive(page, route.path) }"
          :aria-current="isStackOsNavItemActive(page, route.path) ? 'page' : undefined"
        >
          {{ page.label }}
        </RouterLink>
      </nav>
      <div class="utility-wrap">
        <div
          class="capsule themes"
          role="group"
          aria-label="Theme"
        >
          <button
            v-for="mode in (['light', 'dark'] as const)"
            :key="mode"
            type="button"
            class="focus-ring icon-btn"
            :aria-pressed="theme === mode"
            :aria-label="'Switch to ' + mode + ' theme'"
            :title="mode === 'dark' ? 'Dark mode' : 'Light mode'"
            @click="setTheme(mode)"
          >
            <UiIcon :name="mode === 'dark' ? 'moon' : 'sun'" />
          </button>
        </div>
        <div class="capsule utilities">
          <button
            type="button"
            class="focus-ring icon-btn"
            aria-label="Search StackOS"
            aria-keyshortcuts="Meta+k Control+k"
            title="Search StackOS (⌘ K)"
            @click="tool = 'search'"
          >
            <UiIcon name="search" />
          </button>
          <button
            type="button"
            class="focus-ring icon-btn"
            aria-label="Needs attention"
            title="Needs attention"
            @click="tool = 'attention'"
          >
            <UiIcon name="bell" />
            <span
              v-if="toastItems.length"
              class="signal"
            />
          </button>
          <button
            type="button"
            class="focus-ring icon-btn"
            aria-label="Help"
            title="Help and shortcuts"
            @click="tool = 'help'"
          >
            <UiIcon name="info" />
          </button>
        </div>
      </div>
    </header>
    <div class="workspace">
      <aside
        id="cs-sidebar"
        class="rail z-dropdown"
        aria-label="Current project"
      >
        <div class="project-box">
          <ProjectSwitcher
            ref="projectSwitcher"
            :items="projectItems"
            :selected-project="currentProject"
            :loading="projectManagementLoading"
            :management-pending="projectManagementPending"
            :management-open="Boolean(renameProjectTarget || deleteProjectTarget)"
            :order-ready="projectOrderReady"
            :error="projectManagementError"
            @select="selectProject"
            @opened="loadProjectCatalog"
            @manage="router.push(projectsPage.to)"
            @move="moveProject"
            @rename="requestProjectRename"
            @delete="requestProjectDelete"
          />
          <button
            type="button"
            class="focus-ring mobile-toggle"
            :aria-expanded="tool === 'pages'"
            aria-haspopup="dialog"
            @click="tool = 'pages'"
          >
            <UiIcon
              name="menu"
              class="size-5"
            />Project pages
          </button>
        </div>
        <nav
          aria-label="Project navigation"
          class="rail-content"
        >
          <UiLoadingState
            v-if="!projectNavSections.length && projectManagementLoading"
            size="sm"
            label="Loading projects…"
          />
          <p
            v-else-if="!projectNavSections.length"
            class="p-3 text-fg-muted"
          >
            {{ projectManagementError ? 'Project list unavailable.' : 'Connect your first project to see its navigation here.' }}
          </p>
          <PluginNavRenderer
            v-else
            :sections="projectNavSections"
            :expanded="pluginsExpanded"
            :loading="pluginsPending"
            :error="pluginError"
            @expand="requestPluginLinks"
          />
        </nav>
        <div
          v-if="desktopRail"
          class="rail-about"
          @vue:mounted="loadHealth"
        >
          <RouterLink
            class="focus-ring-inset"
            :to="projectsPage.to"
            :aria-current="isDirectory ? 'page' : undefined"
          ><UiIcon name="folder" />Projects</RouterLink>
          <button
            type="button"
            class="focus-ring-inset rail-service"
            :aria-label="'Local service ' + serviceCaption"
            aria-haspopup="dialog"
            aria-describedby="rail-service-status"
            :data-tone="statusTone"
            :title="'Local service · ' + serviceFacts.join(' · ')"
            @click="tool = 'service'"
          >
            <span class="truncate">{{ serviceCaption }}</span>
            <span
              id="rail-service-status"
              class="sr-only"
              role="status"
            >{{ serviceDescription }}</span>
            <UiIcon
              name="settings"
              class="size-4"
            />
          </button>
        </div>
      </aside>
      <main
        id="cs-main"
        ref="main"
        class="focus-ring"
        tabindex="-1"
      >
        <HomeProjectsSection
          v-if="isDirectory"
          @rename="requestProjectRename"
          @delete="requestProjectDelete"
        />
        <RouterView
          v-else
          :key="routeViewKey"
        />
      </main>
    </div>
    <UiSidePanel
      :model-value="tool === 'pages'"
      :title="currentProject ? currentProject.name + ' · Project pages' : 'Project pages'"
      @close="closeTool"
    >
      <UiInput
        type="search"
        data-autofocus
        aria-label="Find a project page"
        placeholder="Find a project page"
        :model-value="pageQuery"
        class="mb-3"
        @update:model-value="filterPages"
      />
      <PluginNavRenderer
        compact
        :sections="compactSections"
        :expanded="mobileExpanded"
        :loading="pluginsPending"
        :error="pluginError"
        :query="pageQuery"
        @expand="toggleMobilePlugins"
      />
      <template #footer>
        <UiButton
          icon-left="settings"
          @click="tool = 'service'"
        >
          Local service
        </UiButton>
        <UiButton @click="router.push(projectsPage.to)">
          Projects
        </UiButton>
      </template>
    </UiSidePanel>
    <ShellSearch
      v-if="tool === 'search' || tool === 'attention'"
      :mode="tool"
      :sections="compactSections"
      :loading="pluginsPending"
      :error="pluginError"
      :project-id="navigationProjectId"
      @plugins="loadPluginLinks"
      @close="closeTool"
    />
    <ShellService
      v-if="tool === 'service' || tool === 'help'"
      :mode="tool"
      @service="tool = 'service'"
      @close="closeService"
    />
    <ProjectRenameDialog
      v-if="renameProjectTarget"
      :key="renameProjectTarget.id"
      :project="renameProjectTarget"
      @close="closeProjectRename"
    />
    <ProjectDeleteDialog
      v-if="deleteProjectTarget"
      :key="deleteProjectTarget.id"
      :project="deleteProjectTarget"
      :finish="finishProjectDeletion"
      :view-work="viewProjectWork"
      @close="onProjectDeleteClosed"
    />
    <ul
      v-if="visibleToasts.length > 0 && tool !== 'attention'"
      class="notice-stack focus-ring pointer-events-auto fixed right-4 z-toast flex w-96 max-w-[calc(100vw-2rem)] flex-col gap-2 overflow-y-auto overscroll-contain"
      aria-label="Notifications"
      tabindex="0"
    >
      <li
        v-for="t in visibleToasts"
        :key="t.id"
        class="toast-enter shrink-0"
      >
        <UiToast
          :tone="t.kind === 'error' ? 'danger' : t.kind"
          :title="t.title"
          :description="t.detail"
          :annotation="t.annotation"
          :action-label="t.actionLabel"
          @action="t.onAction?.()"
          @dismiss="toasts.dismiss(t.id)"
        />
      </li>
    </ul>
    <DesktopUpdatePrompt />
  </div>
</template>

<style scoped src="./shell.css"></style>
