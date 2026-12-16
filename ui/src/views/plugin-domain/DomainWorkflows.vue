<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type { SchemaLoadedWorkflowTemplate, SchemaWorkflowTemplateSummaryOut } from '@/api'
import { UiButton, UiCallout, UiIcon, UiInput, UiLoadingState } from '@/components/ui'
import { ApiError, apiFetch, formatApiError } from '@/lib/client'
import { useStackOsCatalogStore } from '@/stores/plugins'
import { matchesWorkflow, workflowEndpoint, workflowLocation, type WorkflowOrigin } from './viewModel'

const props = defineProps<{ projectId: number; slug: string }>()
const route = useRoute()
const router = useRouter()
const history = router.options.history
const catalog = useStackOsCatalogStore()
const pending = ref(false)
const error = ref('')
const accepted = ref<Date>()
const rows = ref<SchemaWorkflowTemplateSummaryOut[]>([])
const current = ref<() => boolean>(() => false)
const workflows = computed(() => current.value() ? rows.value : [])
const preview = ref<SchemaLoadedWorkflowTemplate>()
const steps = computed(() => current.value() ? preview.value?.spec.steps ?? [] : [])
const previewLoading = ref(false)
const previewError = ref('')
const search = ref('')
const list = ref<HTMLElement>()
const visible = computed(() => {
  const term = search.value.trim().toLocaleLowerCase()
  return workflows.value.filter(row => !term || [row.key, row.name, row.description, ...steps.value.map(step => step.title)]
    .some(text => text?.toLocaleLowerCase().includes(term)))
})
let generation = 0
function destination(key: string, stage?: string) {
  const path = workflowLocation(props.projectId, props.slug, key)
  const query = stage ? { stage } : {}
  const href = router.resolve({ path, query }).fullPath
  return { path, query, state: { domainOrigin: { path: route.fullPath, href, key, projectId: props.projectId } } }
}

interface Visit extends WorkflowOrigin { scopeId: string; top: number; offset: number; search: string; target?: string }
let returning = history.state.domainVisit as Visit | undefined
if (returning && history.location === route.fullPath) history.replace(route.fullPath, { ...history.state, domainVisit: null })
function cancelReturn() {
  returning = undefined
}
function remember(event: MouseEvent, key: string, stage?: string) {
  if (event.defaultPrevented || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
  if (!(event.currentTarget instanceof HTMLElement) || history.location !== route.fullPath) return
  const scopeId = catalog.pluginScopeId(props.projectId, props.slug)
  if (!scopeId || !current.value()) return
  const domainVisit = {
    ...destination(key, stage).state.domainOrigin,
    scopeId,
    target: event.currentTarget.dataset.target,
    top: event.currentTarget.getBoundingClientRect().top, offset: list.value?.scrollTop ?? 0, search: search.value,
  }
  history.replace(route.fullPath, { ...history.state, domainVisit })
}
async function restore(id: number) {
  const visit = returning
  if (!visit || visit.projectId !== props.projectId || visit.path !== route.fullPath || history.location !== route.fullPath ||
      !visit.scopeId || visit.scopeId !== catalog.pluginScopeId(props.projectId, props.slug) ||
      !Number.isFinite(visit.top) || !Number.isFinite(visit.offset) || typeof visit.search !== 'string' ||
      !workflows.value.some(item => item.key === visit.key)) return
  search.value = visit.search
  await nextTick()
  if (returning !== visit || id !== generation || !current.value() || history.location !== visit.path) return
  cancelReturn()
  const link = [...list.value?.querySelectorAll('a') ?? []].find(item =>
    item.dataset.key === visit.key && item.dataset.target === visit.target && item.getAttribute('href') === history.createHref(visit.href))
  if (!link || !list.value) return
  list.value.scrollTop = visit.offset
  link.focus({ preventScroll: true })
  const delta = link.getBoundingClientRect().top - visit.top
  if (delta) window.scrollBy({ top: delta, behavior: 'instant' })
}

function denied(cause: unknown) { return cause instanceof ApiError && [400, 401, 403, 404, 410, 422].includes(cause.status) }
async function readPreview() {
  const row = workflows.value[0]
  if (workflows.value.length !== 1 || !row || !row.key) return
  const id = generation
  previewLoading.value = true
  previewError.value = ''
  try {
    const result = await apiFetch<SchemaLoadedWorkflowTemplate>(workflowEndpoint(props.projectId, row.key, props.slug))
    if (id !== generation || !current.value()) return
    if (!matchesWorkflow(result, props.projectId, row.key, props.slug) || result.summary.version !== row.version) {
      preview.value = undefined
      throw new Error('Workflow source changed. Refresh the list to see the current version.')
    }
    preview.value = result
  } catch (cause) {
    if (id !== generation || !current.value()) return
    if (denied(cause)) preview.value = undefined
    previewError.value = formatApiError(cause, 'Stage preview unavailable')
  } finally {
    if (id === generation) previewLoading.value = false
  }
}
async function refresh() {
  const id = ++generation
  const valid = catalog.capturePluginScope(props.projectId, props.slug)
  pending.value = true
  previewLoading.value = false
  error.value = ''
  try {
    const result = await apiFetch<{ templates: SchemaWorkflowTemplateSummaryOut[] }>(
      `/api/v1/projects/${props.projectId}/workflow-templates?plugin_slug=${encodeURIComponent(props.slug)}`,
    )
    if (id !== generation || !valid()) return
    rows.value = result.templates.filter(item => item.plugin_slug === props.slug && item.source === 'plugin' &&
      (item.project_id == null || item.project_id === props.projectId))
    current.value = valid
    accepted.value = new Date()
    const row = rows.value.length === 1 ? rows.value[0] : undefined
    if (!row || row.key !== preview.value?.summary.key || row.version !== preview.value.summary.version) preview.value = undefined
    previewError.value = ''
    pending.value = false
    if (row) await readPreview()
    if (id === generation && valid()) await restore(id)
  } catch (cause) {
    if (id !== generation || !valid()) return
    error.value = formatApiError(cause, 'Failed to load workflows')
    if (denied(cause)) {
      rows.value = []
      preview.value = undefined
      accepted.value = undefined
      previewError.value = ''
    }
  } finally {
    if (id === generation) pending.value = false
  }
}

const loading = computed(() => pending.value || previewLoading.value)
defineExpose({ refresh, loading, error, cancelReturn })
void refresh()
onBeforeUnmount(() => { generation++ })
</script>

<template>
  <section
    class="domain-section"
    aria-label="Workflows"
  >
    <header>
      <div class="flex flex-wrap items-center gap-2.5">
        <h2 class="t-h2">
          Workflows
        </h2>
        <span
          class="text-sm text-fg-muted tabular-nums"
          role="status"
        >
          <template v-if="accepted">{{ visible.length }}</template>
          {{ pending && accepted ? 'Refreshing…' : '' }}
        </span>
      </div>
      <UiInput
        v-if="workflows.length > 1 || search"
        v-model="search"
        type="search"
        placeholder="Search workflows"
        aria-label="Search workflows"
        clearable
      >
        <template #prefix>
          <UiIcon
            name="search"
            class="size-4"
          />
        </template>
      </UiInput>
    </header>
    <UiCallout
      v-if="error"
      tone="warning"
      class="message"
    >
      {{ accepted ? 'Showing workflows from ' + accepted.toLocaleString() + '.' : 'Workflow list unavailable.' }} {{ error }}
      <UiButton
        size="sm"
        @click="refresh"
      >
        Retry
      </UiButton>
    </UiCallout>
    <UiLoadingState
      v-if="pending && !accepted"
      label="Loading workflows"
    />
    <div
      v-else-if="visible.length"
      ref="list"
      class="domain-workflows"
      :class="{ single: workflows.length === 1 }"
    >
      <div
        v-for="workflow in visible"
        :key="workflow.key"
        class="domain-workflow"
      >
        <span class="symbol"><UiIcon
          name="git-branch"
          class="size-5"
        /></span>
        <div class="min-w-0 flex-1">
          <RouterLink
            :to="destination(workflow.key)"
            :data-key="workflow.key"
            class="focus-ring workflow-link"
            :title="workflow.name"
            @click.capture="remember($event, workflow.key)"
          >{{ workflow.name }}</RouterLink>
          <p v-if="workflow.description">
            {{ workflow.description }}
          </p>
        </div>
        <span
          v-if="preview"
          class="text-sm text-fg-muted"
        >{{ steps.length }} stages</span>
        <UiIcon
          name="chevron-right"
          class="size-4 shrink-0"
        />
      </div>
      <UiCallout
        v-if="previewError"
        class="message"
        tone="warning"
      >
        Stage preview unavailable. {{ previewError }}
        <UiButton
          size="sm"
          @click="readPreview"
        >
          Retry preview
        </UiButton>
      </UiCallout>
      <UiLoadingState
        v-if="previewLoading && !preview"
        label="Loading stages"
      />
      <div
        v-if="preview && steps.length"
        class="stage-preview"
      >
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h3 class="t-h3">
            Stages
          </h3>
          <RouterLink
            class="focus-ring view-link"
            data-target="view"
            :to="destination(preview.summary.key)"
            :data-key="preview.summary.key"
            @click.capture="remember($event, preview.summary.key)"
          >View workflow <UiIcon
            name="arrow-right"
            class="size-4"
          /></RouterLink>
        </div>
        <ol :style="{ '--count': Math.ceil(steps.length / 2) }">
          <li
            v-for="(stage, i) in steps"
            :key="stage.id"
          >
            <RouterLink
              class="focus-ring stage"
              :to="destination(preview.summary.key, stage.id)"
              :data-key="preview.summary.key"
              @click.capture="remember($event, preview.summary.key, stage.id)"
            >
              <span class="number">{{ i + 1 }}</span><span class="min-w-0 flex-1">{{ stage.title || stage.id }}</span>
              <UiIcon
                name="chevron-right"
                class="size-3.5 shrink-0 text-fg-muted"
              />
            </RouterLink>
          </li>
        </ol>
      </div>
    </div>
    <div
      v-else-if="accepted"
      class="message"
    >
      <template v-if="search">
        <p>No matching workflows</p>
        <UiButton
          variant="link"
          @click="search = ''"
        >
          Clear search
        </UiButton>
      </template>
      <p v-else>
        No workflows available for this domain.
      </p>
    </div>
  </section>
</template>

<style scoped>
.domain-section { overflow: hidden; border-radius: var(--radius); background: var(--panel); container-type: inline-size; overflow-wrap: anywhere; }
header { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; padding: var(--inset); gap: 12px; }
header > :last-child:not(:only-child) { width: min(100%, 260px); }
.message { margin: 0 var(--inset) var(--inset); }
.domain-workflows { max-height: clamp(345px, calc(100dvh - 425px), 780px); overflow: auto; }
.domain-workflows.single { max-height: none; }
.domain-workflow { position: relative; display: flex; gap: 17px; align-items: center; padding: 19px var(--inset); border-top: 1px solid var(--line); }
.domain-workflow:hover { background: var(--soft); }
.workflow-link { font-size: 15px; font-weight: 595; color: var(--text); }
.workflow-link::after { content: ''; position: absolute; inset: 0; }
.domain-workflow p { max-width: 83ch; margin-top: 4px; color: var(--muted); font-size: 13px; line-height: 1.55; }
.symbol { width: 40px; height: 40px; display: grid; place-items: center; border-radius: 50%; background: var(--soft); color: var(--accent); flex: none; }
.stage-preview { border-top: 1px solid var(--line); padding: var(--inset); }
.stage-preview ol { display: grid; grid-template-rows: repeat(var(--count), auto); grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: 3px 34px; margin-top: 12px; }
.stage, .view-link { display: flex; align-items: center; gap: 10px; font-size: 13px; border-radius: 16px; }
.view-link { color: var(--teal); min-height: 28px; font-weight: 550; }
.stage { padding: 8px 10px 8px 0; min-height: 40px; color: var(--text); }
.number { flex: none; width: 26px; height: 26px; display: grid; place-items: center; border-radius: 50%; color: var(--muted); background: var(--soft); font-size: 12px; }
.stage:hover { background: var(--soft); }
.stage:hover .number, .stage:focus-visible .number { color: var(--accent); background: var(--accent-bg); }
@container (max-width: 755px) { .stage-preview ol { display: block; } }
@container (max-width: 600px) {
  .symbol { display: none; }
  header > :last-child:not(:only-child) { width: 100%; }
}
</style>
