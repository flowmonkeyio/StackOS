import { computed, nextTick, onBeforeUnmount, onBeforeUpdate, onMounted, ref } from 'vue'
import { storeToRefs } from 'pinia'
import { isNavigationFailure, useRoute, useRouter, type RouteLocationNormalized } from 'vue-router'

import {
  projectNavSections as buildProjectNavSections,
  type StackOsNavSection,
} from '@/lib/stackos/nav'
import {
  projectIdFromRoute,
  projectSwitchDestination,
} from '@/lib/stackos/projectNavigation'
import { useStackOsCatalogStore } from '@/stores/plugins'
import { useProjectsStore, type Project } from '@/stores/projects'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'

export function useProjectNavigation() {
  const route = useRoute()
  const router = useRouter()
  const projects = useProjectsStore()
  const catalog = useStackOsCatalogStore()
  const { items: projectItems, activeProject } = storeToRefs(projects)
  const { enabledPlugins, pluginProjectId } = storeToRefs(catalog)
  let selectionIntent = 0
  const renameTargetId = ref<number | null>(null)
  const deleteTarget = ref<Project | null>(null)
  const renameProjectTarget = computed(() => renameTargetId.value === null ? null : projects.getById(renameTargetId.value))
  // Keep exact identity through uncertain cleanup and navigation failure, even
  // after a catalog read removes the row. Shared metadata supplies current names.
  const deleteProjectTarget = computed(() => deleteTarget.value === null ? null
    : projects.getById(deleteTarget.value.id) ?? deleteTarget.value)
  function requestProjectRename(id: number): void {
    if (projects.getById(id)) renameTargetId.value = id
  }
  function requestProjectDelete(id: number): void {
    const project = projects.getById(id)
    if (project) deleteTarget.value = { ...project }
  }
  function closeProjectRename(): void { renameTargetId.value = null }
  function closeProjectDelete(): void { deleteTarget.value = null }

  const { routeProjectId, isProjectRoute, scopeKey: routeViewKey } =
    useProjectRouteScope(route)
  const navigationProjectId = computed(() => {
    if (route.name === 'auth-error') return null
    const id = isProjectRoute.value ? routeProjectId.value : activeProject.value?.id ?? null
    return id !== null && projects.isProjectDeleted(id) ? null : id
  })
  const currentProject = computed(() => {
    if (isProjectRoute.value) {
      return routeProjectId.value === null ? null : projects.getById(routeProjectId.value)
    }
    return activeProject.value
  })
  const projectNavSections = computed<StackOsNavSection[]>(() => {
    const projectId = navigationProjectId.value
    if (projectId === null) return []
    const scopedPlugins =
      pluginProjectId.value === projectId ? enabledPlugins.value : []
    return buildProjectNavSections(projectId, scopedPlugins)
  })
  // The desktop disclosure survives navigation and resizing. Project pages
  // has its own disclosure and asks for the same inventory only on demand.
  const desktop = ref(window.innerWidth > 940)
  const desktopExpanded = ref(true)
  const pluginsExpanded = computed(() => desktop.value && desktopExpanded.value)
  const pluginRead = ref<{ id: number } | null>(null)
  const requestedScope = ref<number | null>(null)
  const pluginError = computed(() => navigationProjectId.value !== null
    && requestedScope.value === navigationProjectId.value ? catalog.pluginError : null)
  const pluginsPending = computed(() => navigationProjectId.value !== null &&
    (pluginRead.value?.id === navigationProjectId.value || catalog.loading))

  async function refreshNavigationCatalog(projectId: number, retry = false): Promise<boolean> {
    requestedScope.value = projectId
    if (!retry && pluginProjectId.value === projectId) return true
    pluginRead.value = { id: projectId }
    const pending = pluginRead.value
    try {
      // Let the committed destination begin its own discovery first.
      await nextTick()
      if (pending !== pluginRead.value || projectId !== navigationProjectId.value) return false
      if (!retry && pluginProjectId.value === projectId) return true
      return await catalog.refreshPlugins(projectId, { silent: true })
    } finally {
      if (pluginRead.value === pending) pluginRead.value = null
    }
  }
  function loadPluginLinks(retry = false) {
    const projectId = navigationProjectId.value
    if (projectId !== null) void refreshNavigationCatalog(projectId, retry)
  }
  function requestPluginLinks(expanded: boolean, retry = false) {
    desktopExpanded.value = expanded
    if (pluginsExpanded.value) loadPluginLinks(retry)
  }

  let synchronizedProject: number | null = null
  function synchronizeCatalog(projectId: number | null) {
    synchronizedProject = projectId
    catalog.retainPluginProject(projectId)
    if (requestedScope.value !== projectId) {
      requestedScope.value = null
      pluginRead.value = null
    }
    if (pluginsExpanded.value && projectId !== null) return refreshNavigationCatalog(projectId)
  }

  function synchronizeSuccessfulRoute(to: RouteLocationNormalized): void {
    const projectId = projectIdFromRoute(to)
    if (projectId !== null && !projects.isProjectDeleted(projectId)) {
      projects.setActiveProjectId(projectId)
      if (projects.loading || projects.nextCursor !== null) void projects.ensureProject(projectId)
    }
    void synchronizeCatalog(navigationProjectId.value)
  }

  function resizeNavigation() {
    const visible = window.innerWidth > 940
    if (visible === desktop.value) return
    desktop.value = visible
    if (pluginsExpanded.value) loadPluginLinks()
  }
  onMounted(() => {
    synchronizeSuccessfulRoute(route)
    window.addEventListener('resize', resizeNavigation)
  })
  onBeforeUpdate(() => {
    // A direct global page can mount before the project list picks a fallback.
    if (navigationProjectId.value !== synchronizedProject) void synchronizeCatalog(navigationProjectId.value)
  })
  // Observe native entry points before component leave guards can await.
  // A global beforeEach hook runs after those guards and misses that interval.
  // Delegate unchanged so Vue Router still owns guards, cancellation and history.
  const originalPush = router.push
  const originalReplace = router.replace
  const pushWithIntent: typeof router.push = (to) => {
    selectionIntent++
    return originalPush.call(router, to)
  }
  const replaceWithIntent: typeof router.replace = (to) => {
    selectionIntent++
    return originalReplace.call(router, to)
  }
  router.push = pushWithIntent
  router.replace = replaceWithIntent
  const removeHistoryIntent = router.options.history.listen(() => {
    if (router.listening) selectionIntent++
  })
  const removeAfterEach = router.afterEach((to, _from, failure) => {
    if (!failure) synchronizeSuccessfulRoute(to)
  })
  // Resolve after the existing asynchronous leave/update guards, before the
  // router commits. Suppressing store synchronization after commit is too late.
  const removeBeforeResolve = router.beforeResolve((to) => {
    const projectId = projectIdFromRoute(to)
    return projectId === null || !projects.isProjectDeleted(projectId)
  })
  onBeforeUnmount(() => {
    selectionIntent++
    pluginRead.value = null
    window.removeEventListener('resize', resizeNavigation)
    removeHistoryIntent()
    if (router.push === pushWithIntent) router.push = originalPush
    if (router.replace === replaceWithIntent) router.replace = originalReplace
    removeBeforeResolve()
    removeAfterEach()
  })

  async function selectProject(projectId: number): Promise<boolean> {
    if (projects.isProjectDeleted(projectId)) return false
    const destination = projectSwitchDestination(route, projectId)
    if (destination) {
      try {
        const failure = await router.push(destination)
        return !isNavigationFailure(failure)
      } catch {
        return false
      }
    }

    selectionIntent++
    projects.setActiveProjectId(projectId)
    await synchronizeCatalog(projectId)
    return true
  }

  async function finishProjectDeletion(projectId: number): Promise<boolean> {
    if (!projects.isProjectDeleted(projectId)) return false
    // Inspect the current route/selection after cleanup: a later user choice
    // must survive a delayed deletion response.
    if (routeProjectId.value !== projectId && projects.activeProjectId !== projectId) return true
    const intent = selectionIntent
    const fromPath = route.fullPath
    const fromSelection = projects.activeProjectId
    const loaded = projects.catalogComplete || await projects.loadAll()
    if (selectionIntent !== intent || route.fullPath !== fromPath || projects.activeProjectId !== fromSelection) {
      // A newer choice owns navigation, including one still waiting on a
      // leave guard. Keep retry available if its destination has not committed.
      const currentId = routeProjectId.value
      return currentId === null || !projects.isProjectDeleted(currentId)
    }
    if (!loaded) return false
    const survivor = projects.items.find((project) => project.is_active && !project.cleanup_json)
      ?? projects.items.find((project) => !project.cleanup_json)
    if (survivor) return selectProject(survivor.id)
    try {
      const navigating = router.push('/')
      const overviewIntent = selectionIntent
      const failure = await navigating
      if (isNavigationFailure(failure) && route.path !== '/') return false
      if (selectionIntent === overviewIntent) projects.setActiveProjectId(null)
      return true
    } catch { return false }
  }

  async function viewProjectWork(projectId: number): Promise<boolean> {
    try {
      const failure = await router.push({ path: `/projects/${projectId}/tasks` })
      return !isNavigationFailure(failure) || route.path === `/projects/${projectId}/tasks`
    } catch { return false }
  }

  return {
    desktopRail: desktop,
    projectItems,
    navigationProjectId,
    currentProject,
    projectNavSections,
    pluginsExpanded,
    pluginsPending,
    pluginError,
    requestPluginLinks,
    loadPluginLinks,
    routeViewKey,
    selectProject,
    projectManagementLoading: computed(() => projects.loading),
    projectManagementPending: computed(() => projects.managementPending),
    projectOrderReady: computed(() => projects.catalogComplete),
    projectManagementError: computed(() => projects.error),
    loadProjectCatalog: projects.loadAll,
    moveProject: projects.moveProject,
    renameProjectTarget,
    deleteProjectTarget,
    requestProjectRename,
    requestProjectDelete,
    closeProjectRename,
    closeProjectDelete,
    finishProjectDeletion,
    viewProjectWork,
  }
}
