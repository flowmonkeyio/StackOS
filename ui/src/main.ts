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

import { ApiError } from '@/lib/client'
import { ensureCryptoRandomUUID } from '@/lib/uuid'
import { registerAuthStoreWithClient, useAuthStore } from '@/stores/auth'
import { useToastsStore } from '@/stores/toasts'
import { useProjectsStore } from '@/stores/projects'

ensureCryptoRandomUUID()

async function start(): Promise<void> {
  const app = createApp(App)
  const pinia = createPinia()
  app.use(pinia)
  app.use(router)

  const auth = useAuthStore()
  registerAuthStoreWithClient(auth)
  await Promise.all([auth.bootstrap(), router.isReady()])

  const projects = useProjectsStore()
  const shouldResolveProjectRoute =
    router.currentRoute.value.path === '/' || router.currentRoute.value.path === '/projects'
  if (auth.ready && router.currentRoute.value.name !== 'auth-error') {
    const phase = document.getElementById('startup-phase')
    if (phase) phase.textContent = 'Loading projects…'
    // Independent deep links can render while the navigation catalog loads.
    const refresh = projects.refresh()
    if (shouldResolveProjectRoute) await refresh
    else void refresh
  }

  function showRecovery() {
    const { name, fullPath } = router.currentRoute.value
    if (name === 'auth-error') return
    return router.replace({ name: 'auth-error', state: { returnTo: fullPath } })
  }

  const toasts = useToastsStore()
  app.config.errorHandler = (err: unknown) => {
    if (err instanceof ApiError) {
      if (err.status === 401) {
        auth.clear()
        void showRecovery()
      } else {
        toasts.error('Request failed', err.message)
      }
    } else if (err instanceof Error) {
      toasts.error('Unexpected error', err.message)
    }
  }

  if (!auth.ready || (shouldResolveProjectRoute && projects.error)) {
    await showRecovery()
  }

  app.mount('#app')
}

void start()
