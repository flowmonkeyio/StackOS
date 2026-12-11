/**
 * Shared types + helpers for the agent-request inbox.
 *
 * Derived directly from the generated OpenAPI operation schemas in `@/api`
 * (`AgentRequestOut`, `Page_AgentRequestOut_`, `AgentRequestListInput`) so
 * inbox views and attention aggregators stay synchronized with backend schemas.
 */

import type { components } from '@/api'
import { callOperation } from '@/lib/operations'

type ApiAgentRequestOut = components['schemas']['AgentRequestOut']
type ApiAgentRequestPage = components['schemas']['Page_AgentRequestOut_']
type ApiAgentRequestListInput = components['schemas']['AgentRequestListInput']

export type AgentRequestStatus = `${components['schemas']['AgentRequestStatus']}`
export type AgentRequestAttentionStatus =
  `${components['schemas']['AgentRequestAttentionStatus']}`

export type AgentRequestOut = Omit<ApiAgentRequestOut, 'status' | 'attention_status'> & {
  status: AgentRequestStatus
  attention_status: AgentRequestAttentionStatus
}

export type AgentRequestPage = Omit<ApiAgentRequestPage, 'items'> & {
  items: AgentRequestOut[]
}

export type ListAgentRequestArgs = Pick<ApiAgentRequestListInput, 'project_id'> & {
  statuses?: AgentRequestStatus[]
  attention_status?: AgentRequestAttentionStatus
  claimed_by?: string
  claimable?: boolean
  limit?: number
  after_id?: number | null
}

export function listAgentRequests(args: ListAgentRequestArgs): Promise<AgentRequestPage> {
  return callOperation<AgentRequestPage>('agentRequest.list', { ...args })
}
