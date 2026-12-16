<script setup lang="ts">
import { computed } from 'vue'
import type { SchemaProjectSetupOut } from '@/api'
import { UiIcon } from '@/components/ui'
import { resolveAgentHostLogo } from '@/lib/stackos/agentIdentity'
import { knownAgentHosts } from '@/views/home/agentHostPresentation'

const props = defineProps<{ state: SchemaProjectSetupOut; updates: number }>()
const attempt = computed(() => props.state.current_attempt)
const choices = computed(() => attempt.value
  ? attempt.value.workflow_admission?.preferences ?? attempt.value.managed?.settings
  : props.state.launch_preferences)
function choice(key: string) {
  const value = choices.value?.[key]
  return typeof value === 'string' ? value.trim() : ''
}
const host = computed(() => choice('host_key') || attempt.value?.runtime)
const hostName = computed(() => host.value && (knownAgentHosts[host.value]?.name ?? host.value))
const logo = computed(() => host.value && resolveAgentHostLogo(host.value))
const source = computed(() => !attempt.value ? 'Project defaults' : attempt.value.entry_kind === 'existing_agent'
  ? 'Existing agent session' : props.state.work || attempt.value.workflow_admission ? 'Managed setup' : 'Earlier managed setup')
const scope = computed(() => {
  if (attempt.value && attempt.value.requested_scope !== 'ready_to_use') return 'Preparation only'
  return (attempt.value ? attempt.value.mode === 'update' : props.updates) ? 'Update and verify' : 'Prepare and verify'
})
</script>

<template>
  <section class="attempt-summary">
    <h2 class="t-h3">
      {{ attempt ? 'Setup attempt' : 'Project defaults' }}
    </h2>
    <div
      v-if="host || choice('model')"
      class="agent"
    >
      <img
        v-if="logo"
        :src="logo"
        width="30"
        height="30"
        alt=""
      >
      <div>
        <strong>{{ hostName || 'Agent app' }}</strong>
        <p v-if="choices">
          {{ choice('model') || 'Agent default' }} · {{ choice('model_reasoning_effort') || 'Default' }} reasoning
        </p>
      </div>
    </div>
    <dl>
      <template v-if="attempt">
        <dt>Source</dt>
        <dd>{{ source }}</dd>
      </template>
      <dt>Requested scope</dt>
      <dd>{{ scope }}</dd>
      <template v-if="attempt?.workflow_keys?.length">
        <dt>Requested</dt>
        <dd>{{ attempt.workflow_keys.length }} {{ attempt.workflow_keys.length === 1 ? 'workflow' : 'workflows' }}</dd>
      </template>
      <template v-if="choice('provider')">
        <dt>Provider</dt>
        <dd>{{ choice('provider') }}</dd>
      </template>
      <template v-if="choice('profile')">
        <dt>Profile</dt>
        <dd>{{ choice('profile') }}</dd>
      </template>
    </dl>
    <details v-if="attempt?.status === 'success' && attempt.progress?.message">
      <summary class="focus-ring">
        Agent result
        <UiIcon
          name="chevron-down"
          :size="14"
        />
      </summary>
      <p class="whitespace-pre-wrap">
        {{ attempt.progress.message }}
      </p>
    </details>
    <RouterLink
      v-if="!attempt"
      :to="`/projects/${state.project_id}/agents`"
      class="focus-ring inline-flex min-h-6 items-center gap-1 justify-self-start text-fg-link"
    >
      Configure roles
      <UiIcon
        name="arrow-right"
        :size="14"
      />
    </RouterLink>
  </section>
</template>

<style scoped>
.attempt-summary { display: grid; align-content: start; gap: 13px; font-size: 13px; padding: var(--inset); background: var(--panel); border-radius: var(--radius); min-width: 0; }
.agent { display: flex; align-items: center; gap: 12px; background: var(--soft); padding: 15px 16px; border-radius: 14px; }
.agent img { flex: none; }
.agent strong { font-size: 14px; }
p, dt { color: var(--muted); }
dl { display: grid; grid-template-columns: minmax(0, auto) minmax(0, 1fr); gap: 10px 14px; }
dd { justify-self: end; text-align: right; }
summary { cursor: pointer; display: inline-flex; align-items: center; gap: 6px; font-weight: 520; min-height: 28px; }
summary svg { transition: transform 180ms ease-out; }
details[open] summary svg { transform: rotate(180deg); }
</style>
