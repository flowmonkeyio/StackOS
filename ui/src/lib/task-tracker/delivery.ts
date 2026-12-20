import type { TaskDeliveryStateOutAllowed_actions, TaskDeliveryStateOutStatus } from '@/api'
import { isTerminalTrackerStatus } from './status'

export type DeliveryAction = TaskDeliveryStateOutAllowed_actions

export interface TaskDeliveryState {
  status: `${TaskDeliveryStateOutStatus}`
  handoff_id?: string | null
  allowed_actions?: DeliveryAction[] | null
  ticketKey: string | null
  reason: string | null
  stop_context?: TaskDeliveryStopContext | null
}

const causes = {
  unknown: 'Cause not recorded', no_ready_work: 'No ticket is ready',
  candidate_validation: 'Candidate validation failed', native_failure: 'Native invocation failed',
  output_validation: 'Output validation failed', agent_blocked: 'Required work is blocked',
  agent_failed: 'Agent reported failure', repair_limit: 'Automatic repair limit reached',
  workflow_changed: 'Workflow occurrence changed', execution_requirement: 'Execution requirement unavailable',
}
const facts = {
  explicit_blocker: 'explicit blockers', dependency_wait: 'unresolved dependencies',
  non_pending_work: 'unfinished work is not pending', containment_wait: 'unfinished contained work',
}
const actions = {
  reconcile_prerequisites: 'Reconcile prerequisites', inspect_retained_evidence: 'Inspect retained evidence',
  reconcile_candidate: 'Reconcile the candidate', resolve_blocker: 'Resolve the blocker',
}
const conditions = {
  prerequisites_ready: 'Prerequisites must be ready before an authorized handoff.',
  explicit_rehandoff: 'Resume requires explicit reconciliation and an authorized handoff.',
  valid_candidate: 'Resume requires a validated candidate and an authorized handoff.',
}
export interface TaskDeliveryStopContext {
  code: keyof typeof causes
  phase: 'delivery' | 'review' | null
  facts: (keyof typeof facts)[]
  evidence_refs: string[]
  next_owner: 'main_agent' | 'operator' | null
  next_action: keyof typeof actions | null
  resume_condition: keyof typeof conditions | null
}

function stopContext(value: unknown): TaskDeliveryStopContext | null {
  if (!isRecord(value) || typeof value.code !== 'string' || !Object.hasOwn(causes, value.code)) return null
  const optional = (key: string) => typeof value[key] === 'string' ? value[key] : null
  const phase = optional('phase'), owner = optional('next_owner')
  const action = optional('next_action'), condition = optional('resume_condition')
  const items = (key: string, limit: number) => Array.isArray(value[key]) ? value[key].slice(0, limit).filter((item): item is string => typeof item === 'string') : []
  const why = items('facts', 4), refs = items('evidence_refs', 8)
  if ((phase !== null && !['delivery', 'review'].includes(phase))
    || (owner !== null && !['main_agent', 'operator'].includes(owner))
    || (action !== null && !Object.hasOwn(actions, action))
    || (condition !== null && !Object.hasOwn(conditions, condition))
    || why.some(item => !Object.hasOwn(facts, item))
    || refs.some(item => item.length > 160 || !/^tracker-ticket:[1-9][0-9]*:[1-9][0-9]*(?::attempt:[1-9][0-9]*:(?:delivery|review))?$/.test(item))) return null
  return { code: value.code, phase, facts: why, evidence_refs: refs, next_owner: owner, next_action: action, resume_condition: condition } as TaskDeliveryStopContext
}

export function stopContextReason(context: TaskDeliveryStopContext): string {
  return `${causes[context.code]}${context.facts.length ? `: ${context.facts.map(fact => facts[fact]).join(', ')}` : ''}.`
}
export function stopContextAction(context: TaskDeliveryStopContext): string | null {
  if (!context.next_action) return null
  const owner = context.next_owner === 'main_agent' ? 'Main agent' : context.next_owner === 'operator' ? 'Operator' : null
  return `${owner ? `${owner}: ` : ''}${actions[context.next_action]}.`
}
export function stopContextResume(context: TaskDeliveryStopContext): string | null {
  return context.resume_condition ? conditions[context.resume_condition] : null
}

/** The server projects persisted handoff identity, including historical records. */
type DeliveryTask = { delivery?: (Omit<TaskDeliveryState, 'stop_context'> & { stop_context?: unknown }) | null }

export function isAutomaticDeliveryTask(task: DeliveryTask | null | undefined): boolean {
  return taskDeliveryState(task) !== null
}

/** A historical automated handoff still owns usage, even during manual work. */
export function deliveryControlStatus(status: string, delivery?: { status: string } | null) {
  if (isTerminalTrackerStatus(status)) return null
  const value = delivery?.status
  return value === 'manual' || value === 'paused' || value === 'pausing' ? value : null
}

/** Execution state is separate from the task and workflow lifecycle. */
export function taskDeliveryState(task: DeliveryTask | null | undefined): TaskDeliveryState | null {
  if (!task?.delivery) return null
  const { stop_context: raw, ...delivery } = task.delivery
  const context = delivery.status === 'stopped' ? stopContext(raw) : null
  const reason = ['stopped', 'manual', 'paused', 'pausing'].includes(delivery.status) ? safeReason(delivery.reason) : null
  return { ...delivery, reason, ...(context ? { stop_context: context } : {}) }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function nonemptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0
}

function safeReason(value: unknown): string | null {
  // Preserve the server's TaskDeliveryStateOut.safe_reason privacy boundary.
  return nonemptyString(value) ? value.trim().replace(
    /https?:\/\/[^\s'"<>]+|(?<quote>['"])(?:file:\/+|[A-Za-z]:[\\/]|\/|\\\\)(?:(?!\k<quote>)[^\r\n<>])*\k<quote>|(?<![\w/])(?:file:\/+|[A-Za-z]:[\\/]|\\\\)[^\s'"<>]+|(?<![\w:/])\/[^\s'"<>]+/gi,
    path => {
      if (/^https?:\/\//i.test(path)) return path
      if (path.startsWith('"') || path.startsWith("'")) return `${path[0]}[local path]${path[0]}`
      return '[local path]' + (path.match(/[.,;:!?)\]}]+$/)?.[0] ?? '')
    },
  ).slice(0, 500) : null
}
