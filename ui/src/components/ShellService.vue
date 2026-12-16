<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { UiButton, UiConfirmDialog, UiLoadingState, UiSidePanel } from '@/components/ui'
import { isDesktopShell } from '@/lib/desktop'
import { GETTING_STARTED_URL } from '@/lib/externalLinks'
import { useHomeSystemStatus } from '@/views/home/useHomeSystemStatus'

const props = defineProps<{ mode: 'service' | 'help' }>()
const emit = defineEmits<{ close: []; service: [] }>()
const desktop = isDesktopShell()
const { health, checking, statusLabel, systemFacts, systemBusy, loadHealth, runSystemAction } = useHomeSystemStatus()
const confirm = ref(false)
onMounted(() => { if (props.mode === 'service') void loadHealth() })
function openService() {
  emit('service')
  void loadHealth()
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
          v-if="checking"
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
            :loading="checking"
            :disabled="!!systemBusy"
            icon-left="refresh"
            @click="loadHealth"
          >
            {{ health.kind === 'down' ? 'Try again' : 'Refresh' }}
          </UiButton>
          <UiButton
            :loading="systemBusy === 'restart'"
            :disabled="!desktop || !!systemBusy || checking"
            @click="runSystemAction('restart')"
          >
            Restart
          </UiButton>
          <UiButton
            :loading="systemBusy === 'doctor'"
            :disabled="!desktop || !!systemBusy || checking"
            @click="runSystemAction('doctor')"
          >
            Run doctor
          </UiButton>
          <UiButton
            :disabled="!desktop || !!systemBusy || checking"
            :loading="systemBusy === 'repair'"
            @click="confirm = true"
          >
            Install or repair
          </UiButton>
        </div>
        <p
          v-if="!desktop"
          class="text-fg-muted"
        >
          Service controls live in the StackOS desktop app.
        </p>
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
