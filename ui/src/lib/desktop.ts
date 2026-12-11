/**
 * Typed, feature-detected bridge to the Electron desktop shell.
 *
 * The shell injects `window.stackosDesktop` (see desktop/src/preload.js). It is
 * present ONLY inside the packaged app — in a plain browser the global is
 * undefined, so every accessor here guards with `isDesktopShell()` and returns
 * `null` rather than throwing. UI surfaces should hide shell-only affordances
 * (restart service, install/repair, run doctor, updates) when not in the shell.
 */

import type { components } from '@/api'

type ApiHealthResponse = components['schemas']['HealthResponse']
type ApiHostMcpAgentExecution = components['schemas']['HostMcpAgentExecutionOut']
type ApiHostMcpStatusItem = components['schemas']['HostMcpStatusItemOut']

export type DesktopAvailability = components['schemas']['DesktopAvailabilityOut']
export type DesktopAuthSession = components['schemas']['AuthSessionResponse']

export type DesktopHealth = Partial<Omit<ApiHealthResponse, 'db_status'>> & {
  db_status?: `${ApiHealthResponse['db_status']}` | string
  [key: string]: unknown
}

export interface DesktopTaskNotice {
  projectId: number
  taskId: number
  taskKey: string
  revision: number
  title: string
  body: string
  tone: 'success' | 'warning' | 'danger'
  actionLabel: string
  nativeStatus: 'system-controlled' | 'unsupported' | 'failed'
}

export interface DesktopStatus {
  health?: DesktopHealth | null
  command?: { mode?: string; [key: string]: unknown } | null
  payload?: { name?: string; version?: string; buildId?: string; builtAt?: string } | null
  notifications?: { status?: string; [key: string]: unknown } | null
  [key: string]: unknown
}

export type DesktopAgentExecutionCapabilities = Omit<
  ApiHostMcpAgentExecution,
  | 'sandboxes'
  | 'review_sandbox'
  | 'recommended_model'
  | 'reasoning_efforts'
  | 'managed_execution'
  | 'mcp_routing'
  | 'preparation_context_reuse'
  | 'runnable'
  | 'cli_version'
  | 'catalog_source'
  | 'probe_status'
  | 'runtime_checked_at'
  | 'model_access'
> & {
  sandboxes: Array<`${ApiHostMcpAgentExecution['sandboxes'][number]}`>
  review_sandbox: `${NonNullable<ApiHostMcpAgentExecution['review_sandbox']>}` | null
  recommended_model?: ApiHostMcpAgentExecution['recommended_model']
  /** Verified effort choices per explicit model; absent models use native defaults. */
  reasoning_efforts?: ApiHostMcpAgentExecution['reasoning_efforts']
  /** Whether accepted native work can be owned and retired by StackOS. */
  managed_execution?: ApiHostMcpAgentExecution['managed_execution']
  mcp_routing?: `${ApiHostMcpAgentExecution['mcp_routing']}`
  preparation_context_reuse?: ApiHostMcpAgentExecution['preparation_context_reuse']
  runnable?: `${ApiHostMcpAgentExecution['runnable']}`
  cli_version?: ApiHostMcpAgentExecution['cli_version']
  catalog_source?: `${ApiHostMcpAgentExecution['catalog_source']}`
  probe_status?: `${ApiHostMcpAgentExecution['probe_status']}`
  runtime_checked_at?: ApiHostMcpAgentExecution['runtime_checked_at']
  model_access: `${ApiHostMcpAgentExecution['model_access']}`
}

export type DesktopMcpHostStatus = {
  host_key: ApiHostMcpStatusItem['host_key']
} & Partial<
  Omit<
    ApiHostMcpStatusItem,
    | 'host_key'
    | 'status'
    | 'connection_state'
    | 'setup_policy'
    | 'status_label'
    | 'agent_execution'
  >
> & {
  status?: `${ApiHostMcpStatusItem['status']}` | string
  connection_state?: `${NonNullable<ApiHostMcpStatusItem['connection_state']>}`
  status_label?: string | null
  setup_policy?: `${NonNullable<ApiHostMcpStatusItem['setup_policy']>}`
  target?: { kind: string; [key: string]: string } | null
  targets?: Array<{ kind: string; [key: string]: string }>
  // Optional for older native shells/daemons that predate the shared catalog.
  agent_execution?: DesktopAgentExecutionCapabilities
  [key: string]: unknown
}

export interface DesktopDoctorParsed {
  ok: boolean
  code: number
  checks?: Record<string, unknown>
  info?: {
    mcp_hosts?: DesktopMcpHostStatus[]
    [key: string]: unknown
  }
}

export interface DesktopCommandResult {
  ok: boolean
  code?: number
  message?: string
  detail?: unknown
  [key: string]: unknown
}

export interface DesktopDoctorResult extends DesktopCommandResult {
  parsed?: DesktopDoctorParsed | null
  readiness?: unknown
}

export interface DesktopHostStatusesResult extends DesktopCommandResult {
  items: DesktopMcpHostStatus[]
  parsed?: {
    ok: boolean
    status: string
    hosts: DesktopMcpHostStatus[]
  } | null
}

export interface DesktopUpdateState {
  enabled?: boolean
  status: string
  reason?: string | null
  progress?: { percent?: number; [key: string]: unknown } | null
  updateInfo?: unknown
  lastError?: string | null
  updateUrl?: string | null
  [key: string]: unknown
}

export interface DesktopUpdateResult extends DesktopCommandResult {
  state?: DesktopUpdateState
  updateInfo?: unknown
  reason?: string
}

export interface DesktopBackupResult {
  ok: boolean
  status: 'completed' | 'cancelled' | 'partial' | 'failed'
  message: string
  code?: string
  outputPath?: string
}

export type DesktopBackupAction =
  | 'setupBackups'
  | 'openBackupFolder'
  | 'exportLatestBackup'
  | 'exportRecoveryKey'
  | 'restoreBackup'

interface DesktopBridge {
  onTaskNotice?(listener: (notice: DesktopTaskNotice) => void): () => void
  openNotificationTask?(target: Pick<DesktopTaskNotice, 'projectId' | 'taskId' | 'taskKey'>): Promise<DesktopCommandResult>
  openAccount?(flow: 'register' | 'recover'): Promise<void>
  status(): Promise<DesktopStatus>
  installOrRepair(): Promise<DesktopCommandResult>
  restartService(): Promise<DesktopCommandResult>
  runDoctor(): Promise<DesktopDoctorResult>
  hostStatuses(options?: { includeModels: boolean }): Promise<DesktopHostStatusesResult>
  checkForUpdates(): Promise<DesktopUpdateResult>
  downloadUpdate(): Promise<DesktopUpdateResult>
  installUpdate(): Promise<DesktopUpdateResult>
  updateState(): Promise<DesktopUpdateState>
  setupBackups?(): Promise<DesktopBackupResult>
  openBackupFolder?(): Promise<DesktopBackupResult>
  exportLatestBackup?(): Promise<DesktopBackupResult>
  exportRecoveryKey?(): Promise<DesktopBackupResult>
  restoreBackup?(): Promise<DesktopBackupResult>
}

function bridge(): DesktopBridge | null {
  if (typeof window === 'undefined') return null
  const candidate = (window as unknown as { stackosDesktop?: Partial<DesktopBridge> }).stackosDesktop
  if (!candidate || typeof candidate.status !== 'function') return null
  return candidate as DesktopBridge
}

/** True when running inside the packaged Electron shell (not a browser). */
export function isDesktopShell(): boolean {
  return bridge() !== null
}

async function safe<T>(fn: (b: DesktopBridge) => Promise<T>): Promise<T | null> {
  const b = bridge()
  if (!b) return null
  try {
    return await fn(b)
  } catch {
    return null
  }
}

function hasBackupAction(action: DesktopBackupAction): boolean {
  return typeof bridge()?.[action] === 'function'
}

function runBackupAction(action: DesktopBackupAction): Promise<DesktopBackupResult | null> {
  return safe((b) => b[action]?.() ?? Promise.resolve(null))
}

export const desktop = {
  onTaskNotice: (listener: (notice: DesktopTaskNotice) => void): (() => void) => bridge()?.onTaskNotice?.(listener) ?? (() => {}),
  openNotificationTask: (target: Pick<DesktopTaskNotice, 'projectId' | 'taskId' | 'taskKey'>) =>
    safe((b) => b.openNotificationTask?.(target) ?? Promise.resolve({ ok: false })),
  isShell: isDesktopShell,
  openAccount: (flow: 'register' | 'recover') => safe((b) => b.openAccount ? b.openAccount(flow) : Promise.reject(new Error('Account browser navigation is unavailable.'))),
  status: () => safe((b) => b.status()),
  installOrRepair: () => safe((b) => b.installOrRepair()),
  restartService: () => safe((b) => b.restartService()),
  runDoctor: () => safe((b) => b.runDoctor()),
  hostStatuses: (options?: { includeModels: boolean }) => safe((b) => b.hostStatuses(options)),
  checkForUpdates: () => safe((b) => b.checkForUpdates()),
  downloadUpdate: () => safe((b) => b.downloadUpdate()),
  installUpdate: () => safe((b) => b.installUpdate()),
  updateState: () => safe((b) => b.updateState()),
  hasBackupAction,
  setupBackups: () => runBackupAction('setupBackups'),
  openBackupFolder: () => runBackupAction('openBackupFolder'),
  exportLatestBackup: () => runBackupAction('exportLatestBackup'),
  exportRecoveryKey: () => runBackupAction('exportRecoveryKey'),
  restoreBackup: () => runBackupAction('restoreBackup'),
}
