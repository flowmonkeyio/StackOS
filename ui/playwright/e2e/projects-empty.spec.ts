import { expect, test } from '../helpers'
import { existsSync } from 'node:fs'
import { checkOverrides, ownedUrl, withDaemon } from '../daemon'
import { createServer } from 'node:net'
import { once } from 'node:events'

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
