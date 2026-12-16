<script setup lang="ts">
import { computed, ref } from 'vue'
import { UiBadge, UiButton, UiEmptyState, UiIcon, UiInput, UiLoadingState } from '@/components/ui'
import { resolveAgentHostLogo } from '@/lib/stackos/agentIdentity'
import { agentIdentity, agentTitle, type AgentSummary } from './useProjectAgents'

const props = defineProps<{
  items: AgentSummary[]
  selected: AgentSummary | null
  ready: boolean
  loading: boolean
  loaded: boolean
  busy: boolean
  error: string
  folderIssue: string
}>()
defineEmits<{ retry: []; select: [agent: AgentSummary] }>()
const logo = resolveAgentHostLogo('codex')
const search = ref('')
const visible = computed(() => {
  const term = search.value.trim().toLowerCase()
  return props.items.filter(({ fields, source_ref: source }) =>
    [source.native_name, agentTitle(source.native_name), fields?.description, source.source_path]
      .some(field => field?.toLowerCase().includes(term)))
})
function isSelected(row: AgentSummary) {
  return !!props.selected && agentIdentity(props.selected.source_ref) === agentIdentity(row.source_ref)
}
</script>

<template>
  <section
    class="directory"
    aria-label="Project files"
  >
    <div class="directory-head">
      <h2 class="t-h2 flex items-center gap-2">
        Project agents
        <UiBadge v-if="loaded">
          {{ visible.length }}
        </UiBadge>
      </h2>
      <div class="search">
        <UiInput
          v-model="search"
          type="search"
          aria-label="Find an agent"
          placeholder="Find an agent"
        >
          <template #prefix>
            <UiIcon name="search" />
          </template>
        </UiInput>
      </div>
    </div>
    <div
      v-if="loaded"
      role="status"
      class="directory-status"
    >
      <span v-if="loading">Last-known agents · refreshing sources…</span>
      <template v-else-if="!ready">
        <details class="min-w-0 flex-1">
          <summary class="focus-ring cursor-pointer text-warning-fg">
            Last-known agents · refresh required
          </summary>
          {{ error || folderIssue || 'Source validation required.' }}
        </details>
        <UiButton
          size="sm"
          @click="$emit('retry')"
        >
          {{ folderIssue ? 'Retry project folder' : 'Retry' }}
        </UiButton>
      </template>
    </div>
    <UiLoadingState
      v-if="loading && !loaded"
      label="Loading project agents…"
    />
    <div
      v-else-if="visible.length"
      class="agent-list"
    >
      <div
        class="columns column-labels"
        aria-hidden="true"
      >
        <span>Agent</span><span class="app">App</span><span>Model</span>
      </div>
      <button
        v-for="row in visible"
        :key="agentIdentity(row.source_ref)"
        type="button"
        class="columns agent-row focus-ring"
        :aria-pressed="isSelected(row)"
        aria-haspopup="dialog"
        :disabled="busy || !ready || row.capabilities?.read === false"
        @click="$emit('select', row)"
      >
        <span class="identity">
          <strong :title="row.source_ref.native_name">{{ agentTitle(row.source_ref.native_name) }}</strong>
          <small>{{ row.fields?.description || row.source_ref.source_path }}</small>
          <small class="compact">Codex · {{ row.fields ? row.fields.model || 'Inherited' : 'Unavailable' }}</small>
          <small
            v-for="(diagnostic, i) in row.diagnostics"
            :key="i"
            class="text-warning-fg"
          >{{ diagnostic.code }} {{ diagnostic.repair }}</small>
        </span>
        <span class="app">
          <img
            v-if="logo"
            :src="logo"
            alt=""
            width="21"
            height="21"
          >
          Codex
        </span>
        <span class="model">
          {{ row.fields ? row.fields.model || 'Inherited' : 'Unavailable' }}
          <small v-if="row.fields?.model_reasoning_effort">{{ row.fields.model_reasoning_effort }} reasoning</small>
        </span>
        <UiIcon
          name="chevron-right"
          class="text-fg-muted"
        />
      </button>
    </div>
    <UiEmptyState
      v-else-if="loaded && search.trim()"
      title="No matching agents"
      icon="search"
      description="Search by name, description or project file."
    >
      <template #actions>
        <UiButton @click="search = ''">
          Clear search
        </UiButton>
      </template>
    </UiEmptyState>
    <UiEmptyState
      v-else-if="loaded"
      title="No project agents yet"
      description="Add an agent to create its Codex project file."
    />
    <p class="hint">
      Project files are available for Codex. Use Role defaults for other agent apps.
    </p>
  </section>
</template>

<style scoped>
.directory { min-width: 0; container-type: inline-size; padding: var(--inset); border-radius: var(--radius); background: var(--panel); overflow-wrap: anywhere; }
.directory-head, .directory-status { display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; gap: 10px; }
.directory-head h2 { font-size: 19px; font-weight: 550; }
.directory-status { font-size: 13px; color: var(--muted); min-height: 22px; }
.directory-status summary { min-height: 24px; }
.search { width: 235px; max-width: 100%; }
.agent-list { border: 1px solid var(--line); border-radius: 14px; overflow: hidden; }
.columns { display: grid; grid-template-columns: minmax(0,1fr) 110px 145px 18px; gap: 14px; width: 100%; align-items: center; padding: 15px 16px; }
.column-labels { font-size: 13px; color: var(--muted); background: var(--soft); padding-block: 12px; }
.app { display: flex; align-items: center; gap: 8px; }
.agent-row { border-top: 1px solid var(--line); text-align: left; font-weight: 445; font-size: 14px; cursor: pointer; }
.agent-row:hover:not(:disabled), .agent-row[aria-pressed="true"] { background: var(--soft); }
.agent-row:disabled { cursor: default; }
.agent-row:focus-visible { outline-offset: -3px; }
.identity strong { font-size: 14.5px; font-weight: 555; }
small { display: block; margin-top: 4px; font-size: 13px; font-weight: 420; line-height: 1.45; }
small:not(.text-warning-fg), .hint { color: var(--muted); }
.compact { display: none; }
.hint { margin-top: 16px; font-size: 13px; }
@container (max-width: 660px) {
  .columns { grid-template-columns: minmax(0,1fr) 140px 18px; }
  .app { display: none; }
}
@container (max-width: 460px) {
  .compact { display: block; font-size: 12px; }
  .agent-row { grid-template-columns: minmax(0,1fr) 16px; gap: 8px; padding: 14px 12px; }
  .agent-row:first-of-type { border-top: none; }
  .column-labels, .model { display: none; }
  .search { width: 100%; }
}
</style>
