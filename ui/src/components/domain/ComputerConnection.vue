<script setup lang="ts">
import { computed, ref } from 'vue'
import { UiButton, UiCallout, UiCard, UiSectionHeader } from '@/components/ui'
import { useConnectedComputers, type ConnectedComputersState } from '@/composables/useConnectedComputers'
import { useProjectScopedLoader } from '@/composables/useProjectScopedLoader'

const props = defineProps<{
  projectId: number
  state?: ConnectedComputersState
}>()
const setup = ref(false)
const ownState = props.state
  ? null
  : useConnectedComputers({
      projectId: computed(() => props.projectId),
      fallbackError: 'Computer status unavailable.',
    })
const activeState = computed(() => props.state ?? ownState!)
const items = computed(() => activeState.value.computers.value)
const error = computed(() => activeState.value.error.value ?? '')
const loading = computed(() => activeState.value.loading.value)

function load(): Promise<void> {
  return activeState.value.refresh()
}

if (ownState) {
  useProjectScopedLoader({
    projectId: computed(() => props.projectId),
    load: () => ownState.refresh(),
    onScopeExit: () => ownState.reset(),
  })
}
</script>

<template>
  <UiCard
    section
    aria-label="Local computer"
  >
    <UiSectionHeader
      title="Local computer"
      description="Browse this project here. Native agents run on your connected computer."
    >
      <template #actions>
        <UiButton
          size="sm"
          @click="setup = !setup"
        >
          Connect computer
        </UiButton>
        <UiButton
          size="sm"
          variant="ghost"
          :loading="loading"
          @click="load"
        >
          Refresh
        </UiButton>
      </template>
    </UiSectionHeader>
    <UiCallout
      v-if="error"
      tone="warning"
      class="mt-3"
    >
      {{ error }}
    </UiCallout>
    <p
      v-else
      class="mt-3 text-sm text-fg-muted"
    >
      {{ items.some(item => item.status === 'authorized') ? 'Computer authorized. Local runtime and agent readiness are checked before work starts.' : 'No authorized computer. Connect one to run native agents.' }}
    </p>
    <div
      v-if="setup"
      class="mt-3 space-y-2 text-sm"
    >
      <p>On this computer, select its private runtime environment file for this server, then sign in and choose an existing project folder in your terminal:</p>
      <pre class="overflow-x-auto rounded border border-subtle bg-sunken p-3 text-xs">export STACKOS_ENV_FILE=/path/to/runtime.env
stackos login
stackos connect --project-id {{ projectId }} --folder /path/to/existing/project</pre>
      <p>Keep that environment selected for CLI and MCP. Start the connected app or runtime, then refresh. Expired sign-in, revoked authorization and changed folders require explicit repair.</p>
    </div>
  </UiCard>
</template>
