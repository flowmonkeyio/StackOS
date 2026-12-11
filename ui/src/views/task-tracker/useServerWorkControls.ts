import { onScopeDispose, ref, type Ref } from 'vue'
import type { components } from '@/api'
import {
  computerStatusLabel,
  useConnectedComputers,
} from '@/composables/useConnectedComputers'
import { ApiError, formatApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import type {
  ConnectedComputer,
  LocalRuntimeReconcileResponse,
  UnresolvedDeliveryTask,
} from '@/lib/localRuntime'

type StartDeliveryEnvelope = components['schemas']['WriteEnvelope_TrackerStartDeliveryOut_']
type TrackerMutationEnvelope = components['schemas']['WriteEnvelope_TrackerMutationOut_']
import { taskDeliveryState } from '@/lib/task-tracker/delivery'
import type { TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'
import type { TaskPriority } from './taskPriority'

export { computerStatusLabel }
export type { ConnectedComputer, UnresolvedDeliveryTask }

export interface UnresolvedDeliveryTarget {
  connection_id: string
  task_key: string
  handoff_id: string | null
  invocation_id: string | null
  needed_action: string | null
}

export interface CreateManualTaskDraft {
  key: string
  title: string
  goal: string
  description: string
  priority_key: TaskPriority
  create_default_ticket: boolean
}

export interface InlineDeliveryAgentsDraft {
  deliveryName: string
  deliveryInstructions: string
  reviewName: string
  reviewInstructions: string
}

export interface InlineCodexAgentPayload {
  name: string
  instructions: string
  host_key: 'codex'
}

export type InlineDeliveryAgentsValidation =
  | { state: 'empty'; valid: true; error: null; payload: null }
  | {
      state: 'valid'
      valid: true
      error: null
      payload: {
        delivery_agent: InlineCodexAgentPayload
        review_agent: InlineCodexAgentPayload
      }
    }
  | { state: 'invalid'; valid: false; error: string; payload: null }

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isNonEmptyRecord(value: unknown): value is Record<string, unknown> {
  return isRecord(value) && Object.keys(value).length > 0
}

export function emptyInlineDeliveryAgentsDraft(): InlineDeliveryAgentsDraft {
  return {
    deliveryName: '',
    deliveryInstructions: '',
    reviewName: '',
    reviewInstructions: '',
  }
}

export function hasRetainedDeliveryAgents(task: TrackerTask): boolean {
  const delivery = isRecord(task.metadata_json?.delivery) ? task.metadata_json.delivery : null
  if (
    delivery &&
    (isNonEmptyRecord(delivery.agents) ||
      isNonEmptyRecord(delivery.delivery_agent) ||
      isNonEmptyRecord(delivery.review_agent))
  ) {
    return true
  }
  return taskDeliveryState(task) !== null
}

export function allowsInlineDeliveryAgents(task: TrackerTask, serverMode: boolean): boolean {
  return serverMode && task.source_kind !== 'workflow' && !hasRetainedDeliveryAgents(task)
}

export function validateInlineDeliveryAgents(
  draft: InlineDeliveryAgentsDraft,
): InlineDeliveryAgentsValidation {
  const rawValues = [
    draft.deliveryName,
    draft.deliveryInstructions,
    draft.reviewName,
    draft.reviewInstructions,
  ]
  if (rawValues.every((value) => value.length === 0)) {
    return { state: 'empty', valid: true, error: null, payload: null }
  }
  const deliveryName = draft.deliveryName.trim()
  const deliveryInstructions = draft.deliveryInstructions.trim()
  const reviewName = draft.reviewName.trim()
  const reviewInstructions = draft.reviewInstructions.trim()
  if (!deliveryName || !deliveryInstructions || !reviewName || !reviewInstructions) {
    return {
      state: 'invalid',
      valid: false,
      error:
        'Enter a name and instructions for both delivery and review agents, or leave all four fields blank.',
      payload: null,
    }
  }
  if (deliveryName === reviewName) {
    return {
      state: 'invalid',
      valid: false,
      error: 'Delivery and review agent names must be distinct.',
      payload: null,
    }
  }
  return {
    state: 'valid',
    valid: true,
    error: null,
    payload: {
      delivery_agent: {
        name: deliveryName,
        instructions: deliveryInstructions,
        host_key: 'codex',
      },
      review_agent: {
        name: reviewName,
        instructions: reviewInstructions,
        host_key: 'codex',
      },
    },
  }
}

function isPositiveSafeInt(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0
}

function nonEmptyText(value: unknown): string | null {
  return typeof value === 'string' && value.trim().length > 0 ? value.trim() : null
}

export type WorkflowDeliveryScopeResult =
  | { ok: true; run_plan_id: number; step_id: string }
  | { ok: false; reason: 'missing' | 'ambiguous' | 'invalid_retained'; message: string }

interface WorkflowStepMirrorEntry {
  stepId: string
  ticket: TrackerTicket
}

function canonicalWorkflowStepMirrors(
  task: TrackerTask,
  runPlanId: number,
  tickets: TrackerTicket[],
): WorkflowStepMirrorEntry[] {
  const mirrors: WorkflowStepMirrorEntry[] = []
  for (const ticket of tickets) {
    if (
      ticket.project_id !== task.project_id ||
      ticket.task_key !== task.key ||
      ticket.source_kind !== 'workflow' ||
      ticket.parent_ticket_id !== null ||
      ticket.parent_ticket_key !== null ||
      ticket.run_plan_id !== runPlanId ||
      !isPositiveSafeInt(ticket.run_plan_step_id)
    ) {
      continue
    }
    const stepId = nonEmptyText(ticket.source_json?.step_id)
    if (!stepId) continue
    mirrors.push({ stepId, ticket })
  }
  return mirrors
}

function hasBlockerReason(ticket: TrackerTicket): boolean {
  return ticket.blocker_reason !== null && ticket.blocker_reason !== undefined
}

function isRunningWorkflowStepMirror(ticket: TrackerTicket): boolean {
  // stackos/repositories/tracker/mirrors.py maps both RUNNING and BLOCKED steps
  // to status 'in-progress', setting a non-null blocker_reason whenever BLOCKED
  // (including preserved whitespace-only errors) and clearing blocker_reason to
  // null whenever a step is RUNNING.
  return ticket.status === 'in-progress' && !hasBlockerReason(ticket)
}

function isBlockedWorkflowStepMirror(ticket: TrackerTicket): boolean {
  return ticket.status === 'in-progress' && hasBlockerReason(ticket)
}

function selectRunningWorkflowStepMirror(
  runPlanId: number,
  mirrors: WorkflowStepMirrorEntry[],
): WorkflowDeliveryScopeResult {
  const runningMirrors = mirrors.filter((entry) => isRunningWorkflowStepMirror(entry.ticket))
  if (runningMirrors.length === 0) {
    const hasBlockedMirror = mirrors.some((entry) => isBlockedWorkflowStepMirror(entry.ticket))
    return {
      ok: false,
      reason: 'missing',
      message: hasBlockedMirror
        ? 'Workflow delivery requires a running (unblocked) workflow step before starting delivery. Resolve the blocked workflow step and reclaim it first.'
        : 'Workflow delivery requires one running (in-progress) workflow step before starting delivery.',
    }
  }
  if (runningMirrors.length > 1) {
    return {
      ok: false,
      reason: 'ambiguous',
      message:
        'Workflow delivery scope is ambiguous because multiple workflow steps are running. Resolve the active workflow step before starting delivery.',
    }
  }
  return { ok: true, run_plan_id: runPlanId, step_id: runningMirrors[0]!.stepId }
}

export function resolveWorkflowDeliveryScope(
  task: TrackerTask,
  tickets: TrackerTicket[],
): WorkflowDeliveryScopeResult {
  const sourcePlanId = task.source_json?.run_plan_id
  const delivery = isRecord(task.metadata_json?.delivery) ? task.metadata_json?.delivery : null
  const hasRetainedScope = Boolean(
    delivery && (delivery.run_plan_id != null || delivery.step_id != null),
  )
  if (hasRetainedScope && delivery) {
    const retainedPlanId = delivery.run_plan_id
    const retainedStepId = nonEmptyText(delivery.step_id)
    if (
      !isPositiveSafeInt(retainedPlanId) ||
      !retainedStepId ||
      (isPositiveSafeInt(sourcePlanId) && retainedPlanId !== sourcePlanId)
    ) {
      return {
        ok: false,
        reason: 'invalid_retained',
        message:
          'Workflow delivery scope on this task is incomplete or mismatched. Refresh or reconcile the workflow task before starting delivery.',
      }
    }
    const mirrors = canonicalWorkflowStepMirrors(task, retainedPlanId, tickets)
    const retainedMatches = mirrors.filter((entry) => entry.stepId === retainedStepId)
    if (retainedMatches.length > 1) {
      return {
        ok: false,
        reason: 'ambiguous',
        message:
          'Workflow delivery scope is ambiguous because multiple workflow step mirrors share the retained step. Refresh or reconcile the workflow task before starting delivery.',
      }
    }
    const retainedMirror = retainedMatches[0] ?? null
    if (retainedMirror && isRunningWorkflowStepMirror(retainedMirror.ticket)) {
      return { ok: true, run_plan_id: retainedPlanId, step_id: retainedStepId }
    }
    const rawStatus = nonEmptyText(delivery.status)
    const projectedStatus = taskDeliveryState(task)?.status ?? null
    const activeDelivery =
      rawStatus === 'queued' ||
      rawStatus === 'running' ||
      projectedStatus === 'queued' ||
      projectedStatus === 'running'
    const needsAttention =
      delivery.needs_attention === true ||
      nonEmptyText(delivery.uncertain_invocation) !== null ||
      taskDeliveryState(task)?.needsAttention === true
    const resumableStatus =
      !activeDelivery &&
      !needsAttention &&
      (rawStatus === 'stopped' ||
        rawStatus === 'complete' ||
        (rawStatus === null && (projectedStatus === 'stopped' || projectedStatus === 'complete')))
    if (retainedMirror && retainedMirror.ticket.status === 'complete' && resumableStatus) {
      return selectRunningWorkflowStepMirror(retainedPlanId, mirrors)
    }
    if (retainedMirror && isBlockedWorkflowStepMirror(retainedMirror.ticket)) {
      return {
        ok: false,
        reason: 'invalid_retained',
        message: `Retained workflow step "${retainedStepId}" is blocked and cannot start delivery. Resolve the blocker and reclaim that step before starting delivery.`,
      }
    }
    if (retainedMirror) {
      return {
        ok: false,
        reason: 'invalid_retained',
        message: `Retained workflow step "${retainedStepId}" is currently ${retainedMirror.ticket.status} and is not running. Refresh, reclaim, or reconcile the workflow task before starting delivery.`,
      }
    }
    return {
      ok: false,
      reason: 'invalid_retained',
      message: `Retained workflow step "${retainedStepId}" is not available as a running workflow step on this task. Refresh or reconcile the workflow task before starting delivery.`,
    }
  }
  if (!isPositiveSafeInt(sourcePlanId)) {
    return {
      ok: false,
      reason: 'missing',
      message: 'Workflow delivery requires a linked run plan and running workflow step.',
    }
  }
  return selectRunningWorkflowStepMirror(
    sourcePlanId,
    canonicalWorkflowStepMirrors(task, sourcePlanId, tickets),
  )
}

function isClientRejection(cause: unknown): boolean {
  return cause instanceof ApiError && cause.status >= 400 && cause.status < 500 && cause.status !== 408
}

export function useServerWorkControls(options: {
  projectId: Readonly<Ref<number>>
  enabled: () => boolean
  serverMode?: () => boolean
  catalogueMode?: () => boolean
  currentScope: () => boolean
  refreshBoard: () => Promise<boolean>
  refreshTaskDetail: (taskKey: string) => Promise<void>
  hasTaskKey: (taskKey: string) => boolean
}) {
  const computerState = useConnectedComputers({
    projectId: options.projectId,
    enabled: options.enabled,
    isCurrentScope: () => options.currentScope(),
    fallbackError: 'Could not load connected computers.',
  })
  const {
    computers,
    loading: computersLoading,
    loaded: computersLoaded,
    error: computersError,
    computerOptions,
    selectedConnectionId,
    refresh: refreshComputers,
  } = computerState

  const creating = ref(false)
  const createError = ref<string | null>(null)
  const createUncertain = ref(false)

  const startingDelivery = ref(false)
  const deliveryError = ref<string | null>(null)
  const deliveryNotice = ref<string | null>(null)

  const stoppingDelivery = ref(false)
  const stopError = ref<string | null>(null)
  const stopNotice = ref<string | null>(null)

  const reconciling = ref(false)
  const reconcileError = ref<string | null>(null)
  const reconcileNotice = ref<string | null>(null)

  let scopeGeneration = 0
  let taskActionGeneration = 0
  let activeTaskKey = ''
  let createController: AbortController | null = null
  let deliveryController: AbortController | null = null
  let stopController: AbortController | null = null
  let reconcileController: AbortController | null = null

  function isServerMode(): boolean {
    return Boolean(options.serverMode ? options.serverMode() : options.catalogueMode?.())
  }

  function stillInScope(gen: number, projectId: number): boolean {
    return gen === scopeGeneration && options.enabled() && options.currentScope() && options.projectId.value === projectId
  }

  function clearCreateFeedback(): void {
    createError.value = null
    createUncertain.value = false
  }

  function syncTask(taskKey: string): void {
    if (taskKey === activeTaskKey) return
    activeTaskKey = taskKey
    taskActionGeneration += 1
    deliveryController?.abort()
    deliveryController = null
    stopController?.abort()
    stopController = null
    reconcileController?.abort()
    reconcileController = null
    selectedConnectionId.value = ''
    startingDelivery.value = false
    deliveryError.value = null
    deliveryNotice.value = null
    stoppingDelivery.value = false
    stopError.value = null
    stopNotice.value = null
    reconciling.value = false
    reconcileError.value = null
    reconcileNotice.value = null
  }

  function reset(): void {
    scopeGeneration += 1
    taskActionGeneration += 1
    activeTaskKey = ''
    createController?.abort()
    createController = null
    deliveryController?.abort()
    deliveryController = null
    stopController?.abort()
    stopController = null
    reconcileController?.abort()
    reconcileController = null
    computerState.reset()
    creating.value = false
    createError.value = null
    createUncertain.value = false
    startingDelivery.value = false
    deliveryError.value = null
    deliveryNotice.value = null
    stoppingDelivery.value = false
    stopError.value = null
    stopNotice.value = null
    reconciling.value = false
    reconcileError.value = null
    reconcileNotice.value = null
  }

  function unresolvedForTask(task: TrackerTask | null): UnresolvedDeliveryTarget[] {
    if (!task) return []
    const matches: UnresolvedDeliveryTarget[] = []
    const seenConnections = new Set<string>()
    for (const computer of computers.value) {
      seenConnections.add(computer.connection_id)
      for (const entry of computer.unresolved_tasks ?? []) {
        if (entry.task_key !== task.key) continue
        matches.push({
          connection_id: computer.connection_id,
          task_key: entry.task_key,
          handoff_id: entry.handoff_id ?? null,
          invocation_id: entry.invocation_id ?? null,
          needed_action: computer.needed_action ?? null,
        })
      }
    }
    if (matches.length > 0) return matches
    const delivery = isRecord(task.metadata_json?.delivery) ? task.metadata_json?.delivery : null
    if (!delivery || delivery.status !== 'stopped') return []
    const connectionId = nonEmptyText(delivery.connection_id)
    const handoffId = nonEmptyText(delivery.handoff_id)
    const uncertainInvocation = nonEmptyText(delivery.uncertain_invocation)
    if (
      !connectionId ||
      connectionId.length !== 36 ||
      !handoffId ||
      (computersLoaded.value && seenConnections.has(connectionId)) ||
      (delivery.needs_attention !== true && !uncertainInvocation)
    ) {
      return []
    }
    return [
      {
        connection_id: connectionId,
        task_key: task.key,
        handoff_id: handoffId,
        invocation_id: uncertainInvocation,
        needed_action:
          'Confirm the native outcome and that owned work has stopped; reconcile explicitly.',
      },
    ]
  }

  async function createTask(draft: CreateManualTaskDraft): Promise<boolean> {
    if (!options.enabled() || !options.currentScope() || creating.value || createUncertain.value) {
      return false
    }
    const projectId = options.projectId.value
    if (!isPositiveSafeInt(projectId)) return false
    const key = draft.key.trim()
    const title = draft.title.trim()
    const goal = draft.goal.trim()
    const description = draft.description.trim()
    if (!key || key.length > 180) {
      createError.value = 'Enter a task key (1–180 characters).'
      return false
    }
    if (!title || title.length > 500) {
      createError.value = 'Enter a task title (1–500 characters).'
      return false
    }
    const gen = scopeGeneration
    const controller = new AbortController()
    createController = controller
    const timeout = window.setTimeout(
      () => controller.abort(new DOMException('Create task timed out', 'TimeoutError')),
      15000,
    )
    creating.value = true
    createError.value = null
    createUncertain.value = false
    try {
      await callOperation<TrackerMutationEnvelope>(
        'tracker.createTask',
        {
          project_id: projectId,
          key,
          title,
          ...(goal ? { goal } : {}),
          ...(description ? { description } : {}),
          priority_key: draft.priority_key,
          source_kind: 'manual',
          create_default_ticket: draft.create_default_ticket,
        },
        { signal: controller.signal },
      )
      if (!stillInScope(gen, projectId)) return false
      const refreshed = await options.refreshBoard()
      if (!stillInScope(gen, projectId)) return false
      if (!refreshed) {
        createError.value =
          'Task was created, but the board could not refresh. Use Refresh to load the new task.'
        return false
      }
      return true
    } catch (cause) {
      if (!stillInScope(gen, projectId)) return false
      if (isClientRejection(cause)) {
        createError.value = formatApiError(cause, 'Could not create task.')
        return false
      }
      // Uncertain timeout/5xx/network failure: refresh the board instead of auto-retrying with a new key.
      createUncertain.value = true
      createError.value =
        'Task creation could not be confirmed. Refreshing the board to check whether it was created; the request has not been repeated.'
      const refreshed = await options.refreshBoard()
      if (!stillInScope(gen, projectId)) return false
      if (refreshed) {
        if (options.hasTaskKey(key)) {
          createUncertain.value = false
          createError.value = null
          return true
        }
        createUncertain.value = false
        createError.value =
          'The board was refreshed and this task key was not found. Review the form and try again if you still want to create it.'
        return false
      }
      createError.value =
        'Task creation could not be confirmed and the board could not refresh. Refresh the board before trying again; the request has not been repeated.'
      return false
    } finally {
      window.clearTimeout(timeout)
      if (createController === controller) createController = null
      if (stillInScope(gen, projectId)) creating.value = false
    }
  }

  async function refreshUncertainCreate(taskKey: string): Promise<boolean> {
    if (!options.enabled() || !options.currentScope() || creating.value) return false
    const projectId = options.projectId.value
    const gen = scopeGeneration
    const key = taskKey.trim()
    const refreshed = await options.refreshBoard()
    if (!stillInScope(gen, projectId)) return false
    if (!refreshed) {
      createError.value =
        'The board still could not refresh. Refresh the board before submitting again; the request has not been repeated.'
      return false
    }
    if (key && options.hasTaskKey(key)) {
      createUncertain.value = false
      createError.value = null
      return true
    }
    createUncertain.value = false
    createError.value =
      'The board was refreshed and this task key was not found. Review the form and try again if you still want to create it.'
    return false
  }

  async function startDelivery(
    task: TrackerTask,
    tickets: TrackerTicket[],
    inlineAgents?: InlineDeliveryAgentsDraft,
  ): Promise<boolean> {
    if (
      !options.enabled() ||
      !options.currentScope() ||
      startingDelivery.value ||
      stoppingDelivery.value ||
      reconciling.value
    ) {
      return false
    }
    const projectId = options.projectId.value
    if (!isPositiveSafeInt(projectId) || task.project_id !== projectId) return false
    const selected = computers.value.find(
      (item) => item.connection_id === selectedConnectionId.value && item.status === 'authorized',
    )
    if (!selected) {
      deliveryError.value = 'Choose an authorized computer before starting delivery.'
      return false
    }
    if (unresolvedForTask(task).length > 0 || taskDeliveryState(task)?.needsAttention) {
      deliveryError.value = 'Reconcile the uncertain outcome before starting delivery again.'
      return false
    }
    const gen = scopeGeneration
    const taskGen = taskActionGeneration
    const taskKey = task.key
    const sameTask = () => stillInScope(gen, projectId) && taskGen === taskActionGeneration && activeTaskKey === taskKey
    const args: Record<string, unknown> = {
      project_id: projectId,
      task_key: taskKey,
      connection_id: selected.connection_id,
    }
    if (task.source_kind === 'workflow') {
      const workflowScope = resolveWorkflowDeliveryScope(task, tickets)
      if (!workflowScope.ok) {
        deliveryError.value = workflowScope.message
        return false
      }
      args.run_plan_id = workflowScope.run_plan_id
      args.step_id = workflowScope.step_id
    } else if (inlineAgents && allowsInlineDeliveryAgents(task, isServerMode())) {
      const inlineValidation = validateInlineDeliveryAgents(inlineAgents)
      if (!inlineValidation.valid) {
        deliveryError.value = inlineValidation.error
        return false
      }
      if (inlineValidation.payload) {
        args.delivery_agent = inlineValidation.payload.delivery_agent
        args.review_agent = inlineValidation.payload.review_agent
      }
    }
    const controller = new AbortController()
    deliveryController = controller
    const timeout = window.setTimeout(
      () => controller.abort(new DOMException('Start delivery timed out', 'TimeoutError')),
      15000,
    )
    startingDelivery.value = true
    deliveryError.value = null
    deliveryNotice.value = null
    try {
      const response = await callOperation<StartDeliveryEnvelope>(
        'tracker.startDelivery',
        args,
        { signal: controller.signal },
      )
      if (!sameTask()) return false
      deliveryNotice.value = response.data?.message || 'Connected delivery started.'
      await Promise.all([
        options.refreshBoard(),
        options.refreshTaskDetail(taskKey),
        refreshComputers(),
      ])
      return sameTask()
    } catch (cause) {
      if (!sameTask()) return false
      deliveryError.value = formatApiError(cause, 'Could not start connected delivery.')
      if (!isClientRejection(cause)) {
        await Promise.all([
          options.refreshBoard(),
          options.refreshTaskDetail(taskKey),
          refreshComputers(),
        ])
      }
      return false
    } finally {
      window.clearTimeout(timeout)
      if (deliveryController === controller) deliveryController = null
      if (sameTask()) startingDelivery.value = false
    }
  }

  async function stopDelivery(
    task: TrackerTask,
    reason = 'Aborted by operator.',
  ): Promise<boolean> {
    if (
      !options.enabled() ||
      !options.currentScope() ||
      stoppingDelivery.value ||
      startingDelivery.value ||
      reconciling.value
    ) {
      return false
    }
    const projectId = options.projectId.value
    if (!isPositiveSafeInt(projectId) || task.project_id !== projectId) return false
    if (task.source_kind === 'workflow' || typeof task.source_json?.run_plan_id === 'number') {
      stopError.value = 'Workflow-managed tasks must be aborted through their linked run plan.'
      return false
    }
    const trimmedReason = reason.trim() || 'Aborted by operator.'
    const gen = scopeGeneration
    const taskGen = taskActionGeneration
    const taskKey = task.key
    const sameTask = () =>
      stillInScope(gen, projectId) && taskGen === taskActionGeneration && activeTaskKey === taskKey
    const controller = new AbortController()
    stopController = controller
    const timeout = window.setTimeout(
      () => controller.abort(new DOMException('Stop delivery timed out', 'TimeoutError')),
      30000,
    )
    stoppingDelivery.value = true
    stopError.value = null
    stopNotice.value = null
    try {
      await callOperation<TrackerMutationEnvelope>(
        'tracker.rejectTask',
        {
          project_id: projectId,
          task_key: taskKey,
          reason: trimmedReason,
        },
        { signal: controller.signal },
      )
      if (!sameTask()) return false
      stopNotice.value = 'Connected delivery stopped and task rejected.'
      await Promise.all([
        options.refreshBoard(),
        options.refreshTaskDetail(taskKey),
        refreshComputers(),
      ])
      return sameTask()
    } catch (cause) {
      if (!sameTask()) return false
      stopError.value = formatApiError(
        cause,
        'Could not confirm that connected delivery stopped. Refresh to check task status.',
      )
      // Canonical state may already be aborted after an unconfirmed stop (409).
      await Promise.all([
        options.refreshBoard(),
        options.refreshTaskDetail(taskKey),
        refreshComputers(),
      ])
      return false
    } finally {
      window.clearTimeout(timeout)
      if (stopController === controller) stopController = null
      if (sameTask()) stoppingDelivery.value = false
    }
  }

  async function reconcileOutcome(
    task: TrackerTask,
    target: UnresolvedDeliveryTarget,
    confirmedStopped: boolean,
    outcomeNote: string,
  ): Promise<boolean> {
    if (
      !options.enabled() ||
      !options.currentScope() ||
      reconciling.value ||
      startingDelivery.value ||
      stoppingDelivery.value
    ) {
      return false
    }
    const projectId = options.projectId.value
    if (!isPositiveSafeInt(projectId) || task.project_id !== projectId) return false
    if (!confirmedStopped) {
      reconcileError.value = 'Confirm that native work has stopped on this computer before reconciling.'
      return false
    }
    const note = outcomeNote.trim()
    if (!note || note.length > 2000) {
      reconcileError.value = 'Enter an outcome note (1–2000 characters) describing what you inspected.'
      return false
    }
    const handoffId = nonEmptyText(target.handoff_id)
    if (!handoffId || target.connection_id.length !== 36) {
      reconcileError.value = 'Uncertain outcome is missing its handoff or computer identity. Refresh computers and try again.'
      return false
    }
    const invocationId = nonEmptyText(target.invocation_id)
    const gen = scopeGeneration
    const taskGen = taskActionGeneration
    const taskKey = task.key
    const sameTask = () => stillInScope(gen, projectId) && taskGen === taskActionGeneration && activeTaskKey === taskKey
    const controller = new AbortController()
    reconcileController = controller
    const timeout = window.setTimeout(
      () => controller.abort(new DOMException('Reconcile timed out', 'TimeoutError')),
      15000,
    )
    reconciling.value = true
    reconcileError.value = null
    reconcileNotice.value = null
    try {
      await callOperation<LocalRuntimeReconcileResponse>(
        'localRuntime.reconcile',
        {
          project_id: projectId,
          connection_id: target.connection_id,
          task_key: taskKey,
          handoff_id: handoffId,
          invocation_id: invocationId,
          confirmed_stopped: true,
          outcome_note: note,
        },
        { signal: controller.signal },
      )
      if (!sameTask()) return false
      reconcileNotice.value = 'Uncertain outcome reconciled. Review the task before starting new work.'
      await Promise.all([
        options.refreshBoard(),
        options.refreshTaskDetail(taskKey),
        refreshComputers(),
      ])
      return sameTask()
    } catch (cause) {
      if (!sameTask()) return false
      reconcileError.value = formatApiError(cause, 'Could not reconcile uncertain outcome.')
      if (!isClientRejection(cause)) {
        await Promise.all([
          options.refreshBoard(),
          options.refreshTaskDetail(taskKey),
          refreshComputers(),
        ])
      }
      return false
    } finally {
      window.clearTimeout(timeout)
      if (reconcileController === controller) reconcileController = null
      if (sameTask()) reconciling.value = false
    }
  }

  onScopeDispose(reset)

  return {
    computers,
    computersLoading,
    computersLoaded,
    computersError,
    computerOptions,
    selectedConnectionId,
    creating,
    createError,
    createUncertain,
    startingDelivery,
    deliveryError,
    deliveryNotice,
    stoppingDelivery,
    stopError,
    stopNotice,
    reconciling,
    reconcileError,
    reconcileNotice,
    refreshComputers,
    unresolvedForTask,
    createTask,
    refreshUncertainCreate,
    clearCreateFeedback,
    startDelivery,
    stopDelivery,
    reconcileOutcome,
    syncTask,
    reset,
  }
}

export type ServerWorkControls = ReturnType<typeof useServerWorkControls>
