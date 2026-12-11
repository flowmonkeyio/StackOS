import type { components, SchemaAccountOut, SchemaAuthProviderOut } from '@/api'

type ApiCommunicationProfile = components['schemas']['CommunicationProfileOut']
type ApiCommunicationProfilePage = components['schemas']['Page_CommunicationProfileOut_']
type ApiCommunicationTarget = components['schemas']['CommunicationTargetOut']
type ApiCommunicationTargetPage = components['schemas']['Page_CommunicationTargetOut_']
type ApiCommunicationRoute = components['schemas']['CommunicationRouteOut']
type ApiCommunicationRoutePage = components['schemas']['Page_CommunicationRouteOut_']
type ApiCommunicationSurface = components['schemas']['CommunicationSurfaceOut']
type ApiCommunicationSurfacePage = components['schemas']['Page_CommunicationSurfaceOut_']
type ApiIngressEndpoint = components['schemas']['IngressEndpointOut']
type ApiIngressRoute = components['schemas']['IngressRouteOut']
type ApiIngressEndpointSync = components['schemas']['IngressEndpointSyncOut']
type ApiIngressEndpointStatus = components['schemas']['IngressEndpointStatusOut']
type ApiCommunicationProfileAccountUse =
  components['schemas']['CommunicationProfileAccountUseOut']
type ApiWriteEnvelope = components['schemas']['WriteEnvelope_IngressEndpointOut_']

export type ConnectionRow = Omit<SchemaAccountOut, 'project_ids'> & {
  id: string
  project_ids: number[]
}
export type AuthMethod = NonNullable<SchemaAuthProviderOut['auth_methods']>[number]
export type AuthField = NonNullable<AuthMethod['fields']>[number]
export type MessageTone = 'success' | 'danger' | 'warning' | 'info'
export type OAuthReturnStatus = 'connected' | 'denied' | 'expired' | 'repair-required' | 'error'
export type ConnectionSection =
  | 'services'
  | 'computers'
  | 'bots'
  | 'channels'
  | 'destinations'
  | 'handoff-rules'
  | 'connectivity'
  | 'diagnostics'

export interface ServiceGroup {
  provider: SchemaAuthProviderOut | null
  providerKey: string
  connections: ConnectionRow[]
}

export type BotPolicyFieldKey =
  | 'identity_display_name'
  | 'identity_purpose'
  | 'identity_voice'
  | 'agent_default_instructions'
  | 'agent_boundaries'
  | 'agent_escalation'

export type BotPolicyFormFields = Record<BotPolicyFieldKey, string>

export interface SlackProfileForm {
  key: string
  credential_ref: string
  identity_display_name: string
  identity_purpose: string
  identity_voice: string
  agent_default_instructions: string
  agent_boundaries: string
  agent_escalation: string
  allowed_chat_refs: string
  allowed_user_refs: string
  mention_patterns: string
  ingress_enabled: boolean
}

export type CommunicationProfile = Omit<
  ApiCommunicationProfile,
  'identity' | 'access_policy' | 'binding_status' | 'binding_issues'
> & {
  identity: {
    display_name?: string
    purpose?: string
    voice?: string
    [key: string]: unknown
  }
  access_policy: {
    allowed_user_refs?: string[]
    denied_user_refs?: string[]
    allowed_chat_refs?: string[]
    denied_chat_refs?: string[]
    allowed_surface_refs?: string[]
    denied_surface_refs?: string[]
    user_mode?: string
    dm_mode?: string
    channel_mode?: string
    group_mode?: string
    [key: string]: unknown
  }
  binding_status: `${ApiCommunicationProfile['binding_status']}`
  binding_issues: Array<{
    provider_key: string
    code: string
    message: string
  }>
}

export type CommunicationProfileListOut = Omit<
  ApiCommunicationProfilePage,
  'items' | 'next_cursor' | 'total_estimate'
> & {
  items: CommunicationProfile[]
  next_cursor: string | number | null
  total_estimate: number | null
}

export type CommunicationTarget = Omit<ApiCommunicationTarget, 'send_policy'> & {
  send_policy: {
    mode?: string
    allowed_profile_refs?: string[]
    allowed_invoker_refs?: string[]
    allowed_source_surface_refs?: string[]
    allowed_target_refs?: string[]
    requires_approval?: boolean
    [key: string]: unknown
  }
}

export type CommunicationTargetListOut = Omit<
  ApiCommunicationTargetPage,
  'items' | 'next_cursor' | 'total_estimate'
> & {
  items: CommunicationTarget[]
  next_cursor: string | number | null
  total_estimate: number | null
}

export type CommunicationRoute = ApiCommunicationRoute

export type CommunicationRouteListOut = Omit<
  ApiCommunicationRoutePage,
  'items' | 'next_cursor' | 'total_estimate'
> & {
  items: CommunicationRoute[]
  next_cursor: string | number | null
  total_estimate: number | null
}

export type CommunicationSurface = ApiCommunicationSurface

export type CommunicationSurfaceListOut = Omit<
  ApiCommunicationSurfacePage,
  'items' | 'next_cursor' | 'total_estimate'
> & {
  items: CommunicationSurface[]
  next_cursor: string | number | null
  total_estimate: number | null
}

export type IngressEndpointRoute = Pick<ApiIngressRoute, 'provider_key' | 'profile_key'> &
  Partial<Omit<ApiIngressRoute, 'provider_key' | 'profile_key'>>

export type OperationWriteEnvelope<T> = Omit<ApiWriteEnvelope, 'data'> & {
  data: T
}

export type IngressEndpointOut = Partial<ApiIngressEndpoint>

export interface IngressProviderResult {
  provider_key: string
  profile_key?: string
  status: string
  reason?: string
  error?: string
  request_url?: string
  notes?: string[]
  next_action?: IngressEndpointRoute['next_action']
}

export type IngressEndpointSyncOut = Omit<
  ApiIngressEndpointSync,
  'endpoint' | 'routes' | 'provider_results'
> & {
  endpoint: IngressEndpointOut
  routes: IngressEndpointRoute[]
  provider_results: IngressProviderResult[]
}

export type IngressBlockedAccountUse = Omit<
  ApiCommunicationProfileAccountUse,
  'binding_state' | 'manual_confirmed_url'
> & {
  binding_state: `${ApiCommunicationProfileAccountUse['binding_state']}` | string
  manual_confirmed_url?: ApiCommunicationProfileAccountUse['manual_confirmed_url']
}

export type IngressEndpointStatusOut = Partial<
  Omit<ApiIngressEndpointStatus, 'endpoint' | 'routes' | 'blocked_uses'>
> & {
  endpoint?: IngressEndpointOut | null
  routes?: IngressEndpointRoute[]
  blocked_uses?: IngressBlockedAccountUse[]
}

export type IngressDriver = 'public-url' | 'local-tunnel'

export interface IngressForm {
  driver: IngressDriver
  public_base_url: string
  discovery_url: string
}

export type MessageMap = Record<string, { tone: MessageTone; text: string }>
