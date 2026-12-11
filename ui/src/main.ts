// App entrypoint.
//
// Boots the auth store before mounting so the SPA always has a token in
// memory by the time the first view is rendered. If the bootstrap fails
// we redirect to /auth-error which lets the user retry without dropping
// into a confusing 401 cascade.

import { createApp } from 'vue'
import { createPinia } from 'pinia'

import App from './App.vue'
import router from './router'

import './design/colors_and_type.css'
import './style.css'
import { ApiError } from '@/lib/client'
import { parseCatalogueWorkQuery } from '@/lib/task-tracker/catalogueQuery'
import { authDestination, registerAuthStoreWithClient, useAuthStore } from '@/stores/auth'
import { useToastsStore } from '@/stores/toasts'
import { useProjectsStore } from '@/stores/projects'

async function start(): Promise<void> {
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  registerAuthStoreWithClient(auth)
  await auth.bootstrap()
  if (auth.clientMode === 'desktop-catalogue') {
    const { default: CatalogueRoot } = await import('./CatalogueRoot.vue')
    const { default: SchedulesTab } = await import('./views/project-detail/SchedulesTab.vue')
    // Use the existing page as a route component, retaining its leave guards
    // without mounting standalone project chrome and its unadmitted readers.
    router.removeRoute('project-detail-schedules')
    router.addRoute({ path: '/projects/:id/schedules', name: 'project-detail-schedules', component: SchedulesTab })
    const projects = useProjectsStore(pinia)
    router.beforeEach(to => {
      if (to.path === '/' && !Object.keys(to.query).length && !to.hash) return true
      const match = /^\/projects\/([1-9]\d*)\/(tasks|schedules)$/.exec(to.path)
      return auth.hasActiveSession && match && Number.isSafeInteger(Number(match[1]))
        && projects.catalogueLoaded && projects.getById(Number(match[1]))
        && (match[2] === 'tasks'
          ? parseCatalogueWorkQuery(to.query, to.hash) !== null
          : Object.keys(to.query).length === 0 && !to.hash)
        ? true : '/'
    })
    const app = createApp(CatalogueRoot).use(pinia).use(router)
    await router.replace('/')
    await router.isReady()
    app.mount('#app')
    return
  }
  const app = createApp(App)
  app.use(pinia)
  router.beforeEach((to) => {
    if (auth.mode === 'server' && !auth.hasActiveSession && to.name !== 'sign-in') return { path: '/sign-in', query: { returnTo: authDestination(to.fullPath) } }
    if (auth.hasActiveSession && to.name === 'sign-in' && to.query.auth !== 'callback' && !to.query.flow) return authDestination(to.query.returnTo)
  })
  app.use(router)
  await router.isReady()

  const shouldResolveProjectRoute =
    router.currentRoute.value.path === '/' || router.currentRoute.value.path === '/projects'
  let projects: ReturnType<typeof useProjectsStore> | null = null
  if (auth.ready && router.currentRoute.value.name !== 'sign-in') {
    projects = useProjectsStore()
    const refresh = projects.refresh()
    if (shouldResolveProjectRoute) await refresh
    else void refresh
  }

  const toasts = useToastsStore()
  app.config.errorHandler = (err: unknown) => {
    if (err instanceof ApiError) {
      if (err.status === 401) {
        if (auth.mode !== 'server') { auth.expire(); void router.replace('/auth-error') }
      } else {
        toasts.error('Request failed', err.message)
      }
    } else if (err instanceof Error) {
      toasts.error('Unexpected error', err.message)
    }
  }

  if (!auth.ready && auth.mode !== 'server' && router.currentRoute.value.name !== 'auth-error') {
    await router.replace('/auth-error')
  }

  app.mount('#app')
}

void start()
