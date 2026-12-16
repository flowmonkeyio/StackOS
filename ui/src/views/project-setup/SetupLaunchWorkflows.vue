<script setup lang="ts">
import { computed } from 'vue'
import type { SchemaSetupSource, SchemaSetupWorkflowOut } from '@/api'
import StatusBadge from '@/components/StatusBadge.vue'
import { UiIcon } from '@/components/ui'
import { setupWorkflow, type SetupUpdate } from './viewModel'

const props = defineProps<{ workflows: SchemaSetupWorkflowOut[]; update: SetupUpdate | null }>()
const rows = computed(() => props.workflows
  .filter(item => !props.update || props.update.keys.includes(item.workflow_key))
  .map(setupWorkflow))

function versions(items: SchemaSetupSource[]) {
  return items.map(item => `${item.key || 'Guidance'}: ${item.version ?? 'Unversioned'}`).join(' · ')
}
</script>

<template>
  <section
    v-if="rows.length"
    class="launch-workflows"
  >
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 class="t-h3">
        {{ update ? update.key ? 'Selected workflow' : 'Available updates' : 'Project workflows' }}
      </h3>
      <span
        v-if="!update?.key"
        class="text-fg-muted"
      >{{ rows.length }} {{ rows.length === 1 ? 'workflow' : 'workflows' }}</span>
    </div>
    <ul>
      <li
        v-for="row in rows"
        :key="row.key"
      >
        <div>
          <strong>{{ row.name }}</strong>
          <small v-if="row.name !== row.key">{{ row.key }}</small>
        </div>
        <span
          v-if="update"
          class="versions"
        >
          <span>{{ row.previous ?? 'Not verified' }}</span>
          <UiIcon
            name="arrow-right"
            :size="14"
          />
          <span class="sr-only">to</span>
          <strong>{{ row.next ?? 'Unavailable' }}</strong>
        </span>
        <StatusBadge
          v-else
          domain="projectSetup"
          :status="row.status"
        />
        <p v-if="row.diagnostic || row.gaps.length || ['source_unavailable', 'failed', 'activation_pending', 'activation_blocked'].includes(row.status)">
          {{ row.diagnostic || row.summary }}
          <span
            v-for="gap in row.gaps"
            :key="gap"
            class="block"
          >{{ gap }}</span>
        </p>
      </li>
    </ul>
    <p v-if="update">
      {{ update.key ? 'Only this workflow is selected.' : 'Only the listed workflows are selected.' }}
    </p>
    <details>
      <summary class="focus-ring">
        Version details
        <UiIcon
          name="chevron-down"
          :size="14"
        />
      </summary>
      <dl class="mt-2 space-y-3">
        <div
          v-for="row in rows"
          :key="row.key"
        >
          <dt>{{ row.name }}</dt>
          <dd>Applied: {{ versions(row.applied) || 'Not verified' }}</dd>
          <dd>Available: {{ versions(row.available) || 'Unavailable' }}</dd>
        </div>
      </dl>
    </details>
  </section>
</template>

<style scoped>
.launch-workflows { display: grid; gap: 9px; container-type: inline-size; font-size: 13px; overflow-wrap: anywhere; }
ul { background: var(--soft); border-radius: 15px; padding: 4px 15px; }
li { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, auto); align-items: center; gap: 6px 12px; padding: 10px 0; }
li + li { border-top: 1px solid var(--line); }
li p { grid-column: 1 / -1; }
small { display: block; margin-top: 2px; font-size: 12px; }
.versions { display: inline-flex; align-items: center; gap: 8px; font-variant-numeric: tabular-nums; }
.versions svg { flex: none; }
.versions strong { color: var(--green); }
.versions, dd, small, p { color: var(--muted); }
summary { cursor: pointer; display: inline-flex; align-items: center; gap: 6px; font-weight: 520; min-height: 28px; }
summary svg { transition: transform 180ms ease-out; }
details[open] summary svg { transform: rotate(180deg); }
@container (max-width: 460px) {
  li { grid-template-columns: minmax(0, 1fr); justify-items: start; }
}
</style>
