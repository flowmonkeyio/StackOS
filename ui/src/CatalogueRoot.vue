<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { UiButton, UiFormField, UiInput } from '@/components/ui'
import { useAuthStore } from '@/stores/auth'
import { useProjectsStore } from '@/stores/projects'

const auth = useAuthStore()
const projects = useProjectsStore()
const email = ref('')
const password = ref('')
const busy = ref(false)
const error = ref('')

async function reconnect(): Promise<void> {
  projects.clearCatalogue()
  await auth.bootstrap()
  if (auth.ready) await projects.readCataloguePage()
}
async function signIn(): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = ''
  projects.clearCatalogue()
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
onMounted(() => { if (auth.ready) void projects.readCataloguePage() })
</script>

<template>
  <main class="mx-auto min-h-screen max-w-3xl space-y-5 bg-bg-app px-5 py-8 text-fg-default">
    <header class="flex flex-wrap items-center justify-between gap-3">
      <h1 class="t-h1">
        StackOS projects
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
      v-else-if="!auth.ready"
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
        :disabled="busy"
      >
        {{ busy ? 'Signing in…' : 'Sign in' }}
      </UiButton>
    </form>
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
      <p
        v-if="projects.error"
        role="alert"
      >
        Could not load projects. Try refreshing the list.
      </p>
      <p
        v-else-if="projects.catalogueLoaded && !projects.loading && !projects.items.length"
        class="text-fg-muted"
      >
        No projects yet.
      </p>
      <ul
        v-if="!projects.error && projects.items.length"
        class="divide-y divide-border-subtle rounded-lg border border-default bg-bg-surface"
        aria-label="Project list"
      >
        <li
          v-for="project in projects.items"
          :key="project.id"
          class="px-4 py-3"
        >
          <span class="break-words font-medium">{{ project.name }}</span>
          <span
            v-if="!project.is_active"
            class="ml-2 text-fg-muted"
          >Inactive</span>
        </li>
      </ul>
      <UiButton
        v-if="projects.nextCursor !== null && !projects.error"
        :disabled="projects.loading || busy"
        @click="projects.readCataloguePage(true)"
      >
        Load more
      </UiButton>
    </section>
  </main>
</template>
