import type { DesktopTaskNotice } from '../../src/lib/desktop'
import { createProject, expect, test } from '../helpers'
import { ready } from '../routes'

test('desktop task notices stay near the top and keep all actions reachable on small screens', async ({ page, daemon }) => {
  await createProject(daemon, { name: 'Studio', slug: 'studio', domain: 'studio.example.org' })
  await page.addInitScript(() => {
    localStorage.setItem('cs:theme', 'dark')
    Object.assign(window, {
      stackosDesktop: {
        status: async () => ({}),
        onTaskNotice(listener: (notice: DesktopTaskNotice) => void) {
          const handler = (event: Event) => listener((event as CustomEvent).detail)
          window.addEventListener('test-notice', handler)
          return () => window.removeEventListener('test-notice', handler)
        },
      },
    })
  })
  await page.goto('/')
  await ready(page)
  const stack = page.getByRole('list', { name: 'Notifications' })
  const emit = (notice: DesktopTaskNotice) => page.evaluate(detail =>
    window.dispatchEvent(new CustomEvent('test-notice', { detail })), notice)
  const first: DesktopTaskNotice = {
    projectId: 1, taskId: 1, taskKey: 'first', revision: 1, tone: 'warning', nativeStatus: 'failed',
    title: 'Studio - Attention needed', body: 'Delivery stopped for “Publish project reports and discovery files”.',
    actionLabel: 'Open task',
  }
  await emit(first)
  await expect(stack).toBeVisible()
  await expect(stack.getByText('In-app only')).toBeVisible()
  await expect(stack).toHaveCSS('top', '16px')
  await expect(stack).toHaveCSS('right', '16px')
  await expect(stack).not.toContainText('🟡')
  await page.setViewportSize({ width: 320, height: 400 })
  for (const taskId of [2, 3]) {
    await emit({ ...first, taskId, taskKey: 'task-' + taskId, title: 'W'.repeat(100) + ' - Task failed',
      tone: 'danger', body: '“' + 'W'.repeat(100) + '” failed.' })
  }
  await expect(stack.getByRole('button')).toHaveCount(6)
  await expect(stack).toHaveCSS('top', '16px')
  expect(await stack.evaluate(el => el.scrollWidth <= el.clientWidth && el.getBoundingClientRect().bottom <= innerHeight)).toBe(true)
  for (const button of await stack.getByRole('button').all()) {
    await button.focus()
    await expect(button).toBeInViewport({ ratio: 1 })
  }
})
