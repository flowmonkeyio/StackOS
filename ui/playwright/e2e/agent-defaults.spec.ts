import type { Locator, Page } from '@playwright/test'
import { spawnSync } from 'node:child_process'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import type { DesktopHostStatusesResult } from '../../src/lib/desktop'
import { isolatedEnv } from '../daemon'
import { createProject, expect, expectHttpError, operation, test, type Daemon } from '../helpers'

function roles(daemon: Daemon, data: object): Record<string, string | null> {
  daemon.live()
  const script = fileURLToPath(new URL('../roles.py', import.meta.url))
  const result = spawnSync(daemon.python, ['-I', script, new URL(daemon.origin).port], {
    cwd: daemon.home, env: isolatedEnv(daemon.home), input: JSON.stringify(data), encoding: 'utf8', timeout: 15_000,
  })
  const category = result.stderr?.match(/\b\w+(?:Error|Exception):/)?.[0]
  expect(result.status, 'Isolated role fixture ' + (category ?? '')).toBe(0)
  return JSON.parse(result.stdout)
}

type Agent = { host_key: string; name?: string; model?: string; provider?: string; instructions?: string }
type State = {
  tracker: { rev: number; config_json: { delivery?: { agents?: Record<string, Agent>; main_agent?: Agent } } }
  task_counts: object
  ticket_counts: object
}
const status = (daemon: Daemon, project_id: number) => operation<State>(daemon, 'tracker.status', { project_id })
const endpoint = '/api/v1/operations/tracker.configureDelivery/call'

async function setup(page: Page, daemon: Daemon, source?: { name: string; instructions: string }) {
  const project = await createProject(daemon, { name: 'Defaults', slug: 'defaults', domain: 'defaults.test' })
  const directory = join(daemon.home, 'project-' + project.id)
  expect(roles(daemon, { project_id: project.id }).directory).toBe(directory)
  // Use the daemon's declared capabilities. Simulate the presence of these
  // apps in the browser only. No host process may run in the fixture.
  const hosts = await operation<DesktopHostStatusesResult>(daemon, 'hostMcp.status', { include_models: true })
  const selectable = ['claude-code', 'codex', 'grok', 'antigravity']
  const items = hosts.items.map(host => selectable.includes(host.host_key)
    ? { ...host, available: true, agent_execution: { ...host.agent_execution, runnable: 'available' } } : host)
  await page.route('**/api/v1/operations/hostMcp.status/call', route => route.fulfill({ json: { ...hosts, items } }))
  const model = (key: string) => {
    const first = hosts.items.find(item => item.host_key === key)?.agent_execution?.models[0]
    if (!first) throw new Error('No packaged models for ' + key)
    return first
  }
  if (source) {
    const source_ref = { host_key: 'codex', native_name: source.name, source_path: `.codex/agents/${source.name}.toml` }
    mkdirSync(join(directory, '.codex', 'agents'), { recursive: true })
    writeFileSync(join(directory, source_ref.source_path), [
      `name = ${JSON.stringify(source.name)}`, 'description = "Fixture delivery agent"',
      `developer_instructions = ${JSON.stringify(source.instructions)}`, '',
    ].join('\n'), { flag: 'wx' })
    await operation(daemon, 'tracker.configureDelivery', {
      project_id: project.id, delivery: { host_key: 'codex', agents: { delivery_agent: { source_ref, model: model('codex') } } },
    })
  }
  const before = await status(daemon, project.id)
  const writes: object[] = []
  page.on('request', request => {
    if (new URL(request.url()).pathname !== endpoint) return
    const args = request.postDataJSON().arguments
    if (!args.preview) writes.push(args)
  })
  await page.goto('/projects/' + project.id + '/agents')
  await expect(page.getByRole('heading', { name: 'Agents', level: 1 })).toBeVisible()
  const open = (name: string) => page.getByRole('button', { name: new RegExp('^' + name + ' agent') }).click()
  // With no project agent file, a Codex role preview requires source adoption.
  if (!source) expectHttpError(page, endpoint, 422)
  await open('Delivery')
  const panel = page.getByRole('dialog', { name: 'Role defaults' })
  if (source) await expect(panel.getByLabel('Effective saved configuration')).toContainText('codex')
  else await expect(panel.getByRole('alert')).toContainText('Select a Codex project file')
  const text = (name: string) => panel.getByRole('textbox', { name, exact: true })
  return { project, directory, before, open, panel, model, writes, text }
}

async function choose(panel: Locator, field: string, option: string | RegExp) {
  await panel.getByRole('combobox', { name: field, exact: true }).click()
  await panel.page().getByRole('option', { name: option, exact: typeof option === 'string' }).click()
}

async function save(panel: Locator) {
  await panel.getByRole('button', { name: 'Save role' }).click()
  await expect(panel.getByRole('status').filter({ hasText: 'Saved for fresh invocations' })).toBeVisible()
}

test('switching a delivery role through Claude Code, Grok and Antigravity restores the original Codex source', async ({ page, daemon }) => {
  const source = { name: 'fixture-builder', instructions: 'Build the requested change.\nRun the project checks.' }
  const { project, directory, before, panel, writes, text, open } = await setup(page, daemon, source)
  const file = join(directory, '.codex', 'agents', source.name + '.toml')
  const original = readFileSync(file)
  const savedRole = async () => (await status(daemon, project.id)).tracker.config_json.delivery?.agents?.delivery_agent
  await choose(panel, 'Agent app', /^Claude Code/)
  const name = text('Agent name')
  const instructions = text('Role instructions')
  const submit = panel.getByRole('button', { name: 'Save role' })
  await expect(panel).toContainText('Saving will unlink .codex/agents/fixture-builder.toml')
  await expect(panel).toContainText('Future edits to it won’t update this role.')
  await expect(name).toHaveValue(source.name)
  await expect(instructions).toHaveValue(source.instructions)
  await expect(panel.getByRole('combobox', { name: 'Model fallback' })).toContainText('Native default')
  await expect(submit).toBeEnabled()
  await name.fill('  ')
  await expect(submit).toBeDisabled()
  await name.fill(source.name)
  await instructions.fill(' \n ')
  await expect(submit).toBeDisabled()
  expect(writes).toHaveLength(0)
  const inline = { host_key: 'claude-code', name: source.name, instructions: source.instructions + '\nSummarize the results.' }
  await instructions.fill(inline.instructions)
  await save(panel)
  expect(writes).toEqual([expect.objectContaining({
    project_id: project.id, project_dir: directory, expected_revision: before.tracker.rev,
    role_patch: { role: 'delivery_agent', settings: { ...inline, source_ref: null, model: null } },
  })])
  expect(await savedRole()).toEqual(inline)

  let previous = inline
  for (const [host_key, option, extra] of [
    ['grok', /^Grok/, 'List the changed files.'],
    ['antigravity', /^Antigravity/, 'Include verification evidence.'],
  ] as const) {
    await choose(panel, 'Agent app', option)
    await expect(name).toHaveValue(previous.name)
    await expect(instructions).toHaveValue(previous.instructions)
    previous = { ...previous, host_key, instructions: previous.instructions + '\n' + extra }
    await instructions.fill(previous.instructions)
    await save(panel)
    expect(await savedRole()).toEqual(previous)
  }

  const codexSource = panel.getByRole('combobox', { name: 'Codex role source' })
  await choose(panel, 'Agent app', /Codex ·/)
  await expect(codexSource).toContainText(source.name)
  await expect(instructions).toHaveCount(0)
  await save(panel)
  expect(await savedRole()).toEqual(before.tracker.config_json.delivery?.agents?.delivery_agent)
  expect(readFileSync(file)).toEqual(original)

  // Each app retains its own draft in this drawer. After a reload, selecting
  // Codex from an inline role requires a deliberate project source selection.
  await choose(panel, 'Agent app', /^Claude Code/)
  await expect(instructions).toHaveValue(inline.instructions)
  await save(panel)
  expect(await savedRole()).toEqual(inline)
  await page.reload()
  await open('Delivery')
  await expect(panel.getByLabel('Effective saved configuration')).toContainText('claude-code')
  await expect(panel).not.toContainText('Saving will unlink')
  await expect(instructions).toHaveValue(inline.instructions)
  await choose(panel, 'Import from Codex', source.name)
  await expect(instructions).toHaveValue(source.instructions)
  expect(await savedRole()).toEqual(inline)
  await choose(panel, 'Agent app', /Codex ·/)
  await expect(codexSource).toContainText('Choose a Codex project source')
  await expect(submit).toBeDisabled()
  await choose(panel, 'Codex role source', source.name)
  await save(panel)
  expect(await savedRole()).toEqual({
    host_key: 'codex',
    source_ref: { host_key: 'codex', native_name: source.name, source_path: `.codex/agents/${source.name}.toml` },
  })
  expect(readFileSync(file)).toEqual(original)
})

test('project role patches preserve other choices, reload, switch project and never start work', async ({ page, daemon }) => {
  const { project, directory, before, open, panel, model, writes, text } = await setup(page, daemon)
  const delivery = { host_key: 'claude-code', name: 'Fixture builder', model: model('claude-code'),
    instructions: 'Fixture delivery instructions.\nPreserve this entire packet.\nSaving requests no execution.' }
  const review = { host_key: 'grok', name: 'Fixture reviewer', model: 'fixture-custom-model',
    instructions: 'Fixture independent review.\nKeep this second line exactly.' }
  await choose(panel, 'Agent app', /^Claude Code/)
  await choose(panel, 'Model fallback', delivery.model)
  await text('Agent name').fill(delivery.name)
  await text('Role instructions').fill(delivery.instructions)
  await save(panel)
  expect(writes[0]).toMatchObject({ project_id: project.id, project_dir: directory, expected_revision: before.tracker.rev,
    role_patch: { role: 'delivery_agent', settings: delivery } })
  expectHttpError(page, endpoint, 422)
  await choose(panel, 'Role', 'Review')
  await expect(panel.getByRole('alert')).toContainText('Select a Codex project file')
  await choose(panel, 'Agent app', /^Grok/)
  await choose(panel, 'Model fallback', 'Custom model…')
  await text('Custom role model').fill(review.model)
  await text('Agent name').fill(review.name)
  await text('Role instructions').fill(review.instructions)
  await save(panel)
  await page.reload()
  await open('Review')
  await expect(text('Role instructions')).toHaveValue(review.instructions)
  await expect(panel.getByRole('combobox', { name: 'Model fallback' })).toContainText(review.model)
  await choose(panel, 'Role', 'Delivery')
  await expect(text('Role instructions')).toHaveValue(delivery.instructions)
  await text('Agent name').fill('Edited builder')
  await save(panel)
  expect(writes[2]).toMatchObject({ role_patch: { role: 'delivery_agent', settings: { name: 'Edited builder' } } })
  const after = await status(daemon, project.id)
  const agents = after.tracker.config_json.delivery?.agents
  expect(agents).toEqual({ delivery_agent: { ...delivery, name: 'Edited builder' }, review_agent: review })
  expect(roles(daemon, { agents })).toEqual({ delivery_agent: null, review_agent: null })
  expect(after.task_counts).toEqual(before.task_counts)
  expect(after.ticket_counts).toEqual(before.ticket_counts)
  await text('Agent name').fill('Never save this')
  await panel.getByRole('button', { name: 'Close', exact: true }).click()
  await page.getByRole('button', { name: 'Discard changes', exact: true }).click()
  await expect(panel).toBeHidden()
  const other = await createProject(daemon, { name: 'Other', slug: 'other', domain: 'other.test' })
  roles(daemon, { project_id: other.id })
  await page.reload()
  await page.getByRole('button', { name: /Switch project/ }).click()
  await page.getByRole('button', { name: /^Other / }).click()
  await expect(page).toHaveURL(daemon.origin + '/projects/' + other.id + '/agents')
  expectHttpError(page, endpoint, 422)
  await open('Delivery')
  await expect(panel.getByRole('alert')).toContainText('Select a Codex project file')
  await expect(panel.getByRole('combobox', { name: 'Agent app' })).toContainText('Project / native default')
  await expect(panel).not.toContainText('Never save this')
  expect((await status(daemon, other.id)).tracker.config_json?.delivery).toBeUndefined()
  expect((await status(daemon, project.id)).tracker).toEqual(after.tracker)
  expect(writes).toHaveLength(3)
})

test('app changes restore compatible drafts, retain failed edits and reject unsupported selectors', async ({ page, daemon }) => {
  const { project, panel, before, model, writes, text } = await setup(page, daemon)
  await choose(panel, 'Role', 'Main')
  await choose(panel, 'Agent app', /Codex ·/)
  const codexModel = model('codex')
  await choose(panel, 'Model fallback', codexModel)
  await text('Provider').fill('fixture-provider')
  await choose(panel, 'Agent app', /^Claude Code/)
  await expect(text('Provider')).toHaveCount(0)
  await expect(text('Agent profile')).toHaveCount(0)
  await expect(panel.getByRole('combobox', { name: 'Model fallback' })).toContainText('Native default')
  await choose(panel, 'Agent app', /Codex ·/)
  await expect(text('Provider')).toHaveValue('fixture-provider')
  await expect(panel.getByRole('combobox', { name: 'Model fallback' })).toContainText(codexModel)
  expect(writes).toEqual([])
  expectHttpError(page, endpoint, 503)
  let failed = false
  await page.route(url => url.pathname === endpoint, async route => {
    if (failed || route.request().postDataJSON().arguments.preview) return route.fallback()
    failed = true
    await route.fulfill({ status: 503, json: { detail: 'Temporary failure' } })
  })
  await panel.getByRole('button', { name: 'Save role' }).click()
  await expect(panel.getByRole('status').filter({ hasText: 'Temporary failure' })).toBeVisible()
  await expect(panel.getByRole('button', { name: 'Save role' })).toBeDisabled()
  await expect(text('Provider')).toHaveValue('fixture-provider')
  expect((await status(daemon, project.id)).tracker).toMatchObject({
    rev: before.tracker.rev, config_json: before.tracker.config_json,
  })
  await panel.getByRole('button', { name: 'Reload and retain edits' }).click()
  await expect(text('Provider')).toBeEnabled()
  // A new main role also needs working host setup. The isolated fixture
  // intentionally has no CLI. Never report a successful activation or save.
  expectHttpError(page, endpoint, 422)
  await panel.getByRole('button', { name: 'Save role' }).click()
  await expect(panel.getByRole('status').filter({ hasText: 'Selected native host needs setup' })).toBeVisible()
  const after = await status(daemon, project.id)
  expect(after.tracker).toMatchObject({ rev: before.tracker.rev, config_json: before.tracker.config_json })
  // The previously selected app stays unchanged. Save sends only edited fields.
  const main = { model: codexModel, provider: 'fixture-provider' }
  expect(writes[1]).toMatchObject({ role_patch: { role: 'main_agent', settings: main } })
  expect(writes[1]).not.toHaveProperty('role_patch.settings.host_key')
  expect(roles(daemon, { agents: { main_agent: { host_key: 'codex', ...main } } })).toEqual({ main_agent: null })
  const rejected = roles(daemon, { agents: {
    delivery_agent: { host_key: 'codex', profile: 'unsupported' },
    review_agent: { host_key: 'claude-code', provider: 'unsupported' },
  } })
  expect(rejected.delivery_agent).toContain('profile selector')
  expect(rejected.review_agent).toContain('provider selector')
  expect(writes).toHaveLength(2)
  expect(after.task_counts).toEqual(before.task_counts)
  expect(after.ticket_counts).toEqual(before.ticket_counts)
})
