// Shared connected-computer wire types derived from generated OpenAPI schemas.
import type { components } from '@/api'

type ApiConnectionStatus = components['schemas']['LocalRuntimeConnectionStatusOut']
type ApiUnresolvedTask = components['schemas']['LocalRuntimeUnresolvedTaskOut']
type ApiListOut = components['schemas']['LocalRuntimeListOut']
type ApiAuthorizeOut = components['schemas']['LocalRuntimeAuthorizeOut']
type ApiReconcileOut = components['schemas']['LocalRuntimeReconcileOut']

export type LocalRuntimeConnectionStatus = ApiConnectionStatus
export type UnresolvedDeliveryTask = ApiUnresolvedTask
export type ConnectedComputerStatus = `${ApiConnectionStatus['status']}`
export type ConnectedComputerState = `${ApiConnectionStatus['connection_state']}`
export type ConnectedComputerLastKnownState =
  `${NonNullable<ApiConnectionStatus['last_known_state']>}`
export type LocalRuntimeAuthorizeResponse = Omit<ApiAuthorizeOut, 'status'> & {
  status: `${ApiAuthorizeOut['status']}`
}

export type ConnectedComputer = Omit<
  ApiConnectionStatus,
  | 'project_id'
  | 'user_id'
  | 'environment_id'
  | 'server_url'
  | 'expires_at'
  | 'status'
  | 'connection_state'
  | 'needs_attention'
  | 'last_seen_at'
  | 'invocation_id'
  | 'last_known_state'
  | 'needed_action'
  | 'unresolved_tasks'
> & {
  project_id?: ApiConnectionStatus['project_id']
  user_id?: ApiConnectionStatus['user_id']
  environment_id?: ApiConnectionStatus['environment_id']
  server_url?: ApiConnectionStatus['server_url']
  expires_at?: ApiConnectionStatus['expires_at']
  status: ConnectedComputerStatus
  connection_state: ConnectedComputerState
  needs_attention?: ApiConnectionStatus['needs_attention']
  last_seen_at?: ApiConnectionStatus['last_seen_at']
  invocation_id?: ApiConnectionStatus['invocation_id']
  last_known_state?: ConnectedComputerLastKnownState | null
  needed_action?: ApiConnectionStatus['needed_action']
  unresolved_tasks?: UnresolvedDeliveryTask[]
}

export type LocalRuntimeListResponse = Omit<ApiListOut, 'items'> & {
  items: ConnectedComputer[]
}

export type LocalRuntimeReconcileResponse = ApiReconcileOut
