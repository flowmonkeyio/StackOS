import type {
  components,
  SchemaActiveExecutionOut,
  SchemaAgentStatsMetricsOut,
  SchemaTaskDeliveryAgentOverride,
  SchemaTaskDeliveryDefaults,
  SchemaTrackerTaskOut,
  SchemaWorkDurationOut,
} from '@/api'

type ApiTrackerSummary = components['schemas']['TrackerSummaryOut']
type ApiTrackerTaskTicketSummary = components['schemas']['TrackerTaskTicketSummaryOut']
type ApiTrackerTicket = components['schemas']['TrackerTicketOut']
type ApiTrackerDependency = components['schemas']['TrackerDependencyOut']
type ApiTrackerLink = components['schemas']['TrackerLinkOut']
type ApiTrackerGraphNode = components['schemas']['TrackerGraphNodeOut']
type ApiTrackerGraphEdge = components['schemas']['TrackerGraphEdgeOut']
type ApiTrackerGraph = components['schemas']['TrackerGraphOut']
type ApiTrackerMetricDemand = components['schemas']['TrackerMetricDemand']
type ApiTrackerSnapshot = components['schemas']['TrackerSnapshotOut']

export type TrackerStatus = `${components['schemas']['TrackerItemStatus']}`
export type TrackerNodeKind = `${ApiTrackerGraphNode['type']}`
export type BoardColumn = `${SchemaTrackerTaskOut['board_column']}`
export type TrackerEdgeKind = `${ApiTrackerGraphEdge['type']}`

export type ActiveExecution = SchemaActiveExecutionOut

export type DeliveryAgentDefaults = Partial<SchemaTaskDeliveryAgentOverride> & {
  [key: string]: unknown
}

export type DeliveryDefaults = Partial<
  Omit<SchemaTaskDeliveryDefaults, 'delivery_agent' | 'review_agent'>
> & {
  delivery_agent?: DeliveryAgentDefaults | null
  review_agent?: DeliveryAgentDefaults | null
  [key: string]: unknown
}

export type TrackerSummary = Omit<ApiTrackerSummary, 'config_json'> & {
  config_json?: ApiTrackerSummary['config_json']
}

export type TrackerLane = components['schemas']['TrackerLaneOut']
export type TrackerPriority = components['schemas']['TrackerPriorityOut']

export type TrackerTaskTicketSummary = Omit<
  ApiTrackerTaskTicketSummary,
  'status_counts' | 'assignees'
> & {
  status_counts: NonNullable<ApiTrackerTaskTicketSummary['status_counts']>
  assignees: NonNullable<ApiTrackerTaskTicketSummary['assignees']>
}

export type TrackerTask = Omit<
  SchemaTrackerTaskOut,
  | 'board_column'
  | 'delivery'
  | 'work_duration'
  | 'active_execution'
  | 'status'
  | 'source_kind'
  | 'ticket_summary'
  | 'agent_stats'
> & {
  board_column?: BoardColumn
  delivery?: SchemaTrackerTaskOut['delivery']
  work_duration?: SchemaWorkDurationOut | null
  active_execution?: ActiveExecution | null
  status: TrackerStatus
  source_kind: `${SchemaTrackerTaskOut['source_kind']}` | string
  ticket_summary?: TrackerTaskTicketSummary | null
  agent_stats?: SchemaAgentStatsMetricsOut | null
}

export type TrackerTicket = Omit<
  ApiTrackerTicket,
  | 'work_duration'
  | 'active_execution'
  | 'status'
  | 'kind'
  | 'source_kind'
  | 'dependency_keys'
  | 'blocked_by'
  | 'agent_stats'
> & {
  work_duration?: SchemaWorkDurationOut | null
  active_execution?: ActiveExecution | null
  status: TrackerStatus
  kind: `${ApiTrackerTicket['kind']}`
  source_kind: `${ApiTrackerTicket['source_kind']}` | string
  dependency_keys: string[]
  blocked_by: string[]
  agent_stats?: SchemaAgentStatsMetricsOut | null
}

export type TrackerDependency = Omit<ApiTrackerDependency, 'metadata_json'> & {
  metadata_json?: ApiTrackerDependency['metadata_json']
}

export type TrackerLink = Omit<ApiTrackerLink, 'link_kind'> & {
  link_kind: `${ApiTrackerLink['link_kind']}` | string
}

export type TrackerGraphNode = Omit<ApiTrackerGraphNode, 'type' | 'data'> & {
  type: TrackerNodeKind
  data: NonNullable<ApiTrackerGraphNode['data']>
}

export type TrackerGraphEdge = Omit<ApiTrackerGraphEdge, 'type' | 'data'> & {
  type: TrackerEdgeKind
  data: NonNullable<ApiTrackerGraphEdge['data']>
}

export type TrackerGraph = {
  nodes: TrackerGraphNode[]
  edges: TrackerGraphEdge[]
  warnings: NonNullable<ApiTrackerGraph['warnings']>
  layout_hints: NonNullable<ApiTrackerGraph['layout_hints']>
}

export type TrackerSnapshot = Omit<
  ApiTrackerSnapshot,
  | 'projection'
  | 'metric_scope'
  | 'scope_complete'
  | 'metric_demand'
  | 'tracker'
  | 'lanes'
  | 'priorities'
  | 'tasks'
  | 'tickets'
  | 'dependencies'
  | 'links'
  | 'graph'
> & {
  projection?: `${ApiTrackerSnapshot['projection']}`
  metric_scope?: `${ApiTrackerSnapshot['metric_scope']}`
  scope_complete?: ApiTrackerSnapshot['scope_complete']
  metric_demand?: Required<ApiTrackerMetricDemand> | null
  tracker: TrackerSummary
  lanes: TrackerLane[]
  priorities: TrackerPriority[]
  tasks: TrackerTask[]
  tickets: TrackerTicket[]
  dependencies: TrackerDependency[]
  links: TrackerLink[]
  graph: TrackerGraph | null
}

export interface TrackerSelectedItem {
  kind: 'task' | 'ticket'
  key: string
}
