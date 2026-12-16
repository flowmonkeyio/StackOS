import { afterEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'

import App from './App.vue'
import appRouter from './router'
import ProjectSetupView from './views/project-setup/ProjectSetupView.vue'
import {
  AgentStatsCoverageOutClassification_status,
  AgentStatsCoverageOutUsage_status,
  AgentStatsFieldCoverageOutStatus,
  TrackerAgentStatsOutGroup_by,
  type SchemaAgentStatsMetricsOut,
  type SchemaTrackerAgentStatsOut,
} from '@/api'
import ProjectSwitcher from '@/components/ProjectSwitcher.vue'
import { emptyDeliveryTrendsFixture } from '@/views/home/agentStatsFixtures'
import { useProjectsStore, type Project } from '@/stores/projects'

const ORIG_FETCH = globalThis.fetch

afterEach(() => {
  globalThis.fetch = ORIG_FETCH
  vi.restoreAllMocks()
})

it.each([null, 7])(
  'opens installation-wide backup controls with selected project %s',
  async (projectId) => {
    const requests: Array<{ url: string; args: Record<string, unknown> | undefined }> = []
    const items: Project[] =
      projectId === null
        ? []
        : [
            {
              id: projectId,
              order_index: projectId,
              name: 'Synthetic project',
              slug: 'synthetic',
              domain: 'example.test',
              niche: 'platform',
              locale: 'en-US',
              is_active: true,
              schedule_json: null,
              created_at: '2026-06-01T00:00:00Z',
              updated_at: '2026-06-01T00:00:00Z',
            },
          ]
    let enabled = true
    const status = () => ({
      configured: true,
      ready: false,
      enabled,
      interval_hours: 24,
      keep_last: 30,
      targets: [],
      project_ids: [],
      destination: '/synthetic/backups',
      recipient_fingerprint: 'fixture',
      last_attempt: null,
      last_success: null,
      last_error: {
        code: 'source_unavailable',
        message: 'An enrolled folder is unavailable.',
        next_action: 'Repair the enrolled path.',
      },
    })
    globalThis.fetch = vi.fn(async (input, init) => {
      const url = String(input)
      const args = init?.body ? JSON.parse(String(init.body)).arguments : undefined
      requests.push({ url, args })
      if (url === '/api/v1/health')
        return json({
          db_status: 'ok',
          scheduler_running: true,
          version: '2.1.37',
          daemon_uptime_s: 10,
        })
      if (url === '/api/v1/operations/hostMcp.status/call') return json({ ok: true, items: [] })
      if (url === '/api/v1/auth/accounts?summary_only=true')
        return json({ accounts: [], providers: [], summary_only: true })
      if (
        url === '/api/v1/operations/project.portfolio/call' ||
        url.startsWith('/api/v1/projects?')
      ) {
        return json({ items, next_cursor: null, total_estimate: items.length })
      }
      if (url === '/api/v1/operations/tracker.ticketCountsAll/call') {
        return json({
          project_id: null,
          is_active: true,
          as_of: '2026-10-15T00:00:00Z',
          total_count: 0,
          ticket_counts: {},
        })
      }
      if (url === '/api/v1/operations/tracker.agentStatsAll/call') {
        const emptyFieldCoverage = {
          measured_attempts: 0,
          unavailable_attempts: 0,
          status: AgentStatsFieldCoverageOutStatus.empty,
        }
        const emptyMetrics = {
          last_execution: null,
          launch_attempts: 0,
          recorded_reviewer_rejects: 0,
          review_outcomes: {},
          reported_usage: {
            unit: 'tokens', input: 0, output: 0, total: 0,
            cache_read: 0, cache_write: 0, reasoning: 0,
            remaining_input: 0, input_with_unknown_cache: 0,
          },
          coverage: {
            usage_status: AgentStatsCoverageOutUsage_status.empty,
            usage_measured_attempts: 0,
            usage_unavailable_attempts: 0,
            classification_status: AgentStatsCoverageOutClassification_status.empty,
            classification_known_attempts: 0,
            classification_unknown_attempts: 0,
            fields: {
              input: emptyFieldCoverage,
              output: emptyFieldCoverage,
              total: emptyFieldCoverage,
              cache_read: emptyFieldCoverage,
              cache_write: emptyFieldCoverage,
              reasoning: emptyFieldCoverage,
            },
          },
        } satisfies SchemaAgentStatsMetricsOut
        return json({
          project_id: null,
          is_active: true,
          as_of: '2026-11-06T20:00:00Z',
          read_token: null,
          group_by: TrackerAgentStatsOutGroup_by.agent_model,
          start_date: null,
          end_date: null,
          timezone: 'UTC',
          totals: emptyMetrics,
          rows: [],
          daily: [],
          undated: emptyMetrics,
          delivery_trends: emptyDeliveryTrendsFixture(),
        } satisfies SchemaTrackerAgentStatsOut)
      }
      if (url.startsWith('/api/v1/plugins')) return json([])
      if (url === '/api/v1/operations/backup.status/call') return json(status())
      if (url === '/api/v1/operations/backup.configure/call') {
        enabled = args.enabled
        return json({ data: status() })
      }
      return json({})
    }) as typeof fetch

    const pinia = createPinia()
    setActivePinia(pinia)
    const projects = useProjectsStore()
    projects.items = items
    projects.activeProjectId = projectId
    const router = createRouter({
      history: createMemoryHistory(),
      routes: appRouter.options.routes,
    })
    await router.push('/')
    await router.isReady()
    const wrapper = mount(App, {
      global: {
        plugins: [pinia, router],
        stubs: { DesktopUpdatePrompt: true, TicketStatusChart: true, teleport: true },
      },
    })
    await flushPromises()
    expect(wrapper.find('[aria-label="Local backups"]').exists()).toBe(false)
    const projectNav = wrapper.get('nav[aria-label="Project navigation"]')
    const appNav = wrapper.get('nav[aria-label="App navigation"]')
    expect(appNav.findAll('a').map((link) => [link.text(), link.attributes('href')])).toEqual([
      ['Overview', '/'],
      ['Accounts', '/accounts'],
      ['Backups', '/setup'],
      ['Patterns', '/patterns'],
    ])
    expect(appNav.element.closest('header')).not.toBeNull()
    expect(projectNav.element.contains(appNav.element)).toBe(false)
    expect(projectNav.element.previousElementSibling).toBe(
      wrapper.getComponent(ProjectSwitcher).element.parentElement,
    )
    expect(projectNav.find('a[href="/setup"]').exists()).toBe(false)
    const backupsLink = appNav.get('a[href="/setup"]')
    if (projectId === null) {
      expect(wrapper.text()).toContain('Connect your first project to see its navigation here.')
    } else {
      expect(projectNav.find(`a[href="/projects/${projectId}/setup"]`).exists()).toBe(false)
      expect(projectNav.text()).toContain('Setup')
      for (const surface of ['connections', 'schedules', 'cost-budget', 'plugins']) {
        expect(projectNav.find(`a[href="/projects/${projectId}/${surface}"]`).exists()).toBe(true)
      }
    }

    const beforeNavigation = requests.length
    await backupsLink.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/setup')
    expect(wrapper.get('h1').text()).toBe('Backups')
    expect(backupsLink.attributes('aria-current')).toBe('page')
    const backups = wrapper.get('[aria-label="Local backups"]')
    expect(wrapper.text()).toContain('Encrypted backups for this installation and its projects.')
    expect(backups.get('[aria-label="Backup status"] h2').text()).toBe('Automatic backups')
    expect(backups.get('[aria-label="Backup status"] .ui-badge').text()).toBe('On')
    await backups.get('[data-dropdown-trigger]').trigger('click')
    await backups
      .findAll('[role="menuitem"]')
      .find((item) => item.text() === 'Backup settings')!
      .trigger('click')
    await flushPromises()
    await backups.get('input[type="checkbox"]').setValue(false)
    await backups.get('form').trigger('submit')
    await flushPromises()
    expect(backups.text()).toContain('Backup settings saved.')
    expect(backups.get('[aria-label="Backup status"] .ui-badge').text()).toBe('Paused')
    expect(requests.slice(beforeNavigation)).toEqual([
      { url: '/api/v1/operations/backup.status/call', args: { response_mode: 'raw' } },
      {
        url: '/api/v1/operations/backup.configure/call',
        args: { response_mode: 'raw', enabled: false },
      },
    ])
    expect(projects.items).toEqual(items)
    expect(projects.activeProjectId).toBe(projectId)
    const interval = backups.get<HTMLInputElement>('input[type="number"]')
    await interval.setValue('17')
    const leaving = router.push('/patterns')
    await flushPromises()
    expect(backups.findAll('[role="dialog"]')).toHaveLength(2)
    await backups.findAll('button').find(button => button.text() === 'Keep editing')!.trigger('click')
    await leaving
    expect(router.currentRoute.value.path).toBe('/setup')
    expect(interval.element.value).toBe('17')
    expect(requests.slice(beforeNavigation)).toHaveLength(2)
    wrapper.unmount()

    const beforeReload = requests.length
    const reloadRouter = createRouter({
      history: createMemoryHistory(),
      routes: appRouter.options.routes,
    })
    await reloadRouter.push('/setup')
    await reloadRouter.isReady()
    const reloaded = mount(App, {
      global: { plugins: [pinia, reloadRouter], stubs: { DesktopUpdatePrompt: true } },
    })
    await flushPromises()
    expect(reloaded.get('h1').text()).toBe('Backups')
    expect(reloaded.get('[aria-label="Backup status"] h2').text()).toBe('Automatic backups')
    expect(reloaded.get('[aria-label="Backup status"] .ui-badge').text()).toBe('Paused')
    expect(requests.slice(beforeReload)).toEqual([
      { url: '/api/v1/health', args: undefined },
      { url: '/api/v1/operations/backup.status/call', args: { response_mode: 'raw' } },
    ])
    reloaded.unmount()
  },
)

it('keeps project setup a bounded Home child while retaining app and configuration routes', () => {
  const paths = appRouter.getRoutes().map((route) => route.path)
  const setup = appRouter.getRoutes().find(route => route.name === 'project-setup')
  expect(setup?.path).toBe('/projects/:id/setup')
  expect(setup?.components?.default).toBe(ProjectSetupView)
  // The removed generic configuration page is not restored. Existing sidebar
  // assertions above still prohibit a standalone project Setup destination.
  expect(appRouter.hasRoute('project-detail-setup')).toBe(false)
  expect(paths).toEqual(expect.arrayContaining([
    '/setup',
    '/accounts',
    '/projects/:id',
    '/projects/:id/connections',
    '/projects/:id/schedules',
    '/projects/:id/cost-budget',
    '/projects/:id/plugins',
  ]))
})

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'content-type': 'application/json' },
  })
}
