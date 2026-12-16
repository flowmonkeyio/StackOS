import type { Page } from '@playwright/test'
import { createProject, expect, type Daemon } from './helpers'

export async function runs(page: Page, daemon: Daemon, records?: (id: number) => object[]) {
  const project = await createProject(daemon, { name: 'Runs Project', slug: 'runs-project', domain: 'runs.example.com' })
  if (records) {
    await page.route('**/api/v1/operations/schedule.runs/call', async route => {
      expect(route.request().postDataJSON().arguments.project_id).toBe(project.id)
      await route.fulfill({ json: { items: records(project.id), next_cursor: null } })
    })
  }
  await page.goto('/projects/' + project.id + '/schedules')
  await page.getByRole('tab', { name: 'Runs', exact: true }).click()
  return project
}

export function scheduled(id: number, status = 'started') {
  return {
    schedule_name: 'Daily review', schedule_id: 1, status, project_id: id, request_id: 24,
    task_key: 'workflow-42', run_plan_id: 42, started_at: '2026-12-16T05:30:00Z',
    template_key: 'core.review', workflow_title: 'Project review', duration_seconds: 23,
    summary: 'Review the notes.', active_execution: null,
    ended_at: status === 'started' ? null : '2026-12-16T05:50:00Z', native_execution: null,
  }
}
