import type { SchemaProjectSetupOut, SchemaSetupSource, SchemaSetupWorkflowOut } from '@/api'
import { resolveStatus } from '@/design/status'

export function setupWorkflowReady(workflow: SchemaSetupWorkflowOut): boolean {
  return workflow.status === 'current' && (!workflow.latest_status || workflow.latest_status === 'success')
    && workflow.requested_scope === 'ready_to_use' && workflow.activation_status === 'verified'
    && !workflow.missing_activation_claims?.length
}

// ProjectSetup.get owns freshness. These labels only project its current receipt;
// historical preparation or a successful report alone cannot establish readiness.
export function setupWorkflowStatus(workflow: SchemaSetupWorkflowOut): string {
  if (workflow.status === 'source_unavailable') return workflow.status
  if (workflow.latest_status && workflow.latest_status !== 'success') return workflow.latest_status
  if (setupWorkflowReady(workflow)) return 'ready'
  if (workflow.activation_status === 'blocked') return 'activation_blocked'
  if (workflow.status === 'current' || workflow.status === 'activation_pending') {
    return workflow.requested_scope === 'ready_to_use' ? 'activation_pending' : 'prepared'
  }
  return workflow.status
}

export function setupActivationGaps(workflow: SchemaSetupWorkflowOut): string[] {
  const labels: Record<string, string> = {
    saved_defaults: 'Save and verify the project’s agent settings.',
    native_consumption: 'Verify that the agent loaded the saved setup.',
    current_environment: 'Restore the project folder and verify setup again.',
    current_sources: 'Check the updated workflow guidance.',
    current_activation_evidence: 'Recheck workflow readiness against the current setup.',
  }
  return [...new Set((workflow.missing_activation_claims ?? []).map(key => labels[key] ?? 'Verify the remaining workflow setup.'))]
}

function appliedSources(workflow: SchemaSetupWorkflowOut): SchemaSetupSource[] {
  const verification = workflow.successful?.verification
  if (!verification || typeof verification !== 'object' || !('sources' in verification) || !Array.isArray(verification.sources)) return []
  return verification.sources.filter(item => item && typeof item === 'object')
}

function version(source?: SchemaSetupSource) {
  return source ? source.version ?? 'Unversioned' : null
}

export function setupWorkflow(workflow: SchemaSetupWorkflowOut) {
  const applied = appliedSources(workflow)
  const available = workflow.available_sources ?? []
  const current = available.find(source => source.kind === 'template')
  const previous = applied.find(source => source.kind === 'template')
  const name = current?.content?.name ?? previous?.content?.name
  const status = setupWorkflowStatus(workflow)
  const gaps = setupActivationGaps(workflow)
  const key = workflow.workflow_key
  return {
    key, name: typeof name === 'string' && name.trim() ? name : key,
    applied, available, previous: version(previous), next: version(current),
    origin: current?.key === key ? current.origin : null,
    status, summary: resolveStatus('projectSetup', status).description ?? 'Setup has not been verified yet.',
    gaps, diagnostic: workflow.diagnostic, updatable: workflow.status === 'update_available',
  }
}

export function setupWorkflowPath(projectId: number, key: string, origin: string | null) {
  if (!origin || !key || key === '.' || key === '..') return null
  const plugin = /^plugin:([\w-]+)$/.exec(origin)?.[1]
  if (!plugin && !/^(project|repo|user)(?::\d*)?$/.test(origin)) return null
  return `/projects/${projectId}${plugin ? '/plugins/' + encodeURIComponent(plugin) : ''}/workflows/${encodeURIComponent(key)}`
}

// Match the receipt owner's source identity. Version alone misses edits to
// guidance, included presets and project overrides at the same version.
function identities(sources: SchemaSetupSource[]) {
  return sources.map(({ ref, kind, key, origin, digest, version }) =>
    JSON.stringify([ref, kind, key, origin, digest, version])).sort()
}

export function reviewLaunch(state: SchemaProjectSetupOut, mode: 'setup' | 'update', key?: string) {
  const workflows = (state.workflows ?? []).filter(item => mode === 'setup'
    || (item.status === 'update_available' && (key === undefined || item.workflow_key === key)))
  const keys = workflows.map(item => item.workflow_key)
  // Home omits large source bodies, but still returns membership and revisions.
  const receipts = workflows.map(item => JSON.stringify([
    item.workflow_key, item.receipt_id, item.revision, item.status,
  ])).sort()
  const sources = workflows.map(item => JSON.stringify([
    item.workflow_key, identities(appliedSources(item)), identities(item.available_sources ?? []),
  ])).sort()
  const summary = JSON.stringify([state.project_id, state.binding_id, state.delivery_defaults_digest,
    state.current_attempt?.request_id, state.current_attempt?.revision, mode === 'setup' ? state.status : null, receipts])
  return {
    mode, key, keys, summary, identity: JSON.stringify(sources),
    valid: !state.summary_only && new Set(keys).size === keys.length && keys.every(Boolean)
      && (mode === 'setup' ? ['setup_needed', 'current'].includes(state.status)
        : !!keys.length && workflows.every(item => item.available_sources?.some(source => source.kind === 'template' && source.key === item.workflow_key))),
  }
}
export type SetupReview = ReturnType<typeof reviewLaunch>

export function matchesReview(state: SchemaProjectSetupOut, reviewed: SetupReview) {
  const latest = reviewLaunch(state, reviewed.mode, reviewed.key)
  return reviewed.valid && latest.summary === reviewed.summary
    && (state.summary_only || (latest.valid && latest.identity === reviewed.identity))
}

function strings(value: unknown) {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string' && !!item.trim()) : []
}

export function setupRows(state: SchemaProjectSetupOut | null, attemptStatus: string) {
  const attempt = state?.current_attempt
  const workflows = new Map((state?.workflows ?? []).map(item => [item.workflow_key, item]))
  for (const key of attempt?.workflow_keys ?? []) {
    if (!workflows.has(key)) workflows.set(key, { workflow_key: key, status: 'unknown' } as SchemaSetupWorkflowOut)
  }
  const values = [...workflows.values()].map(item => ({ item, row: setupWorkflow(item) }))
  const names = new Map<string, number>()
  for (const { row } of values) names.set(row.name, (names.get(row.name) ?? 0) + 1)
  return values.map(({ item, row }) => {
    const details = [...strings(item.latest_result?.changes), ...strings(item.latest_result?.diagnostics), ...row.gaps]
    if (row.diagnostic) details.push(row.diagnostic)
    const active = !!attempt?.workflow_keys?.includes(row.key) && ['queued', 'running', 'preparing', 'verifying'].includes(attemptStatus)
    const meter = setupWorkflowReady(item) ? 'ready' : active ? 'active' : row.updatable ? 'update' : 'pending'
    return {
      ...row, details, meter, partial: item.partial_changes, active, checking: active && attempt?.mode === 'update',
      label: names.get(row.name) === 1 ? row.name : `${row.name} (${row.key})`,
      path: state ? setupWorkflowPath(state.project_id, row.key, row.origin) : null,
    }
  })
}
export type SetupRow = ReturnType<typeof setupRows>[number]
