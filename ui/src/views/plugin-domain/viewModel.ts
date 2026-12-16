import type { SchemaLoadedWorkflowTemplate } from '@/api'
import type { RouterHistory } from 'vue-router'

export function domainLocation(projectId: number, pluginSlug: string) {
  return `/projects/${projectId}/plugins/${encodeURIComponent(pluginSlug)}`
}
export function workflowLocation(projectId: number, pluginSlug: string, key: string) {
  return `${domainLocation(projectId, pluginSlug)}/workflows/${encodeURIComponent(key)}`
}

export function workflowEndpoint(projectId: number, key: string, pluginSlug: string) {
  const query = pluginSlug ? '?plugin_slug=' + encodeURIComponent(pluginSlug) : ''
  return `/api/v1/projects/${projectId}/workflow-templates/${encodeURIComponent(key)}${query}`
}

/** A plugin can be shadowed and configured keys can coincide across projects. */
export function matchesWorkflow(result: SchemaLoadedWorkflowTemplate, projectId: number, key: string, slug: string) {
  const { summary, spec, project_extension: extension } = result
  return summary?.key === key && spec?.key === key && (summary.plugin_slug ?? '') === slug
    && (slug ? summary.source === 'plugin' : ['project', 'repo', 'user'].includes(summary.source))
    && (summary.project_id == null || summary.project_id === projectId)
    && (!extension || (extension.project_id === projectId && extension.workflow_key === key))
}

export interface WorkflowOrigin {
  path: string
  href: string
  key: string
  projectId: number
}

export interface DomainVisit extends WorkflowOrigin {
  scopeId: string
  top: number
  offset: number
  search: string
  target?: string
}

export function workflowOrigin(history: RouterHistory, projectId: number, key: string, slug: string, href: string) {
  if (history.location !== href) return null
  const matches = (origin: WorkflowOrigin | undefined, path: string) => origin &&
    origin.projectId === projectId && origin.key === key && origin.href === href &&
    typeof origin.path === 'string' && origin.path === history.state.back && origin.path.split(/[?#]/)[0] === path
  const setup = history.state.setupOrigin as WorkflowOrigin | undefined
  if (matches(setup, `/projects/${projectId}/setup`)) return { path: setup!.path, setup: true }
  const domain = history.state.domainOrigin as WorkflowOrigin | undefined
  if (slug && matches(domain, domainLocation(projectId, slug))) return { path: domain!.path, setup: false }
  return null
}
