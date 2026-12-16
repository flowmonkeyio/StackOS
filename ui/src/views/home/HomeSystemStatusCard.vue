<script setup lang="ts">
import { computed, ref } from 'vue'
import { UiButton, UiIcon, UiSidePanel, UiSkeleton } from '@/components/ui'
import type { UiMetadataStripItem } from '@/components/ui/UiMetadataStrip.vue'
import { GETTING_STARTED_URL } from '@/lib/externalLinks'
import type { HealthState, SystemAction } from './useHomeSystemStatus'

const props = defineProps<{
  health: HealthState
  isShell: boolean
  statusTone: 'success' | 'warning' | 'danger' | 'neutral'
  statusLabel: string
  systemFacts: UiMetadataStripItem[]
  systemBusy: SystemAction | null
  checking: boolean
}>()
const facts = computed(() => props.systemFacts.filter(fact => fact.label !== 'Version'))
const version = computed(() => props.systemFacts.find(fact => fact.label === 'Version')?.value)
const manage = ref(false)
defineEmits<{ restart: []; doctor: []; repair: []; refresh: [] }>()
</script>

<template>
  <section
    id="local-service"
    class="service-brief"
    aria-label="System status"
  >
    <header>
      <h2>Local service</h2>
      <UiButton
        size="sm"
        icon-left="settings"
        aria-haspopup="dialog"
        @click="manage = true"
      >
        Manage
      </UiButton>
    </header>
    <div
      class="service-body"
      :aria-busy="checking"
    >
      <div class="row">
        <span class="flex items-center gap-2">
          <UiIcon
            name="database"
            :size="22"
          />StackOS
        </span>
        <span
          role="status"
          class="runtime"
          :class="statusTone"
        >{{ checking ? 'Checking…' : statusLabel }}</span>
      </div>
      <template v-if="health.kind === 'loading'">
        <UiSkeleton
          width="45%"
          height="24px"
        />
        <UiSkeleton height="36px" />
      </template>
      <template v-else-if="health.kind === 'down'">
        <p role="alert">
          Can't reach the local service.
        </p>
        <UiButton
          :loading="checking"
          @click="$emit('refresh')"
        >
          Try again
        </UiButton>
      </template>
      <template v-else>
        <strong v-if="version">{{ version }}</strong>
        <dl class="row">
          <div
            v-for="fact in facts"
            :key="fact.label"
          >
            <dt>{{ fact.label }}</dt>
            <dd>{{ fact.value }}</dd>
          </div>
        </dl>
      </template>
    </div>
    <UiSidePanel
      :model-value="manage"
      title="Local service"
      :hide-close="!!systemBusy"
      @close="!systemBusy && (manage = false)"
    >
      <div class="grid gap-5">
        <p role="status">
          {{ checking ? 'Checking service…' : statusLabel }}
        </p>
        <dl class="grid gap-3">
          <div
            v-for="fact in systemFacts"
            :key="fact.label"
            class="row"
          >
            <dt>{{ fact.label }}</dt>
            <dd>{{ fact.value }}</dd>
          </div>
        </dl>
        <div class="flex flex-wrap gap-2">
          <UiButton
            :disabled="!isShell || !!systemBusy || checking"
            :loading="systemBusy === 'restart'"
            @click="$emit('restart')"
          >
            Restart
          </UiButton>
          <UiButton
            :disabled="!!systemBusy"
            :loading="checking"
            icon-left="refresh"
            @click="$emit('refresh')"
          >
            Refresh
          </UiButton>
          <UiButton
            :disabled="!isShell || !!systemBusy || checking"
            :loading="systemBusy === 'doctor'"
            icon-left="shield-check"
            @click="$emit('doctor')"
          >
            Run doctor
          </UiButton>
          <UiButton
            :disabled="!isShell || !!systemBusy || checking"
            :loading="systemBusy === 'repair'"
            icon-left="wrench"
            @click="$emit('repair')"
          >
            Install or repair
          </UiButton>
        </div>
        <p
          v-if="!isShell"
          class="text-fg-muted"
        >
          Service controls live in the StackOS desktop app.
        </p>
        <UiButton
          :href="GETTING_STARTED_URL"
          target="_blank"
          rel="noopener noreferrer"
          icon-right="external-link"
        >
          Getting started
        </UiButton>
      </div>
    </UiSidePanel>
  </section>
</template>

<style scoped>
.service-brief { padding: var(--inset); background: var(--panel); border-radius: var(--radius); display: flex; flex-direction: column; gap: 14px; scroll-margin-top: 18px; }
header, .row { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
h2 { font-size: 16px; font-weight: 550; letter-spacing: -.018em; }
.service-body { flex: 1; justify-content: space-between; background: var(--service-ink); color: var(--on-service); border-radius: 16px; display: flex; flex-direction: column; gap: 19px; padding: 19px; font-size: 13px; }
.service-body strong { font-size: 26px; letter-spacing: -.025em; font-weight: 490; }
.runtime { font-size: 12px; display: flex; gap: 6px; align-items: center; }
.runtime::before { content: ''; width: 6px; height: 6px; border-radius: 100%; background: var(--on-service-muted); }
.success::before { background: var(--chart-green); }
.warning::before, .danger::before { background: var(--orange); }
.service-body dt { color: var(--on-service-muted); font-size: 11.5px; }
@media (max-width: 640px) {
  .service-body { gap: 14px; padding: 15px; font-size: 12px; }
}
</style>
