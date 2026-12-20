import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { once } from 'node:events'
import { closeSync, constants, fstatSync, lstatSync, mkdtempSync, openSync, readFileSync, realpathSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import type { Readable } from 'node:stream'
import { fileURLToPath } from 'node:url'

const reads = new Set([
  'account.application.status', 'action.list', 'agentRequest.get', 'agentRequest.list',
  'backup.status', 'communicationProfile.accountUsage', 'communicationProfile.list',
  'communicationRoute.list', 'communicationSurface.list', 'communicationTarget.list',
  'context.snapshot', 'executionContext.artifact.list', 'executionContext.list',
  'finance.status', 'hostMcp.status', 'ingressEndpoint.status', 'integration.list',
  'inbox.list', 'inbox.get', 'note.search', 'note.get', 'note.links',
  'pattern.get', 'pattern.list', 'project.get', 'project.portfolio', 'projectAgent.list', 'projectAgent.get',
  'projectSetup.get', 'schedule.runs', 'tracker.activeTasks', 'tracker.activeTasksAll',
  'tracker.agentStats', 'tracker.agentStatsAll', 'tracker.deliveryCapacity', 'tracker.get',
  'tracker.taskActivity', 'tracker.taskResults', 'tracker.ticketCounts', 'tracker.ticketCountsAll',
])

export function fixtureRequest(method: string, path: string): boolean {
  if (path === '/api/v1/auth/accounts') return method === 'GET'
  if (path === '/api/v1/projects') return method === 'GET' || method === 'POST'
  if (/^\/api\/v1\/projects\/\d+$/.test(path)) return method === 'PATCH'
  if (/^\/api\/v1\/auth\/accounts\/[\w.-]+$/.test(path)) return method === 'POST' || method === 'GET'
  if (/^\/api\/v1\/projects\/\d+\/connections\/accounts\/[\w.-]+$/.test(path)) return method === 'POST'
  const operation = path.match(/^\/api\/v1\/operations\/([\w.]+)\/call$/)?.[1]
  return method === 'POST' && !!operation && (reads.has(operation) || [
    'inbox.send', // Test setup only. The browser can never send.
    'tracker.createTask', 'tracker.createTicket', 'tracker.updateTicket', 'tracker.updateTask', 'tracker.status', 'tracker.configureDelivery',
  ].includes(operation))
}

export function readOperation(name: string) {
  return reads.has(name)
}

const root = fileURLToPath(new URL('../../', import.meta.url))
const python = join(root, '.venv/bin/python')

export function checkOverrides(env: NodeJS.ProcessEnv) {
  if (Object.keys(env).some(key => key.startsWith('STACKOS_E2E_') ||
    ['PLAYWRIGHT_TEST_BASE_URL', 'PW_TEST_CONNECT_WS_ENDPOINT', 'NODE_USE_ENV_PROXY'].includes(key))) {
    throw new Error('Playwright owns the isolated daemon, connection and interpreter. Remove overrides.')
  }
}

export function privateHome() {
  // Never follow an inherited TMPDIR into application data.
  return mkdtempSync(join(realpathSync('/tmp'), 'stackos-pw-'))
}

export function isolatedEnv(home: string) {
  return { HOME: home, TMPDIR: home, PATH: '/usr/bin:/bin', LANG: 'en_US.UTF-8' }
}

export function ownedUrl(origin: string, path: string) {
  const url = new URL(path, origin)
  if (url.origin !== origin || url.username || url.password) {
    throw new Error('Refusing a foreign test destination')
  }
  return url
}

export function launchDaemon() {
  checkOverrides(process.env)
  const home = privateHome()
  // Keep the original directory open across spawn and exit. Its pathname can
  // be reused after the daemon cleans up, even before this worker resumes.
  const directory = openSync(home, constants.O_RDONLY | constants.O_DIRECTORY | constants.O_NOFOLLOW)
  const retire = () => {
    try {
      const current = lstatSync(home, { bigint: true, throwIfNoEntry: false })
      if (!current) return
      const owned = fstatSync(directory, { bigint: true })
      if (!current.isDirectory() || current.dev !== owned.dev || current.ino !== owned.ino) {
        throw new Error('Refusing to remove a replacement fixture directory')
      }
      // Spawn failure or a forced child exit can bypass the daemon's finally.
      rmSync(home, { recursive: true })
    } finally {
      closeSync(directory)
    }
  }
  try {
    const child = spawn(python, ['-I', join(root, 'ui/playwright/daemon.py')], {
      cwd: home, env: isolatedEnv(home), stdio: ['pipe', 'ignore', 'pipe', 'pipe', directory],
    })
    return { home, child, retire }
  } catch (error) {
    retire()
    throw error
  }
}

export async function withDaemon(use: (daemon: Daemon) => Promise<void>) {
  const { home, child, retire } = launchDaemon()
  try {
    const messages = createInterface({ input: child.stdio[3] as Readable })
    // Never copy raw server logs, response bodies or credentials to reports.
    let failure = ''
    child.stderr!.on('data', data => {
      const category = String(data).match(/\b\w+(?:Error|Exception):/)?.[0]
      if (category) failure = category
    })
    const exited = new Promise<number | null>(resolve => {
      child.once('error', err => { failure = err.name })
      child.once('close', resolve)
    })
    let ready = false
    const failures: unknown[] = []
    try {
      const message = await Promise.race([
        once(messages, 'line', { signal: AbortSignal.timeout(30_000) }).then(([line]) => line),
        exited.then(() => null),
      ])
      if (!message) throw new Error('Private daemon failed to start. ' + failure)
      const { pid, port, database, ui } = JSON.parse(message)
      if (pid !== child.pid || !Number.isSafeInteger(port) || port <= 0 || port > 65535 ||
        [5173, 5180, 5181].includes(port) || database !== join(home, 'data/stackos.db')) {
        throw new Error('Refusing an unverified daemon identity')
      }
      const origin = `http://127.0.0.1:${port}`
      const probe = async (path: string) => {
        const response = await fetch(origin + '/api/v1/' + path, {
          redirect: 'error', signal: AbortSignal.timeout(5_000),
        })
        if (!response.ok) throw new Error('Private daemon probe failed')
        return response.json()
      }
      const health = await probe('health')
      const bootstrap = await probe('auth/ui-token')
      if (health.db_status !== 'ok' || createHash('sha256').update(bootstrap.token).digest('hex') !== ui) {
        throw new Error('Private HTTP listener does not match the owned daemon')
      }
      const token = readFileSync(join(home, 'state/auth.token'), 'utf8').trim()
      const live = () => {
        if (!ready || !token || child.exitCode !== null || child.signalCode !== null) throw new Error('Private daemon stopped')
      }
      ready = true
      const api = async (path: string, method = 'GET', body?: unknown) => {
        live()
        const url = ownedUrl(origin, path)
        if (!path.startsWith('/api/v1/') || !fixtureRequest(method, url.pathname) || path.split('?')[0] !== url.pathname) throw new Error('Invalid fixture path')
        const response = await fetch(url, {
          method, redirect: 'error', signal: AbortSignal.timeout(15_000),
          headers: { Authorization: 'Bearer ' + token, 'content-type': 'application/json' },
          body: JSON.stringify(body),
        })
        if (!response.ok) throw new Error(`${method} ${url.pathname} returned ${response.status}`)
        return response.json()
      }
      if ((await api('/api/v1/projects?limit=1')).items.length !== 0) throw new Error('Fixture is not empty')
      await use({ origin, api, live, home, python })
    } catch (error) {
      failures.push(error)
    } finally {
      const verified = ready
      const unexpectedExit = child.exitCode !== null || child.signalCode !== null
      ready = false
      messages.close()
      child.stdin?.end()
      // Closing stdin also works when a runner dies. Kill only our own child
      // on a wedged shutdown and report a failed teardown to Playwright.
      const timeout = setTimeout(() => child.kill('SIGKILL'), 10_000)
      const code = await exited
      clearTimeout(timeout)
      if (verified && (unexpectedExit || code !== 0)) failures.push(new Error(`Private daemon exit ${code ?? child.signalCode}. ${failure}`))
    }
    if (failures.length === 1) throw failures[0]
    if (failures.length > 1) throw new AggregateError(failures, 'Fixture and daemon shutdown both failed')
  } finally {
    retire()
  }
}

export interface Daemon {
  origin: string
  api: (path: string, method?: string, body?: unknown) => Promise<unknown>
  live: () => void
  home: string
  python: string
}
