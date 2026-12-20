import { expect, test as base, type Page, type Request } from '@playwright/test'
import { rmSync } from 'node:fs'

import { checkOverrides, isolatedEnv, ownedUrl, privateHome, readOperation, withDaemon, type Daemon } from './daemon'

export { expect, type Daemon }
// Provider sign-in, session changes, verification and work execution must be
// fulfilled by an explicit page fixture. Allow local configuration and editing
// the disposable daemon's notes and Inbox state only through named operations.
export function allowedRequest(method: string, path: string): boolean {
  if (method === 'GET') return !path.startsWith('/mcp') && !path.includes('/auth/oauth/')
  const operation = path.match(/^\/api\/v1\/operations\/([\w.]+)\/call$/)?.[1]
  if (operation) return method === 'POST' && (readOperation(operation) || [
    'tracker.configureDelivery', 'project.move',
    'inbox.markRead', 'inbox.archive',
    'note.create', 'note.update', 'note.move', 'note.trash', 'note.restore',
  ].includes(operation))
  if (/^\/api\/v1\/auth\/accounts\/[\w.-]+$/.test(path)) return ['PATCH', 'POST'].includes(method)
  if (/^\/api\/v1\/auth\/accounts\/[\w.-]+\/revoke$/.test(path)) return method === 'POST'
  return /^\/api\/v1\/projects\/\d+\/connections\/accounts\/[\w.-]+$/.test(path) && ['POST', 'DELETE'].includes(method)
}

const expectedErrors = new WeakMap<Page, { path: string; status: number }[]>()
export function expectHttpError(page: Page, path: string, status: number) {
  expectedErrors.get(page)!.push({ path, status })
}

export const test = base.extend<{ daemon: Daemon }>({
  daemon: async ({ serviceWorkers }, use, info) => {
    if (serviceWorkers !== 'block') throw new Error('Service workers would bypass the isolated request checks')
    const { trace, screenshot, video } = info.project.use
    if (trace !== 'off' || screenshot !== 'off' || video !== 'off') throw new Error('Disable fixture recording')
    await withDaemon(use)
  },
  launchOptions: [async ({ browserName }, use) => {
    if (browserName !== 'chromium') throw new Error('This fixture requires Chromium')
    checkOverrides(process.env)
    const home = privateHome()
    try {
      await use({ env: isolatedEnv(home), args: ['--no-proxy-server'] })
    } finally {
      rmSync(home, { recursive: true, force: true })
    }
  }, { scope: 'worker' }],
  baseURL: async ({ daemon }, use) => use(daemon.origin),
  context: async ({ context, daemon, baseURL }, use) => {
    if (baseURL !== daemon.origin) throw new Error('Unexpected browser origin')
    await context.route('**/*', async route => {
      daemon.live()
      const request = route.request()
      const { pathname } = ownedUrl(daemon.origin, request.url())
      if (pathname.endsWith('/operations/hostMcp.subscriptions/call')) {
        return route.fulfill({ json: { checked_at: new Date().toISOString(), readings: {}, selections: {} } })
      }
      if (pathname.endsWith('/operations/hostMcp.listAccounts/call')) {
        return route.fulfill({ json: { hosts: {} } })
      }
      if (!allowedRequest(request.method(), pathname)) {
        await route.abort()
        throw new Error(`Unexpected browser action ${request.method()} ${pathname}`)
      }
      await route.continue()
    })
    await use(context)
  },
  page: async ({ page }, use) => {
    const unexpected: string[] = []
    const expected: { path: string; status: number }[] = []
    const failedScripts = new WeakSet<Request>()
    expectedErrors.set(page, expected)
    page.on('response', response => {
      if (response.status() < 400) return
      const path = new URL(response.url()).pathname
      const index = expected.findIndex(item => item.path === path && item.status === response.status())
      if (index >= 0) {
        expected.splice(index, 1)
        if (response.request().resourceType() === 'script') failedScripts.add(response.request())
      } else unexpected.push(`${response.status()} ${path}`)
    })
    page.on('requestfailed', request => {
      const reason = request.failure()?.errorText
      // Chromium also aborts parsing the exact module that returned an expected HTTP failure.
      if (reason === 'net::ERR_ABORTED' && failedScripts.has(request)) return
      // SPA navigation aborts the previous view’s fetches and long-lived streams.
      if (reason === 'net::ERR_ABORTED' && ['fetch', 'eventsource'].includes(request.resourceType())) return
      unexpected.push(`${reason} ${new URL(request.url()).pathname}`)
    })
    page.on('console', msg => {
      if (!['error', 'warning'].includes(msg.type())) return
      // Chromium reports a second copy of each failed HTTP response.
      if (/^Failed to load resource: the server responded with a status of \d+/.test(msg.text())) return
      unexpected.push(`${msg.type()} at ${msg.location().url.split('?')[0]}:${msg.location().lineNumber}`)
    })
    page.on('pageerror', err => unexpected.push('Unhandled ' + err.name))
    await use(page)
    expect(unexpected).toEqual([])
    expect(expected, 'expected HTTP failures did not occur').toEqual([])
  },
})

export async function createProject(daemon: Daemon, input: {
  name: string
  slug: string
  domain: string
  niche?: string
  locale?: string
}) {
  const result = await daemon.api('/api/v1/projects', 'POST', {
    locale: 'en-US', niche: null, schedule_json: null, ...input,
  }) as { data: { id: number; name: string; slug: string } }
  return result.data
}

export function operation<T>(daemon: Daemon, name: string, args: Record<string, unknown>) {
  return daemon.api('/api/v1/operations/' + name + '/call', 'POST', {
    arguments: { response_mode: 'raw', ...args },
  }) as Promise<T>
}

export async function storeAccount(daemon: Daemon, input: {
  providerKey: string
  authMethodKey: string
  displayName: string
  fields: Record<string, unknown>
  attachProjectId?: number | null
}) {
  const result = await daemon.api('/api/v1/auth/accounts/' + encodeURIComponent(input.providerKey), 'POST', {
    auth_method_key: input.authMethodKey,
    display_name: input.displayName,
    fields: input.fields,
    attach_project_id: input.attachProjectId ?? null,
  }) as { data: { credential_ref: string } }
  return { credentialRef: result.data.credential_ref }
}

export async function attachAccount(daemon: Daemon, projectId: number, credentialRef: string) {
  await daemon.api(`/api/v1/projects/${projectId}/connections/accounts/${encodeURIComponent(credentialRef)}`, 'POST')
}

export async function getAccountEditState(daemon: Daemon, credentialRef: string) {
  return await daemon.api('/api/v1/auth/accounts/' + encodeURIComponent(credentialRef)) as {
    values: Record<string, unknown>; secret_present: Record<string, boolean>
  }
}
