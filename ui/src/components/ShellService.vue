<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { UiButton, UiConfirmDialog, UiLoadingState, UiSidePanel } from '@/components/ui'
import { isDesktopShell } from '@/lib/desktop'
import { GETTING_STARTED_URL } from '@/lib/externalLinks'
import { useHomeSystemStatus } from '@/views/home/useHomeSystemStatus'

const props = defineProps<{ mode: 'service' | 'help' }>()
const emit = defineEmits<{ close: []; service: [] }>()
const desktop = isDesktopShell()
const { health, statusLabel, systemFacts, systemBusy, loadHealth, runSystemAction } = useHomeSystemStatus()
const refreshing = ref(false)
const confirm = ref(false)
async function refresh() {
  if (refreshing.value) return
  refreshing.value = true
  try { await loadHealth() } finally { refreshing.value = false }
}
onMounted(() => { if (props.mode === 'service') void refresh() })
function openService() {
  emit('service')
  void refresh()
}
function repair() {
  confirm.value = false
  void runSystemAction('repair')
}
</script>

<template>
  <UiSidePanel
    :model-value="true"
    :title="mode === 'help' ? 'Help and shortcuts' : 'Local service'"
    :hide-close="!!systemBusy"
    @close="!systemBusy && emit('close')"
  >
    <div class="grid gap-5">
      <template v-if="mode === 'help'">
        <dl class="grid gap-4">
          <div><dt>Search StackOS</dt><dd>⌘ or Ctrl + K</dd></div>
          <div><dt>Switch theme</dt><dd>⌘ or Ctrl + Shift + L</dd></div>
          <div><dt>Show help</dt><dd>?</dd></div>
          <div><dt>Close the top dialog or menu</dt><dd>Esc</dd></div>
        </dl>
        <p>In project order, focus a row control and use Alt or Option with Up, Down, Home or End to move that project.</p>
        <UiButton
          icon-left="settings"
          @click="openService"
        >
          Local service
        </UiButton>
      </template>
      <template v-else>
        <UiLoadingState
          v-if="refreshing"
          label="Checking local service…"
          :inline="health.kind !== 'loading'"
        />
        <p
          v-if="health.kind === 'down'"
          role="alert"
        >
          Service unreachable. Check that StackOS is running and try again.
        </p>
        <dl
          v-else-if="health.kind === 'ok'"
          class="grid gap-4"
        >
          <div><dt>Service</dt><dd>{{ statusLabel }}</dd></div>
          <div
            v-for="fact in systemFacts"
            :key="fact.label"
          >
            <dt>{{ fact.label }}</dt><dd>{{ fact.value }}</dd>
          </div>
        </dl>
        <div class="flex flex-wrap gap-2">
          <UiButton
            :loading="refreshing"
            :disabled="!!systemBusy"
            icon-left="refresh"
            @click="refresh"
          >
            {{ health.kind === 'down' ? 'Try again' : 'Refresh' }}
          </UiButton>
          <template v-if="desktop">
            <UiButton
              :loading="systemBusy === 'restart'"
              :disabled="!!systemBusy || refreshing"
              @click="runSystemAction('restart')"
            >
              Restart
            </UiButton>
            <UiButton
              :loading="systemBusy === 'doctor'"
              :disabled="!!systemBusy || refreshing"
              @click="runSystemAction('doctor')"
            >
              Run doctor
            </UiButton>
            <UiButton
              :disabled="!!systemBusy || refreshing"
              :loading="systemBusy === 'repair'"
              @click="confirm = true"
            >
              Install or repair
            </UiButton>
          </template>
        </div>
        <p
          v-if="!desktop"
          class="text-fg-muted"
        >
          Service controls live in the StackOS desktop app.
        </p>
        <RouterLink
          v-if="!systemBusy"
          class="focus-ring text-fg-link"
          to="/#local-service"
        >Open service details on Overview</RouterLink>
      </template>
      <UiButton
        :href="GETTING_STARTED_URL"
        target="_blank"
        rel="noopener noreferrer"
        icon-right="external-link"
      >
        Getting started
      </UiButton>
    </div>
    <template #footer>
      <UiButton
        :disabled="!!systemBusy"
        @click="emit('close')"
      >
        Close
      </UiButton>
    </template>
  </UiSidePanel>
  <UiConfirmDialog
    v-model="confirm"
    title="Install or repair StackOS?"
    description="This reinstalls local StackOS assets and restarts the service. It's safe to run, but the service will be briefly unavailable."
    confirm-label="Install or repair"
    cancel-label="Cancel"
    tone="primary"
    @confirm="repair"
  />
</template>

<style scoped>
dl > div { display: flex; flex-wrap: wrap; gap: 8px; align-items: start; justify-content: space-between; }
dd { color: var(--muted); }
</style>
