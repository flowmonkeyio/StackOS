import { expect, test } from '../helpers'
import { existsSync, lstatSync, mkdirSync, renameSync, rmdirSync, rmSync } from 'node:fs'
import { checkOverrides, launchDaemon, ownedUrl, privateHome, withDaemon } from '../daemon'
import { createServer } from 'node:net'
import { once } from 'node:events'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import type { Readable } from 'node:stream'

test('empty Projects catalog links to setup help and does not mutate the portfolio', async ({ page, daemon }) => {
  await page.goto('/projects')
  await expect(page.getByRole('heading', { level: 1, name: 'Workspace overview' })).toBeVisible()
  await page.getByRole('main').getByRole('link', { name: 'Projects', exact: true }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Projects' })).toBeVisible()
  await expect(page.getByText('Ready for your first project')).toBeVisible()
  await expect(page.getByRole('link', { name: 'Open getting started' })).toBeVisible()
  await expect(page.getByRole('button', { name: /^(New|Create) project$/ })).toHaveCount(0)
  await expect(daemon.api('/api/v1/projects?limit=1')).resolves.toMatchObject({ items: [] })
})

test('an occupied foreign listener, installed port and stale settings cannot redirect a fixture', async ({ daemon }) => {
  let contacts = 0
  const foreign = createServer(socket => { contacts++; socket.destroy() })
  foreign.listen(0, '127.0.0.1')
  await once(foreign, 'listening')
  try {
    const address = foreign.address()
    if (!address || typeof address === 'string') throw new Error('Missing test listener')
    const url = 'http://127.0.0.1:' + address.port
    for (const key of ['STACKOS_E2E_PORT', 'STACKOS_E2E_PYTHON', 'STACKOS_E2E_BASE_URL', 'STACKOS_E2E_TOKEN', 'PLAYWRIGHT_TEST_BASE_URL']) {
      expect(() => checkOverrides({ [key]: url })).toThrow('Remove overrides')
    }
    for (const path of [url, '//127.0.0.1:5180/api/v1/projects', 'http://localhost:5181', 'https://example.test']) {
      expect(() => ownedUrl(daemon.origin, path)).toThrow('foreign')
      await expect(daemon.api(path, 'POST')).rejects.toThrow('foreign')
    }
    for (const path of ['/api/v1/operations/runPlan.abort/call', '/api/v1/auth/accounts/fixture/test',
      '/api/v1/../v1/projects', '/api/v1/projects/1/delete', '/api/v1/operations/action.run/call']) {
      await expect(daemon.api(path, 'POST')).rejects.toThrow('Invalid fixture path')
    }
    expect(contacts).toBe(0)
  } finally {
    foreign.close()
    await once(foreign, 'close')
  }
})

test('a failing fixture retires its private home and rejects every subsequent helper call', async () => {
  let home = ''
  let stale!: () => Promise<unknown>
  await expect(withDaemon(async daemon => {
    home = daemon.home
    stale = () => daemon.api('/api/v1/projects')
    await expect(stale()).resolves.toMatchObject({ items: [] })
    throw new Error('Intentional fixture failure')
  })).rejects.toThrow('Intentional fixture failure')
  expect(existsSync(home)).toBe(false)
  await expect(stale()).rejects.toThrow('Private daemon stopped')
})

async function waitForDatabase(child: ReturnType<typeof launchDaemon>['child'], home: string) {
  for await (const line of createInterface({ input: child.stdio[3] as Readable })) {
    const { pid, database } = JSON.parse(line)
    expect(pid).toBe(child.pid)
    expect(database).toBe(join(home, 'data/stackos.db'))
    expect(existsSync(database)).toBe(true)
    return
  }
  throw new Error('Daemon exited before readiness')
}

for (const phase of ['during startup', 'after readiness']) {
  test('the daemon retires its own home when its worker exits ' + phase, async () => {
    const { home, child, retire } = launchDaemon()
    const ready = child.stdio[3] as Readable
    const exited = once(child, 'close')
    child.stderr!.resume()
    try {
      if (phase === 'after readiness') await waitForDatabase(child, home)
      // Reproduce worker loss without killing a Playwright process or relying on a timer.
      // Closing the readiness reader first also exercises the early broken pipe.
      ready.destroy()
      child.stdin!.end()
      const [code, signal] = await exited
      expect(existsSync(home), 'worker cleanup has not run').toBe(false)
      expect({ code, signal }).toEqual({ code: 0, signal: null })
    } finally {
      if (child.exitCode === null && child.signalCode === null) child.kill()
      await exited
      retire()
    }
  })
}

test('neither daemon nor worker removes a replacement directory at the old path', async () => {
  const { home, child, retire } = launchDaemon()
  const exited = once(child, 'close')
  const holder = privateHome()
  const moved = join(holder, 'original')
  let refused = false
  child.stderr!.on('data', chunk => { if (String(chunk).includes('Refusing to remove a replacement')) refused = true })
  let replacement: bigint | undefined
  try {
    await waitForDatabase(child, home)
    renameSync(home, moved)
    mkdirSync(home, { mode: 0o700 })
    replacement = lstatSync(home, { bigint: true }).ino
    child.stdin!.end()
    const [code, signal] = await exited
    expect({ code, signal, refused }).toEqual({ code: 1, signal: null, refused: true })
    expect(lstatSync(home, { bigint: true }).ino).toBe(replacement)
  } finally {
    if (child.exitCode === null && child.signalCode === null) child.kill()
    await exited
    try {
      if (replacement === undefined) retire()
      else expect(retire).toThrow('replacement fixture directory')
    } finally {
      if (replacement !== undefined && lstatSync(home, { bigint: true, throwIfNoEntry: false })?.ino === replacement) rmdirSync(home)
      rmSync(holder, { recursive: true })
    }
  }
})
