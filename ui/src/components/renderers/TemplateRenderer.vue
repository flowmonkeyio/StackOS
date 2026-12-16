<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import type { SchemaLoadedWorkflowTemplate, SchemaTemplateIoSpec } from '@/api'
import { UiBadge, UiButton, UiCallout, UiDescriptionList, UiIcon, UiJsonBlock, UiSidePanel } from '@/components/ui'
import { sanitizeForDisplay } from '@/lib/stackos/json'

const props = defineProps<{
  template: SchemaLoadedWorkflowTemplate
  projectId?: number
  stale?: boolean
  initialStage?: string
}>()

// The loader owns the effective spec. Only expose its declared fields and
// the additional required keys reported by the current project extension.
const details = computed(() => sanitizeForDisplay(props.template) as SchemaLoadedWorkflowTemplate)
const spec = computed(() => details.value.spec)
const extension = computed(() => details.value.project_extension)
const projectKeys = computed(() => new Set(extension.value?.enabled ? extension.value.required_input_keys_json : []))
const inputs = computed(() => {
  const declared = (spec.value.inputs ?? []).map(input => ({ ...input, required: input.required || projectKeys.value.has(input.key) }))
  return [...declared, ...[...projectKeys.value].filter(key => !declared.some(input => input.key === key))
    .map(key => ({ key, name: key, type: '', description: 'Required by this project.', required: true }))]
})
const required = computed(() => inputs.value.filter(input => input.required))
const steps = computed(() => spec.value.steps ?? [])
const stepName = (id: string) => steps.value.find(step => step.id === id)?.title || id
const roles = computed(() => [
  ...(spec.value.agent_requirements ?? []).map(r => ({ ...r, label: r.role, ref: r.agent_preset_ref })),
  ...(spec.value.skill_preset_requirements ?? []).map(r => ({ ...r, label: 'Main agent skill', ref: r.skill_preset_ref })),
  ...(spec.value.skill_requirements ?? []).map(r => ({ ...r, label: 'Skill', ref: r.skill_ref })),
])
const grants = computed(() => {
  const groups = new Map<string, string[]>()
  const declarations = spec.value.metadata_json?.mcp_tool_grants
  if (!Array.isArray(declarations)) return groups
  for (const entry of declarations) {
    if (!entry || typeof entry.step_id !== 'string') continue
    // The grant declaration accepts all three fields together. An otherwise
    // identical tool in another entry can have its own scope constraints.
    const tools = [entry.tool, entry.tool_name, entry.tools].flat()
    for (const tool of new Set(tools)) {
      if (typeof tool !== 'string' || !tool) continue
      const names = groups.get(entry.step_id) ?? []
      names.push(tool)
      groups.set(entry.step_id, names)
    }
  }
  return groups
})
const sections = computed(() => [
  { key: 'outputs', title: 'Declared outputs', icon: 'save', count: spec.value.outputs?.length ?? 0 },
  { key: 'approvals', title: 'Approval gates', icon: 'shield-check', count: spec.value.approval_gates?.length ?? 0 },
  { key: 'grants', title: 'Grants and actions', icon: 'key', count: [...grants.value.values()].flat().length + (spec.value.action_contracts?.length ?? 0) },
  { key: 'roles', title: 'Agents and skills', icon: 'users', count: roles.value.length },
] as const)

type Inspection = 'stage' | 'contract' | 'inputs' | typeof sections.value[number]['key']
const selected = ref(props.initialStage ?? '')
const index = computed(() => steps.value.findIndex(step => step.id === selected.value))
const stage = computed(() => steps.value[index.value])
const panel = ref<InstanceType<typeof UiSidePanel>>()
const view = ref<Inspection | null>(stage.value ? 'stage' : null)
const fromStage = ref(false)
const heading = computed(() => {
  if (view.value === 'contract') return 'Workflow details'
  if (view.value === 'inputs') return 'Required information'
  if (view.value === 'stage') return stage.value?.title || stage.value?.id || 'Stage unavailable'
  return sections.value.find(row => row.key === view.value)?.title
})
const fields = computed(() => {
  const step = stage.value
  if (!step) return []
  const agents = roles.value.filter(role => role.applies_to_steps?.includes(step.id)).map(role => role.label)
  const labels = (refs: string[] | undefined, items: SchemaTemplateIoSpec[]) => refs?.map(key => items.find(row => row.key === key)?.name || key)
  return [
    { label: 'Agents and skills', value: agents.join(', ') },
    { label: 'Inputs', value: labels(step.input_refs, inputs.value)?.join(', ') },
    { label: 'Outputs', value: labels(step.output_refs, spec.value.outputs ?? [])?.join(', ') },
    { label: 'Context', value: step.context_refs?.join(', ') },
    { label: 'Resources', value: step.resource_refs?.map(key => spec.value.resource_contracts?.find(row => row.key === key)?.resource || key).join(', ') },
    { label: 'Actions', value: step.action_refs?.join(', ') },
    { label: 'Approvals', value: step.approval_refs?.join(', ') },
    { label: 'Policies', value: step.policy_refs?.join(', ') },
    { label: 'Tool grants', value: grants.value.get(step.id)?.join(', ') },
    { label: 'Stage ID', value: step.id },
  ].filter(item => item.value)
})
function inspect(target: Inspection, parent = false) {
  view.value = target
  fromStage.value = parent
  void nextTick(() => {
    if (!panel.value?.body) return
    panel.value.body.scrollTop = 0
    panel.value.body.closest('aside')?.focus({ preventScroll: true })
  })
}
function selectStage(id: string) {
  selected.value = id
  inspect('stage')
}
function close() {
  if (fromStage.value) inspect('stage')
  else view.value = null
}
defineExpose({ inspect })
</script>

<template>
  <div class="workflow-detail">
    <UiCallout
      v-if="extension && !extension.enabled"
      tone="warning"
      class="mb-4"
    >
      Project extension is disabled. Showing the shared workflow contract.
    </UiCallout>
    <UiCallout
      v-else-if="projectKeys.size"
      tone="neutral"
      class="mb-4"
    >
      This project also requires {{ [...projectKeys].map(key => inputs.find(input => input.key === key)?.name || key).join(', ') }}.
    </UiCallout>
    <div class="workflow-columns">
      <section
        class="process"
        aria-labelledby="workflow-stages"
      >
        <header>
          <div class="flex items-center justify-between gap-3">
            <h2
              id="workflow-stages"
              class="t-h2"
            >
              Stages
            </h2>
            <span class="text-fg-muted tabular-nums">{{ steps.length }}</span>
          </div>
          <p
            v-if="spec.description"
            class="mt-2 text-fg-muted"
          >
            {{ spec.description }}
          </p>
        </header>
        <ol
          v-if="steps.length"
          class="stage-list"
        >
          <li
            v-for="(step, i) in steps"
            :key="step.id"
          >
            <button
              type="button"
              class="focus-ring-inset stage"
              @click="selectStage(step.id)"
            >
              <span
                class="point"
                aria-hidden="true"
              >{{ i + 1 }}</span>
              <span class="grow">{{ step.title || step.id }}</span>
              <span
                v-if="step.depends_on?.length"
                class="sr-only"
              >After: {{ step.depends_on.map(stepName).join(', ') }}</span>
              <template v-if="step.approval_refs?.length">
                <UiIcon
                  name="shield-check"
                  class="size-[17px] text-fg-link"
                />
                <span class="sr-only">Approval gate</span>
              </template>
              <UiIcon
                name="chevron-right"
                class="size-4 text-fg-muted"
              />
            </button>
          </li>
        </ol>
        <p
          v-else
          class="p-[var(--inset)] text-fg-muted"
        >
          No stages declared.
        </p>
      </section>
      <div class="reference">
        <section aria-labelledby="workflow-inputs">
          <header>
            <h2
              id="workflow-inputs"
              class="t-h2"
            >
              Required information
            </h2>
            <UiButton
              v-if="inputs.length"
              variant="link"
              icon-right="chevron-right"
              @click="inspect('inputs')"
            >
              All inputs ({{ inputs.length }})
            </UiButton>
          </header>
          <div class="input-summary">
            <p
              v-if="!required.length"
              class="text-fg-muted"
            >
              {{ inputs.length ? 'All inputs are optional.' : 'No inputs declared.' }}
            </p>
            <div
              v-for="input in required.slice(0, 3)"
              :key="input.key"
            >
              <div class="flex items-start justify-between flex-wrap gap-2">
                <strong>{{ input.name || input.key }}</strong>
                <span class="text-sm text-fg-muted">{{ projectKeys.has(input.key) ? 'Project' : input.type }}</span>
              </div>
              <p
                v-if="input.description"
                class="mt-1 text-fg-muted"
              >
                {{ input.description }}
              </p>
            </div>
            <UiButton
              v-if="required.length > 3"
              variant="link"
              @click="inspect('inputs')"
            >
              {{ required.length - 3 }} more required
            </UiButton>
          </div>
        </section>
        <section class="rules">
          <header>
            <h2 class="t-h2">
              Workflow requirements
            </h2>
          </header>
          <button
            v-for="section in sections"
            :key="section.key"
            class="focus-ring-inset line"
            type="button"
            @click="inspect(section.key)"
          >
            <UiIcon
              :name="section.icon"
              class="size-[17px] text-fg-muted"
            />
            <span class="grow">{{ section.title }}</span>
            <span class="tabular-nums text-fg-muted">{{ section.count }}</span>
            <UiIcon
              name="chevron-right"
              class="size-4 text-fg-muted"
            />
          </button>
        </section>
        <RouterLink
          v-if="projectId && template.summary.plugin_slug && !stale"
          v-slot="{ href, navigate }"
          :to="`/projects/${projectId}/setup`"
          custom
        >
          <UiButton
            class="justify-self-end"
            icon-left="settings"
            :href="href"
            @click="navigate"
          >Project setup</UiButton>
        </RouterLink>
      </div>
    </div>
    <UiSidePanel
      ref="panel"
      :model-value="!!view"
      :title="heading"
      :description="view === 'stage' && stage ? spec.name + ' · Stage ' + (index + 1) + ' of ' + steps.length : spec.name"
      :size="view === 'contract' ? 'wide' : 'md'"
      :back="close"
      @close="view = null"
    >
      <div class="workflow-inspection">
        <p
          v-if="stale"
          role="status"
          class="text-fg-muted"
        >
          Last accepted workflow · inspection only
        </p>
        <template v-if="view === 'stage'">
          <template v-if="stage">
            <p v-if="stage.purpose">
              {{ stage.purpose }}
            </p>
            <section class="grid gap-2">
              <h3 class="t-h3">
                Prerequisites
              </h3>
              <p v-if="!stage.depends_on?.length">
                No prior stage required.
              </p>
              <UiButton
                v-for="id in stage.depends_on"
                :key="id"
                variant="link"
                :disabled="!steps.some(s => s.id === id)"
                @click="selectStage(id)"
              >
                {{ stepName(id) }}
              </UiButton>
            </section>
            <UiDescriptionList :items="fields" />
            <div class="flex flex-wrap gap-2">
              <UiButton
                v-if="stage.approval_refs?.length"
                @click="inspect('approvals', true)"
              >
                Approval gates
              </UiButton>
              <UiButton
                v-if="stage.action_refs?.length || grants.has(stage.id)"
                @click="inspect('grants', true)"
              >
                Grants and actions
              </UiButton>
            </div>
          </template>
          <p v-else>
            This stage is no longer in the current workflow.
          </p>
        </template>
        <template v-else-if="view === 'inputs' || view === 'outputs'">
          <p
            v-if="view === 'inputs'"
            class="text-fg-muted"
          >
            {{ required.length }} required · {{ inputs.length - required.length }} optional
          </p>
          <p v-else-if="!spec.outputs?.length">
            No outputs declared.
          </p>
          <article
            v-for="item in view === 'inputs' ? inputs : spec.outputs"
            :key="item.key"
          >
            <div class="flex flex-wrap justify-between gap-2">
              <h3 class="t-h3">
                {{ item.name || item.key }}
              </h3>
              <UiBadge>{{ view === 'inputs' && projectKeys.has(item.key) ? 'Required by project' : item.required ? 'Required' : 'Optional' }}</UiBadge>
            </div>
            <p v-if="item.description">
              {{ item.description }}
            </p>
            <span class="text-sm text-fg-muted">{{ item.type }} <code>{{ item.key }}</code></span>
          </article>
        </template>
        <template v-else-if="view === 'approvals'">
          <p v-if="!spec.approval_gates?.length">
            No approval gates declared. Project rules still apply.
          </p>
          <article
            v-for="gate in spec.approval_gates"
            :key="gate.key"
          >
            <h3 class="t-h3">
              {{ gate.key }}
            </h3>
            <p>{{ gate.description }}</p>
            <UiButton
              v-for="step in steps.filter(s => s.approval_refs?.includes(gate.key))"
              :key="step.id"
              variant="link"
              icon-right="chevron-right"
              @click="selectStage(step.id)"
            >
              {{ stepName(step.id) }}
            </UiButton>
          </article>
        </template>
        <template v-else-if="view === 'grants'">
          <p class="text-fg-muted">
            Only an active run can grant these actions to a stage.
          </p>
          <p v-if="!grants.size && !spec.action_contracts?.length">
            No tools or provider actions declared for individual stages.
          </p>
          <h3
            v-if="grants.size"
            class="t-h3"
          >
            Tool grants by stage
          </h3>
          <article
            v-for="[id, tools] in grants"
            :key="id"
          >
            <UiButton
              variant="link"
              :disabled="!steps.some(s => s.id === id)"
              @click="selectStage(id)"
            >
              {{ stepName(id) }}
            </UiButton>
            <code>{{ tools.join(', ') }}</code>
          </article>
          <h3
            v-if="spec.action_contracts?.length"
            class="t-h3"
          >
            Provider actions
          </h3>
          <article
            v-for="action in spec.action_contracts"
            :key="action.key"
          >
            <strong>{{ action.action || action.key }}</strong>
            <p>{{ [action.provider, action.capability, action.risk_level, action.optional && 'Optional', action.approval_ref].filter(Boolean).join(' · ') }}</p>
          </article>
          <h3
            v-if="spec.context_requirements?.length"
            class="t-h3"
          >
            Context
          </h3>
          <article
            v-for="item in spec.context_requirements"
            :key="item.id"
          >
            <strong>{{ item.id }}</strong><p>{{ item.purpose }}</p>
          </article>
        </template>
        <template v-else-if="view === 'roles'">
          <p v-if="!roles.length">
            No agents or skills declared.
          </p>
          <article
            v-for="role in roles"
            :key="role.ref + role.label"
          >
            <h3 class="t-h3">
              {{ role.label }}
            </h3>
            <p>{{ role.requirement }} · <code>{{ role.ref }}</code></p>
            <p v-if="role.purpose">
              {{ role.purpose }}
            </p>
            <p v-if="role.applies_to_steps?.length">
              {{ role.applies_to_steps.map(stepName).join(', ') }}
            </p>
          </article>
        </template>
        <UiJsonBlock
          v-else-if="view === 'contract'"
          :data="details"
          aria-label="Workflow details"
          wrap
        />
      </div>
      <template #footer>
        <template v-if="view === 'stage' && stage">
          <UiButton
            :disabled="index === 0"
            icon-left="chevron-left"
            @click="selectStage(steps[index - 1]!.id)"
          >
            Previous
          </UiButton>
          <UiButton
            v-if="index < steps.length - 1"
            variant="primary"
            icon-right="arrow-right"
            @click="selectStage(steps[index + 1]!.id)"
          >
            Next stage
          </UiButton>
          <UiButton
            v-else
            variant="primary"
            @click="close"
          >
            Done
          </UiButton>
        </template>
        <UiButton
          v-else
          variant="primary"
          @click="close"
        >
          {{ fromStage ? 'Back to stage' : 'Done' }}
        </UiButton>
      </template>
    </UiSidePanel>
  </div>
</template>

<style scoped>
.workflow-detail { container-type: inline-size; }
.workflow-columns { display: grid; grid-template-columns: minmax(0, 1.39fr) minmax(335px, 1fr); gap: var(--space); align-items: start; }
.process, .reference > section { overflow: hidden; border-radius: var(--radius); background: var(--panel); }
.process, .reference, .workflow-inspection { min-width: 0; overflow-wrap: anywhere; }
.reference, .workflow-inspection { display: grid; gap: var(--space); }
header { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; justify-content: space-between; padding: var(--inset); }
.process header { display: block; padding-bottom: 14px; }
.process p, .input-summary p { font-size: 13px; line-height: 1.55; }
.stage-list { list-style: none; padding: 0; margin: 0 0 9px; }
.stage, .line { display: flex; text-align: left; gap: 13px; align-items: center; width: 100%; padding: 10px var(--inset); }
.stage { position: relative; min-height: 50px; font-weight: 560; }
.stage-list li:not(:last-child) .stage::before { position: absolute; top: 50%; width: 1px; height: 100%; left: calc(var(--inset) + 14px); background: var(--line); content: ''; }
.stage:hover, .line:hover { background: var(--soft); }
.stage :deep(svg), .line :deep(svg) { flex: none; }
.point { display: grid; flex: none; place-items: center; width: 29px; height: 29px; background: var(--soft); color: var(--muted); font-size: 12px; font-weight: 590; border-radius: 50%; position: relative; }
.stage:hover .point, .stage:focus-visible .point { color: var(--accent); background: var(--accent-bg); }
.input-summary { padding: 0 var(--inset) var(--inset); display: grid; gap: 14px; }
.rules { padding-bottom: 7px; }
.line { border-top: 1px solid var(--line); min-height: 49px; }
.workflow-inspection article { display: grid; gap: 7px; }
.workflow-inspection :deep(.ui-button), .input-summary :deep(.ui-button) { justify-self: start; }
.workflow-inspection article + article { border-top: 1px solid var(--line); padding-top: 15px; }
.workflow-inspection p { line-height: 1.6; }
@container (max-width: 745px) {
  .workflow-columns { grid-template-columns: minmax(0, 1fr); }
  .stage { gap: 9px; }
}
</style>
