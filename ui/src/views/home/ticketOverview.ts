import type {
  SchemaPageProjectPortfolioItemOut,
  SchemaPortfolioTaskOut,
  SchemaProjectPortfolioItemOut,
  SchemaTrackerTicketCountsOut,
} from '@/api'
import { trackerStatus } from '@/design/status'
import type { TrackerStatus } from '@/lib/task-tracker/types'
import { boardTicketEntry } from '@/views/task-tracker/boardFilters'

export const ticketStatuses = Object.keys(trackerStatus) as TrackerStatus[]
export type TicketCounts = Record<TrackerStatus, number>

export type TicketCountSummary = Omit<SchemaTrackerTicketCountsOut, 'ticket_counts'> & {
  ticket_counts: TicketCounts
}

export type RecordedTask = SchemaPortfolioTaskOut

export type PortfolioProject = Omit<
  SchemaProjectPortfolioItemOut,
  'latest_task' | 'ticket_counts'
> & {
  latest_task: RecordedTask | null
  ticket_counts: TicketCounts
}

export type OverviewPage<T = PortfolioProject> = Omit<
  SchemaPageProjectPortfolioItemOut,
  'items' | 'total_estimate'
> & {
  items: T[]
  total_estimate?: SchemaPageProjectPortfolioItemOut['total_estimate'] | null
}

export interface ConfiguredWorkflow {
  key: string
  name: string
  pluginSlug: string | null
}

export function ticketWorkUrl(projectId: number, status?: TrackerStatus): string {
  const params = new URLSearchParams()
  if (status) params.set('work_entry', boardTicketEntry(status))
  return `/projects/${projectId}/tasks${params.size ? `?${params.toString()}` : ''}`
}

export function configuredWorkflows(
  extensions: Array<{ workflow_key: string; enabled: boolean }>,
  catalog: Array<{ key: string; name: string; plugin_slug?: string | null }>,
): ConfiguredWorkflow[] {
  return extensions
    .filter((extension) => extension.enabled)
    .map((extension) => {
      const template = catalog.find((item) => item.key === extension.workflow_key)
      return {
        key: extension.workflow_key,
        name: template?.name ?? extension.workflow_key,
        pluginSlug: template?.plugin_slug ?? null,
      }
    })
}
