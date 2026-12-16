<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'

import { UiButton, UiPageShell } from '@/components/ui'
import { useAuthStore } from '@/stores/auth'
import { useProjectsStore } from '@/stores/projects'

const router = useRouter()
const auth = useAuthStore()
const projects = useProjectsStore()
const pending = ref('')

// Service responses can contain internal details. Only expose the failed phase.
function recovery() {
  if (auth.ready && projects.error) {
    return {
      title: 'Could not load projects',
      message: 'The local service did not return the project list.',
      remedy: 'Retry to load your projects. If this continues, check the StackOS desktop app.',
    }
  }
  if (auth.state.kind === 'error' && auth.state.status !== 401) {
    return {
      title: 'Local service unavailable',
      message: 'StackOS can’t reach the service on this device.',
      remedy: 'Open the StackOS desktop app, check the local service, then retry.',
    }
  }
  return {
    title: 'Console disconnected',
    message: 'This window lost access to the local service.',
    remedy: 'Retry or reopen this window from StackOS.',
  }
}

const problem = ref(recovery())

async function retry(): Promise<void> {
  if (pending.value) return
  pending.value = 'Connecting to the local service…'
  try {
    auth.clear()
    await auth.bootstrap()
    if (auth.ready) {
      pending.value = 'Loading projects…'
      await projects.refresh()
      if (!projects.error) {
        const target = router.options.history.state.returnTo
        const local = typeof target === 'string' && /^\/(?![\\/])/.test(target)
          ? router.resolve(target) : null
        await router.replace(local?.matched.length && local.name !== 'auth-error' ? local.fullPath : '/')
        return
      }
    }
    problem.value = recovery()
  } finally {
    pending.value = ''
  }
}
</script>

<template>
  <UiPageShell>
    <main class="console-launch">
      <div class="console-launch__panel">
        <img
          src="@/assets/stackos-icon.png"
          width="45"
          height="45"
          alt="StackOS"
        >
        <h1>
          {{ problem.title }}
        </h1>
        <div>
          <h2 class="t-h3">
            What happened
          </h2>
          <p role="alert">
            {{ problem.message }}
          </p>
        </div>
        <div>
          <h2 class="t-h3">
            What to do
          </h2>
          <p>{{ problem.remedy }}</p>
        </div>
        <div class="grid min-h-[3lh] grid-cols-[max-content_minmax(0,1fr)] items-center gap-3 sm:min-h-[2lh]">
          <UiButton
            icon-left="refresh"
            variant="primary"
            :loading="!!pending"
            @click="retry"
          >
            Retry
          </UiButton>
          <p role="status">
            {{ pending }}
          </p>
        </div>
      </div>
    </main>
  </UiPageShell>
</template>
