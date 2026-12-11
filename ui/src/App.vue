<script setup lang="ts">
// App shell — dark sidebar + main content + toast region.
//
// The sidebar is the identity anchor: dark in both themes (`sb-*` tokens),
// holding the brand, ProjectSwitcher, primary nav, and theme toggle.
// At < md it becomes a slide-over drawer under a scrim.

import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { storeToRefs } from 'pinia'
import { RouterView, useRoute } from 'vue-router'

import DesktopUpdatePrompt from '@/components/DesktopUpdatePrompt.vue'
import ProjectCreateDialog from '@/components/ProjectCreateDialog.vue'
import ProjectSwitcher from '@/components/ProjectSwitcher.vue'
import ProjectRenameDialog from '@/components/ProjectRenameDialog.vue'
import ProjectDeleteDialog from '@/components/ProjectDeleteDialog.vue'
import PluginNavRenderer from '@/components/renderers/PluginNavRenderer.vue'
import UiIcon from '@/components/ui/UiIcon.vue'
import UiToast from '@/components/ui/UiToast.vue'
import { useTaskNotifications } from '@/composables/useTaskNotifications'
import { UiButton } from '@/components/ui'
import SignInView from '@/views/SignInView.vue'
import { useProjectNavigation } from '@/composables/useProjectNavigation'
import { useAuthStore } from '@/stores/auth'
import type { Project } from '@/stores/projects'
import { useToastsStore } from '@/stores/toasts'

const auth = useAuthStore()
const toasts = useToastsStore()
const route = useRoute()
useTaskNotifications()

const { items: toastItems } = storeToRefs(toasts)
const {
  projectItems,
  currentProject,
  projectNavSections,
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

const theme = ref<'light' | 'dark'>('light')
const drawerOpen = ref(false)
const createProjectOpen = ref(false)
const projectSwitcher = ref<InstanceType<typeof ProjectSwitcher> | null>(null)
const mobileNavTrigger = ref<HTMLButtonElement | null>(null)
let createProjectOpenedFromDrawer = false
function openCreateProject(): void {
  if (auth.mode !== 'server') return
  createProjectOpenedFromDrawer = drawerOpen.value
  closeDrawer()
  createProjectOpen.value = true
}
function restoreProjectTriggerFocus(preferMobileOnClosedDrawer = false): void {
  const mobileBtn = mobileNavTrigger.value
  const switcherTrigger = projectSwitcher.value?.getTrigger() ?? null
  const mobileVisible = Boolean(mobileBtn?.isConnected && mobileBtn.offsetParent !== null)
  const switcherVisible = Boolean(switcherTrigger?.isConnected && switcherTrigger.offsetParent !== null)

  // At < md viewports with the drawer closed, the sidebar is translated off-screen
  // while the mobile top bar (md:hidden) is visible.
  if (!drawerOpen.value && (mobileVisible || (preferMobileOnClosedDrawer && !switcherVisible))) {
    mobileBtn?.focus({ preventScroll: true })
    return
  }
  if (switcherVisible || !mobileVisible) {
    projectSwitcher.value?.focusTrigger()
    return
  }
  mobileBtn?.focus({ preventScroll: true })
}
async function onProjectCreateClosed(): Promise<void> {
  if (!createProjectOpen.value) return
  const openedFromDrawer = createProjectOpenedFromDrawer
  createProjectOpenedFromDrawer = false
  createProjectOpen.value = false
  await nextTick()
  if (!createProjectOpen.value) {
    restoreProjectTriggerFocus(openedFromDrawer)
  }
}
function onProjectCreated(project: Project): void {
  createProjectOpenedFromDrawer = false
  createProjectOpen.value = false
  void selectProject(project.id)
}
async function onProjectDeleteClosed(): Promise<void> {
  closeProjectDelete()
  await nextTick()
  // The deleted row's action opener no longer exists. Preserve the primitive's
  // normal return focus when it does; otherwise return to the stable selector.
  if (document.activeElement === document.body) projectSwitcher.value?.focusTrigger()
}

function applyTheme(): void {
  if (typeof document === 'undefined') return
  document.documentElement.classList.toggle('dark', theme.value === 'dark')
  document.documentElement.dataset.theme = theme.value
  document.documentElement.style.colorScheme = theme.value
}

function toggleTheme(): void {
  theme.value = theme.value === 'dark' ? 'light' : 'dark'
  applyTheme()
  try {
    localStorage.setItem('cs:theme', theme.value)
  } catch {
    /* localStorage may be disabled — that's fine. */
  }
}

function onDrawerKeydown(event: KeyboardEvent): void {
  // Nested menus consume Escape before window; management dialogs register
  // their window listener after the shell, so retain their canonical target.
  if (event.key === 'Escape' && !event.defaultPrevented && drawerOpen.value
    && !renameProjectTarget.value && !deleteProjectTarget.value && !createProjectOpen.value) closeDrawer()
}

onMounted(() => {
  try {
    const stored = localStorage.getItem('cs:theme')
    if (stored === 'dark' || stored === 'light') theme.value = stored
  } catch {
    /* ignore */
  }
  applyTheme()
  window.addEventListener('keydown', onDrawerKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onDrawerKeydown)
})

function closeDrawer(): void {
  drawerOpen.value = false
}

function dismissToast(id: number): void {
  toasts.dismiss(id)
}

const isAuthErrorRoute = computed(() => route.name === 'auth-error')
const logoutError = ref('')
async function signOut(): Promise<void> {
  try {
    await auth.logout()
    window.location.assign('/sign-in')
  } catch {
    logoutError.value = 'Could not sign out. Try again.'
  }
}
</script>

<template>
  <SignInView v-if="auth.mode === 'server' && (!auth.hasActiveSession || route.name === 'sign-in')" />
  <div
    v-else
    class="flex min-h-screen flex-col bg-bg-app text-fg-default md:flex-row"
  >
    <a
      href="#cs-main"
      class="sr-only z-toast rounded-sm bg-accent px-3 py-2 text-sm font-medium text-fg-on-accent focus:not-sr-only focus:fixed focus:left-3 focus:top-3"
    >
      Skip to content
    </a>

    <!-- Mobile top bar -->
    <div class="sticky top-0 z-sticky flex h-14 items-center justify-between gap-3 border-b border-sb-border bg-sb-bg px-3 md:hidden">
      <RouterLink
        to="/"
        class="focus-ring-sb flex min-w-0 items-center gap-2.5 rounded-md px-1 py-1 transition-colors duration-fast hover:bg-sb-hover"
        aria-label="StackOS overview and projects"
        @click="closeDrawer"
      >
        <img
          src="/favicon.png"
          alt=""
          class="brand-mark h-8 w-8 shrink-0"
          aria-hidden="true"
        >
        <div class="min-w-0">
          <div class="truncate text-sm font-semibold leading-tight text-sb-strong">
            StackOS
          </div>
          <div class="truncate text-2xs leading-tight text-sb-muted">
            {{ currentProject?.name ?? 'Projects' }}
          </div>
        </div>
      </RouterLink>
      <div class="flex shrink-0 items-center gap-1.5">
        <RouterLink
          v-if="route.path !== '/'"
          to="/"
          class="focus-ring-sb inline-flex h-8 items-center rounded-sm px-2 text-xs font-medium text-sb-fg transition-colors duration-fast hover:bg-sb-hover hover:text-sb-strong"
          @click="closeDrawer"
        >
          Overview
        </RouterLink>
        <button
          ref="mobileNavTrigger"
          type="button"
          class="focus-ring-sb inline-flex h-9 w-9 items-center justify-center rounded-sm text-sb-fg transition-colors duration-fast hover:bg-sb-hover"
          :aria-expanded="drawerOpen"
          aria-controls="cs-sidebar"
          aria-label="Toggle navigation"
          @click="drawerOpen = !drawerOpen"
        >
          <UiIcon
            :name="drawerOpen ? 'close' : 'menu'"
            class="h-5 w-5"
            aria-hidden="true"
          />
        </button>
      </div>
    </div>

    <!-- Mobile drawer scrim -->
    <button
      v-if="drawerOpen"
      type="button"
      class="fixed inset-0 z-overlay bg-bg-overlay md:hidden"
      aria-label="Close navigation"
      tabindex="-1"
      @click="closeDrawer"
    />

    <!-- Sidebar -->
    <aside
      id="cs-sidebar"
      :class="[
        'bg-sb-bg md:sticky md:top-0 md:z-dropdown md:h-screen md:w-sidebar md:flex-shrink-0 md:translate-x-0 md:shadow-none',
        'fixed inset-y-0 left-0 z-overlay w-[280px] max-w-[85vw] transition-transform duration-base ease-standard md:static',
        drawerOpen ? 'translate-x-0 shadow-xl' : '-translate-x-full',
      ]"
      aria-label="Primary navigation"
    >
      <div class="flex h-full flex-col">
        <div class="hidden px-3 pb-2 pt-3 md:block">
          <RouterLink
            to="/"
            class="focus-ring-sb flex items-center gap-2.5 rounded-md px-1.5 py-1.5 transition-colors duration-fast hover:bg-sb-hover"
            aria-label="StackOS Local runtime home"
          >
            <img
              src="/favicon.png"
              alt=""
              class="brand-mark h-8 w-8 shrink-0"
              aria-hidden="true"
            >
            <div class="min-w-0">
              <div class="truncate text-sm font-semibold leading-tight text-sb-strong">
                StackOS
              </div>
              <div class="text-2xs leading-tight text-sb-muted">
                {{ auth.mode === 'server' ? 'Private workspace' : 'Local runtime' }}
              </div>
            </div>
          </RouterLink>
        </div>

        <div class="shrink-0 px-3 py-3 pt-4 md:pt-3">
          <ProjectSwitcher
            ref="projectSwitcher"
            :items="projectItems"
            :selected-project="currentProject"
            :loading="projectManagementLoading"
            :management-pending="projectManagementPending"
            :management-open="Boolean(renameProjectTarget || deleteProjectTarget || createProjectOpen)"
            :order-ready="projectOrderReady"
            :error="projectManagementError"
            :allow-manage="auth.mode !== 'server'"
            :allow-create="auth.mode === 'server'"
            @select="selectProject"
            @opened="loadProjectCatalog"
            @create="openCreateProject"
            @move="moveProject"
            @rename="requestProjectRename"
            @delete="requestProjectDelete"
          />
        </div>

        <ProjectCreateDialog
          v-if="auth.mode === 'server' && createProjectOpen"
          @close="onProjectCreateClosed"
          @created="onProjectCreated"
        />
        <ProjectRenameDialog
          v-if="auth.mode !== 'server' && renameProjectTarget"
          :key="renameProjectTarget.id"
          :project="renameProjectTarget"
          @close="closeProjectRename"
        />
        <ProjectDeleteDialog
          v-if="auth.mode !== 'server' && deleteProjectTarget"
          :key="deleteProjectTarget.id"
          :project="deleteProjectTarget"
          :finish="finishProjectDeletion"
          :view-work="viewProjectWork"
          @close="onProjectDeleteClosed"
        />

        <nav
          aria-label="Project navigation"
          class="scrollbar-dark min-h-0 flex-1 overflow-y-auto px-3 pb-3 pt-1"
        >
          <p
            v-if="projectNavSections.length === 0"
            class="rounded-md border border-dashed border-sb-border px-3 py-3 text-sm text-sb-muted"
          >
            Connect your first project to see its navigation here.
          </p>
          <PluginNavRenderer
            v-else
            :sections="projectNavSections"
            @click.capture="closeDrawer"
          />
        </nav>

        <nav
          v-if="auth.mode !== 'server'"
          aria-label="App navigation"
          class="shrink-0 border-t border-sb-border px-3 pb-2 pt-3"
        >
          <p class="mb-1 px-3 text-2xs font-semibold uppercase tracking-wider text-sb-muted">
            App
          </p>
          <RouterLink
            to="/"
            class="focus-ring-sb flex items-center gap-2 rounded-md px-3 py-2 text-sm transition-colors duration-fast hover:bg-sb-hover hover:text-sb-strong"
            :class="route.path === '/' ? 'bg-sb-active text-sb-strong' : 'text-sb-fg'"
            @click="closeDrawer"
          >
            <UiIcon
              name="home"
              class="h-4 w-4"
              aria-hidden="true"
            />
            <span>Overview</span>
          </RouterLink>
          <RouterLink
            to="/accounts"
            class="focus-ring-sb flex items-center gap-2 rounded-md px-3 py-2 text-sm transition-colors duration-fast hover:bg-sb-hover hover:text-sb-strong"
            :class="route.path === '/accounts' ? 'bg-sb-active text-sb-strong' : 'text-sb-fg'"
            @click="closeDrawer"
          >
            <UiIcon
              name="key"
              class="h-4 w-4"
              aria-hidden="true"
            />
            <span>Accounts</span>
          </RouterLink>
          <RouterLink
            to="/setup"
            class="focus-ring-sb flex items-center gap-2 rounded-md px-3 py-2 text-sm transition-colors duration-fast hover:bg-sb-hover hover:text-sb-strong"
            :class="route.path === '/setup' ? 'bg-sb-active text-sb-strong' : 'text-sb-fg'"
            @click="closeDrawer"
          >
            <UiIcon
              name="database"
              class="h-4 w-4"
              aria-hidden="true"
            />
            <span>Backups</span>
          </RouterLink>
          <RouterLink
            to="/patterns"
            class="focus-ring-sb flex items-center gap-2 rounded-md px-3 py-2 text-sm transition-colors duration-fast hover:bg-sb-hover hover:text-sb-strong"
            :class="route.path.startsWith('/patterns') ? 'bg-sb-active text-sb-strong' : 'text-sb-fg'"
            @click="closeDrawer"
          >
            <UiIcon
              name="light-bulb"
              class="h-4 w-4"
              aria-hidden="true"
            />
            <span>Patterns</span>
          </RouterLink>
        </nav>

        <div
          v-if="auth.mode === 'server'"
          class="border-t border-sb-border px-4 py-3"
        >
          <UiButton
            variant="secondary"
            @click="signOut"
          >
            Sign out
          </UiButton>
          <p
            v-if="logoutError"
            class="mt-2 text-xs text-sb-fg"
            role="alert"
          >
            {{ logoutError }}
          </p>
        </div>

        <div class="flex shrink-0 items-center justify-between gap-2 border-t border-sb-border px-4 py-3">
          <span class="text-2xs text-sb-muted">{{ theme === 'dark' ? 'Dark' : 'Light' }} theme</span>
          <button
            type="button"
            class="focus-ring-sb inline-flex h-7 w-7 items-center justify-center rounded-sm text-sb-fg transition-colors duration-fast hover:bg-sb-hover hover:text-sb-strong"
            :aria-pressed="theme === 'dark'"
            :aria-label="theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'"
            @click="toggleTheme"
          >
            <UiIcon
              :name="theme === 'dark' ? 'sun' : 'moon'"
              class="h-4 w-4"
              aria-hidden="true"
            />
          </button>
        </div>
      </div>
    </aside>

    <main
      id="cs-main"
      class="relative min-w-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6 lg:px-8 lg:py-6"
    >
      <ul
        v-if="toastItems.length > 0"
        class="focus-ring pointer-events-auto fixed inset-x-4 top-3 z-toast mx-auto flex max-h-[calc(100dvh-1.5rem)] w-80 max-w-[calc(100vw-2rem)] flex-col gap-2 overflow-y-auto overscroll-contain rounded-lg sm:left-auto sm:right-4 sm:mx-0"
        aria-label="Notifications"
        tabindex="0"
      >
        <li
          v-for="t in toastItems"
          :key="t.id"
          class="toast-enter shrink-0"
        >
          <UiToast
            :tone="t.kind === 'error' ? 'danger' : t.kind"
            :title="t.title"
            :description="t.detail"
            :action-label="t.actionLabel"
            @action="t.onAction?.()"
            @dismiss="dismissToast(t.id)"
          />
        </li>
      </ul>

      <div
        v-if="!auth.hasActiveSession && !isAuthErrorRoute"
        class="mb-4 flex items-center gap-2.5 rounded-lg border border-warning-border bg-warning-subtle p-3 text-sm text-warning-fg"
        role="alert"
      >
        <UiIcon
          name="loader"
          class="h-4 w-4 shrink-0 animate-spin"
          aria-hidden="true"
        />
        Authenticating with the daemon…
      </div>

      <RouterView :key="routeViewKey" />
    </main>

    <DesktopUpdatePrompt v-if="auth.mode !== 'server'" />
  </div>
</template>

<style scoped>
.toast-enter {
  animation: toast-slide-in var(--duration-base) var(--easing-enter);
}

@keyframes toast-slide-in {
  from {
    opacity: 0;
    transform: translateY(-4px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}
</style>
