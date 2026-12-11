<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { storeToRefs } from 'pinia'
import { RouterView, useRoute, useRouter } from 'vue-router'
import { useProjectNavigation } from '@/composables/useProjectNavigation'
import { useRunAbort } from '@/composables/useRunAbort'
import { UiButton, UiFormField, UiInput, UiToast } from '@/components/ui'
import { parseCatalogueWorkQuery } from '@/lib/task-tracker/catalogueQuery'
import { useAuthStore } from '@/stores/auth'
import { useProjectsStore } from '@/stores/projects'
import { useSchedulesStore } from '@/stores/schedules'
import { useToastsStore } from '@/stores/toasts'

const auth = useAuthStore()
const projects = useProjectsStore()
const toasts = useToastsStore()
const { items: toastItems } = storeToRefs(toasts)
const route = useRoute()
const router = useRouter()
const navigation = useProjectNavigation()
const schedules = useSchedulesStore()
const runAbort = useRunAbort()
const hasActiveSession = computed(
  () => auth.state.kind === 'ready' || auth.state.kind === 'renewing',
)
const isAuthorityLossError = computed(
  () => projects.errorStatus !== null && [401, 403, 404].includes(projects.errorStatus),
)
const selectedProject = computed(() => {
  const match = /^\/projects\/([1-9]\d*)\/(tasks|schedules)$/.exec(route.path)
  return hasActiveSession.value && !busy.value && projects.catalogueLoaded && !isAuthorityLossError.value
    && match && Number.isSafeInteger(Number(match[1]))
    && (match[2] === 'tasks'
      ? parseCatalogueWorkQuery(route.query, route.hash) !== null
      : Object.keys(route.query).length === 0 && !route.hash)
    ? projects.getById(Number(match[1])) : null
})
const email = ref('')
const password = ref('')
const busy = ref(false)
const error = ref('')
function currentCatalogueIdentity(): string {
  return JSON.stringify([auth.environmentId, auth.userId, auth.csrfToken, hasActiveSession.value])
}
let catalogueIdentity = currentCatalogueIdentity()
const retireIdentity = auth.$subscribe(() => {
  const current = currentCatalogueIdentity()
  if (current === catalogueIdentity) return
  catalogueIdentity = current
  projects.clearCatalogue()
  schedules.reset()
  runAbort.reset()
  void router.replace('/')
}, { flush: 'sync' })
onBeforeUnmount(() => { retireIdentity(); schedules.reset(); runAbort.reset() })

async function reconnect(): Promise<void> {
  await router.replace('/')
  projects.clearCatalogue()
  await router.replace('/')
  await auth.bootstrap()
  if (auth.ready) await projects.readCataloguePage()
}
async function signIn(): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = ''
  projects.clearCatalogue()
  await router.replace('/')
  try {
    await auth.submit('login', { email: email.value, password: password.value })
    await reconnect()
  } catch {
    error.value = 'Sign-in could not be completed. Check your verified account and try again.'
  } finally {
    password.value = ''
    busy.value = false
  }
}
async function signOut(): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = ''
  projects.clearCatalogue()
  try { await auth.logout() }
  catch { error.value = 'Sign-out was not confirmed. Check the server connection and try again.' }
  finally { busy.value = false }
}
async function openAccount(flow: 'register' | 'recover'): Promise<void> {
  if (busy.value) return
  error.value = ''
  const open =
    typeof window !== 'undefined'
      ? (window as { stackosDesktop?: { openAccount?: (target: 'register' | 'recover') => Promise<void> } }).stackosDesktop?.openAccount
      : undefined
  if (typeof open !== 'function') {
    error.value = 'Could not open your browser. Open StackOS in your browser to continue.'
    return
  }
  try {
    await open(flow)
  } catch {
    error.value = 'Could not open your browser. Open StackOS in your browser to continue.'
  }
}
function dismissToast(id: number): void {
  toasts.dismiss(id)
}
onMounted(() => { if (auth.ready) void projects.readCataloguePage() })
</script>

<template>
  <main
    class="mx-auto min-h-screen space-y-5 bg-bg-app px-5 py-8 text-fg-default"
    :class="selectedProject ? 'max-w-none' : 'max-w-3xl'"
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
        class="shrink-0"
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
    <header class="flex flex-wrap items-center justify-between gap-3">
      <h1 class="t-h1">
        {{ selectedProject ? selectedProject.name : 'StackOS projects' }}
      </h1>
      <UiButton
        v-if="auth.csrfToken"
        :disabled="busy"
        @click="signOut"
      >
        Sign out
      </UiButton>
    </header>
    <p
      v-if="error"
      role="alert"
      class="text-danger-fg"
    >
      {{ error }}
    </p>
    <section
      v-if="auth.state.kind === 'error'"
      class="space-y-3"
      aria-label="Connection unavailable"
    >
      <p role="alert">
        The selected server is temporarily unavailable. Try again to reconnect.
      </p>
      <UiButton
        :disabled="busy"
        @click="reconnect"
      >
        Retry connection
      </UiButton>
    </section>
    <form
      v-else-if="!hasActiveSession"
      class="mx-auto max-w-sm space-y-4 rounded-lg border border-default bg-bg-surface p-5"
      @submit.prevent="signIn"
    >
      <h2 class="t-h3">
        Sign in
      </h2>
      <p class="text-fg-muted">
        Sign in to see your server projects.
      </p>
      <UiFormField
        label="Email"
        input-id="catalogue-email"
      >
        <UiInput
          id="catalogue-email"
          v-model="email"
          type="email"
          autocomplete="username"
          required
          :disabled="busy"
        />
      </UiFormField>
      <UiFormField
        label="Password"
        input-id="catalogue-password"
      >
        <template #label-actions>
          <UiButton
            variant="link"
            size="sm"
            :disabled="busy"
            @click="openAccount('recover')"
          >
            Forgot password?
          </UiButton>
        </template>
        <UiInput
          id="catalogue-password"
          v-model="password"
          type="password"
          autocomplete="current-password"
          required
          :disabled="busy"
        />
      </UiFormField>
      <UiButton
        type="submit"
        variant="primary"
        :loading="busy"
      >
        Sign in
      </UiButton>
      <p class="text-sm text-fg-muted">
        New to StackOS?
        <UiButton
          variant="link"
          size="sm"
          :disabled="busy"
          @click="openAccount('register')"
        >
          Create an account
        </UiButton>
      </p>
    </form>
    <section
      v-else-if="selectedProject"
      aria-label="Project work"
    >
      <div
        v-if="projects.error && !isAuthorityLossError"
        role="alert"
        class="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-warning-border bg-bg-surface px-4 py-3 text-sm"
      >
        <span>Could not refresh projects. Showing retained project view.</span>
        <UiButton
          size="sm"
          :disabled="projects.loading || busy"
          @click="projects.readCataloguePage()"
        >
          Retry
        </UiButton>
      </div>
      <UiButton @click="router.push('/')">
        Return to projects
      </UiButton>
      <nav
        aria-label="Project navigation"
        class="my-4 flex gap-2"
      >
        <UiButton @click="router.push(`/projects/${selectedProject.id}/tasks`)">
          Work
        </UiButton>
        <UiButton @click="router.push(`/projects/${selectedProject.id}/schedules`)">
          Automations
        </UiButton>
      </nav>
      <RouterView
        v-slot="{ Component }"
      >
        <component
          :is="Component"
          :key="`${auth.environmentId}:${auth.userId}:${selectedProject.id}`"
          catalogue-mode
        />
      </RouterView>
    </section>
    <section
      v-else
      class="space-y-3"
      aria-label="Your projects"
    >
      <div class="flex items-center justify-between gap-3">
        <h2 class="t-h3">
          Your projects
        </h2>
        <UiButton
          :disabled="projects.loading || busy"
          @click="projects.readCataloguePage()"
        >
          Refresh
        </UiButton>
      </div>
      <p
        v-if="projects.loading"
        role="status"
      >
        Loading projects…
      </p>
      <div
        v-if="projects.error"
        role="alert"
        class="flex flex-wrap items-center justify-between gap-3"
      >
        <p>
          Could not load projects. Try refreshing the list.
        </p>
        <UiButton
          v-if="projects.items.length && !isAuthorityLossError"
          size="sm"
          :disabled="projects.loading || busy"
          @click="projects.readCataloguePage()"
        >
          Retry
        </UiButton>
      </div>
      <p
        v-else-if="projects.catalogueLoaded && !projects.loading && !projects.items.length"
        class="text-fg-muted"
      >
        No projects yet.
      </p>
      <ul
        v-if="!isAuthorityLossError && projects.items.length"
        class="divide-y divide-border-subtle rounded-lg border border-default bg-bg-surface"
        aria-label="Project list"
      >
        <li
          v-for="project in projects.items"
          :key="project.id"
          class="px-4 py-3"
        >
          <UiButton
            :disabled="busy"
            @click="navigation.selectProject(project.id)"
          >
            {{ project.name }}
          </UiButton>
          <span
            v-if="!project.is_active"
            class="ml-2 text-fg-muted"
          >Inactive</span>
        </li>
      </ul>
      <UiButton
        v-if="projects.nextCursor !== null && !isAuthorityLossError"
        :disabled="projects.loading || busy"
        @click="projects.readCataloguePage(true)"
      >
        Load more
      </UiButton>
    </section>
  </main>
</template>
