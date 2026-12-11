// @vitest-environment node

import { describe, expect, it } from 'vitest'
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = dirname(fileURLToPath(import.meta.url))
const SCOPES = ['components', 'composables', 'lib', 'stores', 'views']
const WRITE_PATTERNS = [/\bapiWrite\b/, /method:\s*['"`](POST|PATCH|PUT|DELETE)['"`]/]
const AUTH_SETUP_STORE = join(ROOT, 'stores', 'plugins.ts')
const USER_AUTH_STORE = join(ROOT, 'stores', 'auth.ts')
const OPERATIONS_CLIENT = join(ROOT, 'lib', 'operations.ts')
const TASK_CONTENT_CONTROLLER = join(ROOT, 'views', 'task-tracker', 'useTrackerTaskContent.ts')
const SERVER_WORK_CONTROLS = join(ROOT, 'views', 'task-tracker', 'useServerWorkControls.ts')
const PROJECTS_STORE = join(ROOT, 'stores', 'projects.ts')
const ALLOWED_WRITE_FILES = new Set([AUTH_SETUP_STORE, USER_AUTH_STORE, OPERATIONS_CLIENT])
const TASK_BOARD_CLIENT = join(ROOT, 'lib', 'stackos', 'taskBoard.ts')
const CAPACITY_CONTROL = join(ROOT, 'views', 'home', 'DeliveryCapacityControl.vue')
const PROJECT_SETUP_CONTROLLER = join(ROOT, 'views', 'project-setup', 'useProjectSetup.ts')

function filesUnder(dir: string): string[] {
  const out: string[] = []
  for (const entry of readdirSync(dir)) {
    const path = join(dir, entry)
    const stat = statSync(path)
    if (stat.isDirectory()) out.push(...filesUnder(path))
    else if (/\.(ts|vue)$/.test(entry) && !entry.endsWith('.spec.ts')) out.push(path)
  }
  return out
}

describe('restricted UI write contract', () => {
  it('keeps Home setup operations at their bounded shared controller', () => {
    const callers: string[] = []
    for (const scope of SCOPES) {
      for (const file of filesUnder(join(ROOT, scope))) {
        const source = readFileSync(file, 'utf8')
        const operations = [...source.matchAll(/callOperation(?:<[^\n]+>)?\(\s*['"](projectSetup\.[^'"]+)['"]/g)].map(match => match[1])
        if (operations.length) {
          expect(file).toBe(PROJECT_SETUP_CONTROLLER)
          expect(operations).toEqual(['projectSetup.get', 'projectSetup.setReminders', 'projectSetup.start', 'projectSetup.answer', 'projectSetup.continue', 'projectSetup.cancel'])
          callers.push(file)
        }
      }
    }
    expect(callers).toEqual([PROJECT_SETUP_CONTROLLER])
  })
  it('keeps product views and stores free of non-auth write calls', () => {
    const offenders: string[] = []
    for (const scope of SCOPES) {
      for (const file of filesUnder(join(ROOT, scope))) {
        const text = readFileSync(file, 'utf8')
        if (
          WRITE_PATTERNS.some((pattern) => pattern.test(text)) &&
          !ALLOWED_WRITE_FILES.has(file)
        ) {
          offenders.push(file)
        }
      }
    }
    expect(offenders).toEqual([])
  })

  it('limits the catalog setup store writes to provider credential controls', () => {
    const text = readFileSync(AUTH_SETUP_STORE, 'utf8')
    const methodBlocks = [...text.matchAll(/apiFetch<[\s\S]*?\n\s*\)/g)]
      .map((match) => match[0])
      .filter((block) => /method:\s*['"`](POST|PATCH|PUT|DELETE)['"`]/.test(block))

    expect(methodBlocks.length).toBe(11)
    expect(methodBlocks.map((block) => block.match(/method:\s*'([^']+)'/)?.[1])).toEqual([
      'POST',
      'PATCH',
      'POST',
      'POST',
      'DELETE',
      'POST',
      'POST',
      'POST',
      'DELETE',
      'POST',
      'POST',
    ])
    expect(methodBlocks.map((block) => block.match(/`([^`]+)`/)?.[1])).toEqual([
      '/api/v1/auth/accounts/${providerKey}',
      '/api/v1/auth/accounts/${encodeURIComponent(credentialRef)}',
      '/api/v1/auth/accounts/${providerKey}/start',
      '/api/v1/auth/accounts/${encodeURIComponent(credentialRef)}/authorization',
      '/api/v1/auth/accounts/${encodeURIComponent(credentialRef)}/authorization?generation=${generation}',
      '/api/v1/auth/accounts/${encodeURIComponent(credentialRef)}/test',
      '/api/v1/auth/accounts/${encodeURIComponent(credentialRef)}/revoke',
      '/api/v1/projects/${projectId}/connections/accounts/${encodeURIComponent(credentialRef)}',
      '/api/v1/projects/${projectId}/connections/accounts/${encodeURIComponent(credentialRef)}',
      '/api/v1/projects/${projectId}/connections/accounts/${encodeURIComponent(credentialRef)}/session/connect',
      '/api/v1/projects/${projectId}/connections/accounts/${encodeURIComponent(credentialRef)}/session/disconnect',
    ])
  })

  it('keeps plugin enablement confined to explicit Finance setup and the catalog store owner', () => {
    const finance = join(ROOT, 'views', 'FinanceView.vue')
    const allowedOwners = new Set([finance, AUTH_SETUP_STORE])
    const found: string[] = []
    for (const scope of SCOPES) {
      for (const file of filesUnder(join(ROOT, scope))) {
        const source = readFileSync(file, 'utf8')
        if (source.includes("'plugin.enable'") || source.includes("'plugin.disable'")) {
          expect(allowedOwners.has(file)).toBe(true)
          found.push(file)
          if (file === finance) {
            expect(source).toMatch(/callOperation(?:<[^\n]+>)?\('plugin\.enable', \{ project_id: id, plugin_slug: 'finance' \}\)/)
            expect(source).toContain('if (!pluginDisabled.value || enabling.value || loading.value) return')
            expect(source).not.toContain("'plugin.disable'")
          }
          if (file === AUTH_SETUP_STORE) {
            expect(source).toMatch(/callOperation(?:<[^\n]+>)?\(enabled \? 'plugin\.enable' : 'plugin\.disable', \{/)
            expect(source).not.toContain('config_json')
          }
        }
      }
    }
    expect(found.sort()).toEqual([...allowedOwners].sort())
  })

  it('limits shared user-auth writes to the selected server auth endpoints', () => {
    const text = readFileSync(USER_AUTH_STORE, 'utf8')
    expect(text).not.toMatch(/\bapiWrite\b/)
    const calls = [...text.matchAll(/\bapiFetch(?:<[^>]+>)?\(\s*([`'"])(.*?)\1\s*,\s*\{([\s\S]*?)\}\)/g)]
    const writes = calls.filter(call => /method:\s*['"`](POST|PATCH|PUT|DELETE)['"`]/.test(call[3]!))
    expect(writes.map(call => [call[2], call[3]!.match(/method:\s*'([^']+)'/)?.[1]])).toEqual([
      ['/api/v1/auth/refresh', 'POST'],
      ['/api/v1/auth/${action}', 'POST'],
      ['/api/v1/auth/logout', 'POST'],
    ])
    // The dynamic endpoint has a closed action union. Adding another endpoint
    // or another write in this otherwise permitted owner must fail this guard.
    expect(text.match(/async function submit\(action: ([^,]+),/)?.[1]).toBe(
      "'register' | 'login' | 'resend' | 'recover' | 'password' | 'verify'",
    )
    expect([...text.matchAll(/method:\s*['"`](POST|PATCH|PUT|DELETE)['"`]/g)]).toHaveLength(writes.length)
  })

  it('keeps server project creation and management operations within the bounded projects store contracts', () => {
    const text = readFileSync(PROJECTS_STORE, 'utf8')

    expect([...text.matchAll(/method:\s*['"`](POST|PATCH|PUT|DELETE)['"`]/g)]).toHaveLength(0)
    expect([...text.matchAll(/callOperation<[^\n]+>\('([^']+)'/g)].map((match) => match[1])).toEqual([
      'project.create',
      'project.update',
      'project.delete',
      'project.move',
    ])
    expect(text).toContain("if (auth.mode !== 'server')")
    expect(text).toContain("project_id: id, patch: { name }, scope: 'catalog'")
    expect(text).toContain("placement: move.placement, scope: 'catalog'")
    expect(text).toContain("project_id: target.id, scope: 'catalog'")
    expect(text).toContain('confirmation: { permanent: true, project_id: target.id, project_slug: target.slug }')
  })

  it('limits operation transport writes to the generic operation-call helper', () => {
    const text = readFileSync(OPERATIONS_CLIENT, 'utf8')

    expect([...text.matchAll(/method:\s*['"`](POST|PATCH|PUT|DELETE)['"`]/g)]).toHaveLength(1)
    expect(text).toContain('`/api/v1/operations/${operationName}/call`')
    expect(text).toContain("method: 'POST'")
  })

  it('keeps tracker calls limited to the bounded task content, Board and capacity owners', () => {
    const allowedOperations = new Map([
      [TASK_CONTENT_CONTROLLER, ['tracker.updateTaskContent']],
      [SERVER_WORK_CONTROLS, ['tracker.createTask', 'tracker.startDelivery', 'tracker.rejectTask']],
      [TASK_BOARD_CLIENT, ['tracker.updateTaskPriority', 'tracker.reorderTask', 'tracker.placeTask']],
      [CAPACITY_CONTROL, ['tracker.deliveryCapacity', 'tracker.setDeliveryCapacity']],
      [join(ROOT, 'views', 'agents', 'useRoleSettings.ts'), ['tracker.configureDelivery', 'tracker.configureDelivery']],
    ])
    const callers: string[] = []
    for (const scope of SCOPES) {
      for (const file of filesUnder(join(ROOT, scope))) {
        const source = readFileSync(file, 'utf8')
        const operations = [...source.matchAll(/callOperation(?:<[^\n]+>)?\(\s*['"](tracker\.[^'"]+)['"]/g)]
          .map(match => match[1])
          .filter(name => !['tracker.get', 'tracker.status', 'tracker.agentStats', 'tracker.agentStatsAll'].includes(name))
        if (operations.length) {
          expect(operations).toEqual(allowedOperations.get(file) ?? [])
          callers.push(file)
        }
      }
    }
    expect(callers.sort()).toEqual([...allowedOperations.keys()].sort())
  })

  it('keeps capacity writes at the shared owner with only changed project limits', () => {
    const source = readFileSync(CAPACITY_CONTROL, 'utf8')
    expect(source).toContain("'tracker.setDeliveryCapacity', { updates }")
    expect(source).toContain('changed.value.map(row => ({ project_id: row.project_id, max_concurrent_tasks: Number(drafts.value[row.project_id]) }))')
    expect(source).not.toMatch(/run_token|tracker\.(?:configureDelivery|stop|abort|startDelivery)/)
  })

  it('keeps global pattern maintenance at its shared operation owner', () => {
    const owner = join(ROOT, 'composables', 'usePatterns.ts')
    const callers: string[] = []
    for (const scope of SCOPES) {
      for (const file of filesUnder(join(ROOT, scope))) {
        const source = readFileSync(file, 'utf8')
        const operations = [...source.matchAll(/callOperation(?:<[^\n]+>)?\(\s*['"](pattern\.[^'"]+)['"]/g)].map(match => match[1])
        if (operations.length) {
          expect(file).toBe(owner)
          expect(operations).toEqual(['pattern.list', 'pattern.get', 'pattern.upsert', 'pattern.delete'])
          expect(source).not.toMatch(/project_id|run_token|bundled_id|source_selector/)
          callers.push(file)
        }
      }
    }
    expect(callers).toEqual([owner])
  })
})
