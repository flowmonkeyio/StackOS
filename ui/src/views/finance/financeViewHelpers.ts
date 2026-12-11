import type {
  SchemaFinanceAccessOut,
  SchemaFinanceContentOut,
  SchemaFinanceStatusOut,
} from '@/api'
import { ApiError } from '@/lib/client'
import { object, text, timeframe, type FinanceQuery } from '@/lib/finance'

export function initialFinanceQuery(): FinanceQuery {
  return {
    ...timeframe('year'),
    recognition_basis: 'cash' as FinanceQuery['recognition_basis'],
    date_basis: 'transaction' as FinanceQuery['date_basis'],
    timezone: 'UTC',
    kind: 'all' as FinanceQuery['kind'],
    scope: 'business' as FinanceQuery['scope'],
    sort: 'date' as FinanceQuery['sort'],
    descending: false,
    offset: 0,
    limit: 50,
  }
}

export function canonicalJson(value: unknown): string {
  return JSON.stringify(value, (_key, child) =>
    child && typeof child === 'object' && !Array.isArray(child)
      ? Object.fromEntries(Object.entries(child).sort(([a], [b]) => a.localeCompare(b)))
      : child,
  )
}

export function buildFinanceQueryArgs(
  value: FinanceQuery,
  base: Record<string, unknown>,
): Record<string, unknown> {
  const argumentsJson: Record<string, unknown> = { ...value, ...base, response_mode: 'compact' }
  for (const key of [
    'currency',
    'account_ref',
    'category_ref',
    'counterparty_ref',
    'q',
    'external_project_ref',
  ])
    if (argumentsJson[key] === '') delete argumentsJson[key]
  if (argumentsJson.scope === 'business') delete argumentsJson.external_project_ref
  return argumentsJson
}

export function isFinanceAuthorityRejection(cause: unknown): boolean {
  if (!(cause instanceof ApiError)) return false
  const code = text(object(cause.data).finance_code)
  const sourceFailure =
    Boolean(code) &&
    ![
      'invalid_query',
      'invalid_comparison',
      'invalid_report_format',
      'unsupported_reporting',
      'writer_busy',
    ].includes(code)
  return [401, 403, 404].includes(cause.status) || sourceFailure
}

export function isValidStatusForProject(
  status: SchemaFinanceStatusOut,
  projectId: number,
): boolean {
  return (
    status.project_id === projectId &&
    status.access.length <= 1 &&
    status.access.every((row) => row.project_id === projectId)
  )
}

export function accessIdentityChanged(
  previous: SchemaFinanceAccessOut | null,
  next: SchemaFinanceAccessOut,
): boolean {
  if (!previous) return false
  return (
    canonicalJson([
      previous.project_id,
      previous.workspace_ref,
      previous.generation,
      previous.backend_key,
    ]) !==
    canonicalJson([next.project_id, next.workspace_ref, next.generation, next.backend_key])
  )
}

export function approvedReportingDefaultQuery(
  value: FinanceQuery,
  reportingDefaults: unknown,
): FinanceQuery | null {
  const defaults = object(reportingDefaults)
  if (
    ['cash', 'accrual'].includes(text(defaults.recognition_basis)) &&
    ['transaction', 'posting', 'issue', 'cash'].includes(text(defaults.date_basis)) &&
    (defaults.recognition_basis !== value.recognition_basis ||
      defaults.date_basis !== value.date_basis)
  ) {
    return {
      ...value,
      recognition_basis: defaults.recognition_basis as FinanceQuery['recognition_basis'],
      date_basis: defaults.date_basis as FinanceQuery['date_basis'],
      offset: 0,
    }
  }
  return null
}

const ANALYSIS_STATE_LABELS: Record<string, string> = {
  awaiting_agent: 'Awaiting review',
  claimed: 'Review queued',
  'run-created': 'Review queued',
  'run-blocked': 'Review needs attention',
  'run-aborted': 'Review stopped',
  completed_unpublished: 'Review awaiting publication',
  run_unavailable: 'Review status unavailable',
  responded: 'Review awaiting publication',
  failed: 'Review failed',
  ignored: 'Review dismissed',
  claim_expired: 'Review timed out',
  historical_access: 'Previous project data',
  historical_source: 'Previous review · data changed',
  source_unavailable: 'Original data unavailable · request a new review',
  result_unavailable: 'Review result unavailable',
}

export function analysisStatusText(
  pendingAnalysis: { inFlight: boolean } | undefined,
  analysis: SchemaFinanceContentOut | null,
  selectedRequest: Record<string, unknown> | null,
): string {
  if (pendingAnalysis)
    return pendingAnalysis.inFlight
      ? 'Submitting original analysis request…'
      : 'Analysis request submission is unverified'
  const state = analysis?.state
  if (state === 'current') return 'Review complete'
  if (state === 'stale') return 'Previous review · data changed'
  if (state === 'run-started')
    return selectedRequest?.run_plan_id ? 'Review in progress' : 'Preparing review'
  return (
    ANALYSIS_STATE_LABELS[state || ''] ||
    (selectedRequest ? 'Checking review status' : 'No review requested')
  )
}

export function financeStatusMessage(code: string): string {
  if (code === 'storage_owner_mismatch')
    return "These Finance files belong to another project. Restore this project's matching files from a verified backup, then refresh. No existing records were replaced."
  if (code === 'atomic_publication_unavailable')
    return 'Project Finance data could not be safely initialized. Repair the local StackOS installation, then refresh. Existing files are preserved.'
  if (
    [
      'migration_required',
      'legacy_access_corrupt',
      'legacy_history_requires_recovery',
      'legacy_project_identity_ambiguous',
      'legacy_root_changed',
      'legacy_root_overlap',
      'legacy_root_shared',
      'legacy_mapping_changed',
      'legacy_source_changed',
      'migration_too_large',
    ].includes(code)
  )
    return 'Existing Finance data needs a one-time migration or repair before this project can open it. Ask an agent to inspect the existing source records and project ownership, then refresh. No existing records were replaced.'
  if (['not_configured', 'storage_missing', 'storage_metadata_missing'].includes(code))
    return 'Project Finance data is missing. Restore a verified backup if records already exist, then refresh. No existing records were replaced.'
  if (
    [
      'corrupt_workspace',
      'storage_metadata_corrupt',
      'publication_metadata_corrupt',
      'storage_custody_requires_repair',
      'storage_requires_repair',
      'storage_not_ready',
      'unreadable_or_invalid_workspace',
    ].includes(code)
  )
    return 'Project Finance data needs repair. Preserve the existing files and repair the records or restore a verified backup, then refresh. No existing records were replaced.'
  if (
    [
      'root_changed',
      'storage_identity_mismatch',
      'unsafe_storage_metadata',
      'unsafe_storage_alias',
      'unsafe_storage_lock',
      'unsafe_or_changing_storage',
      'storage_lock_changed',
      'storage_changed',
      'storage_publication_incomplete',
      'storage_publication_conflict',
      'storage_outcome_unknown',
    ].includes(code)
  )
    return 'Project Finance storage could not be safely verified. Check the existing records and project ownership, or restore a verified backup, then refresh. No existing records were replaced.'
  const messages: Record<string, string> = {
    unreadable: 'Project Finance data cannot be read. Check local file permissions, then refresh.',
    unsupported_version:
      'Project Finance data uses an unsupported version. Use a compatible StackOS version and preserve the existing files.',
    denied: 'Project Finance data access was denied. Check local permissions, then refresh.',
    access_denied: 'Project Finance data access was denied. Check local permissions, then refresh.',
    invalid_root:
      'Project Finance storage could not be safely read. Check local permissions and preserve the existing files, then refresh.',
    writer_busy:
      'Project Finance data is busy. Wait for the current write or backup to finish, then refresh.',
  }
  return Object.prototype.hasOwnProperty.call(messages, code)
    ? messages[code]!
    : 'Project Finance data is unavailable. Refresh or check the local storage.'
}
