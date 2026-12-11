import type { components } from '@/api'

type ApiExecutionContextLink = components['schemas']['ExecutionContextLinkOut']
type ApiExecutionContext = components['schemas']['ExecutionContextOut']
type ApiExecutionContextPage = components['schemas']['Page_ExecutionContextOut_']
type ApiExecutionContextArtifact = components['schemas']['ExecutionContextArtifactOut']
type ApiExecutionContextArtifactPage = components['schemas']['Page_ExecutionContextArtifactOut_']

export type TaskExecutionContextLink = Pick<
  ApiExecutionContextLink,
  'id' | 'link_type' | 'link_ref' | 'role'
>

export type TaskExecutionContext = Pick<
  ApiExecutionContext,
  'id' | 'context_ref' | 'name' | 'status'
> &
  Partial<
    Omit<
      ApiExecutionContext,
      'id' | 'context_ref' | 'name' | 'status' | 'links'
    >
  > & {
    links?: TaskExecutionContextLink[]
  }

export type TaskExecutionContextPage = Omit<ApiExecutionContextPage, 'items'> & {
  items: TaskExecutionContext[]
}

export interface TaskExecutionContextPageInfo {
  limit: number
  nextCursor: number | null
  totalEstimate: number
}

export type TaskExecutionContextArtifactPageInfo = Record<string, TaskExecutionContextPageInfo>

export type TaskExecutionContextArtifact = Pick<
  ApiExecutionContextArtifact,
  | 'id'
  | 'context_ref'
  | 'artifact_id'
  | 'action_call_id'
  | 'semantic_name'
  | 'action_ref'
  | 'metadata_json'
  | 'created_at'
> &
  Partial<Pick<ApiExecutionContextArtifact, 'context_id' | 'project_id' | 'input_hash'>> & {
    artifact: NonNullable<ApiExecutionContextArtifact['artifact']>
  }

export type TaskExecutionContextArtifactPage = Omit<ApiExecutionContextArtifactPage, 'items'> & {
  items: TaskExecutionContextArtifact[]
}
