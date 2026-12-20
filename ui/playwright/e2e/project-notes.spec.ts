import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import type { Page } from '@playwright/test'

import { createProject, expect, expectHttpError, operation, test } from '../helpers'

test.use({ reducedMotion: 'reduce' })

type Match = { note_id: string; path: string; etag: string }

function buttons(page: Page) {
  // Note rows and backlinks include their readable excerpt in the accessible name.
  return (name: string) => page.getByRole('button', { name, exact: !/^(Open |Backlink from )/.test(name) })
}

test('Notes shares Automations spacing and keeps keyboard focus when the sheet closes', async ({ daemon, page }) => {
  const project = await createProject(daemon, { name: 'Notebook', slug: 'notebook', domain: 'notebook.example.com' })
  const button = buttons(page)
  const tabGap = async () => {
    await page.evaluate(() => document.fonts.ready)
    const description = await page.locator('.ui-page-header__description').boundingBox()
    const tabs = await page.getByRole('tablist').boundingBox()
    return tabs!.y - description!.y - description!.height
  }
  await page.goto('/projects/' + project.id + '/schedules')
  await expect(button('Refresh automations')).toBeVisible()
  const gap = await tabGap()
  await page.goto('/projects/' + project.id + '/library?tab=notes')
  const list = page.getByRole('navigation', { name: 'Project notes' })
  const field = list.getByRole('searchbox', { name: 'Search notes' })
  await expect(list.getByText('No notes yet', { exact: true })).toBeVisible()
  await expect(page.getByText('Select a note')).toHaveCount(0)
  expect(await tabGap()).toBeCloseTo(gap)
  await expect(page.locator('.ui-page-shell > nav[aria-label="Library"]')).toBeVisible()
  await field.fill('absent')
  await expect(list.getByText('No matching notes')).toBeVisible()
  await expect(field).toBeFocused()
  await button('Clear search').press('Enter')
  await expect(field).toBeFocused()
  for (const width of [1280, 320]) {
    await page.setViewportSize({ width, height: 800 })
    await button('New note').press('Enter')
    await expect(page.getByLabel('Note path', { exact: true })).toBeFocused()
    await button('Cancel').press('Enter')
    await expect(field).toBeFocused()
  }
  await button('Trash').press('Enter')
  await expect(list.getByText('Trash is empty')).toBeVisible()
  await button('Back to notes').press('Enter')
  await expect(list.getByText('No notes yet')).toBeVisible()
})

test('a local brief links to its answer and stays in one project', async ({ daemon, page }) => {
  const project = await createProject(daemon, { name: 'Rehearsal', slug: 'demo', domain: 'demo.example.com' })
  const other = await createProject(daemon, { name: 'Elsewhere', slug: 'other', domain: 'other.example.com' })
  const library = (id: number) => '/projects/' + id + '/library?tab=notes'
  const button = buttons(page)
  const search = (project_id: number) =>
    operation<{ items: Match[]; total: number }>(daemon, 'note.search', { project_id, query: 'airplane' })

  await page.goto(library(project.id))
  await button('New note').press('Enter')
  await page.getByLabel('Note path', { exact: true }).fill('Demo/Brief')
  const body = '---\ntags: [demo]\n---\n\n# Brief\n\nTest in airplane mode. See [[Rehearsal]].'
  await page.getByLabel('Markdown', { exact: true }).fill(body)
  await button('Save note').press('Enter')
  await expect(button('Create Rehearsal').first()).toBeVisible()

  // Read through a second caller and check the plain file under the isolated home.
  const matches = await search(project.id)
  expect(matches.total).toBe(1)
  const brief = matches.items[0]
  expect(brief.path).toBe('Demo/Brief.md')
  const saved = await operation<Match & { body: string }>(daemon, 'note.get', {
    project_id: project.id, note_id: brief.note_id,
  })
  expect(saved.body).toBe(body)
  expect(saved.etag).toBe(brief.etag)
  expect(readFileSync(join(daemon.home, 'data/projects', String(project.id), 'notes', brief.path), 'utf8'))
    .toContain('Test in airplane mode.')
  expect((await search(other.id)).total).toBe(0)

  await button('Create Rehearsal').first().click()
  await page.getByLabel('Markdown', { exact: true }).fill('Bring a local copy.')
  await button('Save note').click()
  await button('Backlink from Demo/Brief.md').click()
  await expect(button('Export Markdown')).toBeVisible()
  const pending = page.waitForEvent('download')
  await button('Export Markdown').click()
  const download = await pending
  expect(download.suggestedFilename()).toBe('Brief.md')
  expect(readFileSync(await download.path(), 'utf8')).toBe(body)

  await page.reload()
  const field = page.getByLabel('Search notes', { exact: true })
  await field.fill('airplane')
  await field.press('Enter')
  await button('Open Demo/Brief.md').click()
  await button('Edit').click()
  expect((await field.boundingBox())!.width).toBeGreaterThan(120)
  await page.getByLabel('Markdown', { exact: true }).fill(body + '\n\nKeep a spare cable.')
  await button('Preview').click()
  await expect(page.getByText('Keep a spare cable.', { exact: true })).toBeVisible()
  await button('Save note').click()
  await expect(button('Edit')).toBeVisible()
  expect((await search(project.id)).items[0].etag).not.toBe(brief.etag)
  for (const theme of ['light', 'dark']) {
    await page.evaluate(value => { document.documentElement.dataset.theme = value }, theme)
    for (const [width, height] of [[1440, 900], [960, 608], [390, 844], [320, 640]]) {
      await page.setViewportSize({ width, height })
      await expect(button('Edit')).toBeVisible()
      await expect.poll(() => page.evaluate(() =>
        document.documentElement.scrollWidth <= document.documentElement.clientWidth,
      )).toBe(true)
    }
  }
  await button('Move to trash').press('Enter')
  await page.locator('[role="dialog"], [role="alertdialog"]').getByRole('button', { name: 'Move to trash' }).press('Enter')
  await expect(field).toBeFocused()
  await expect(button('Open Demo/Brief.md')).toHaveCount(0)
  expect((await search(project.id)).total).toBe(0)
  await button('Trash').click()
  await button('Open Demo/Brief.md').click()
  await button('Restore').click()
  await expect(button('Edit')).toBeVisible()
  await button('All notes').press('Enter')
  await expect(field).toBeFocused()
  await page.setViewportSize({ width: 1280, height: 800 })
  expect((await search(project.id)).items[0].note_id).toBe(brief.note_id)
  await page.goto(library(other.id))
  await expect(button('New note')).toBeVisible()
  await expect(button('Open Demo/Brief.md')).toHaveCount(0)
  await expect(page.getByText(/Test in airplane mode/)).toHaveCount(0)
})

test('a second writer cannot erase the draft or overwrite the saved revision', async ({ daemon, page, context }) => {
  const project = await createProject(daemon, { name: 'Studio', slug: 'studio', domain: 'studio.example.com' })
  const library = '/projects/' + project.id + '/library?tab=notes'
  const button = buttons(page)
  const source = page.getByLabel('Markdown', { exact: true })
  await page.goto(library)
  await button('New note').click()
  await page.getByLabel('Note path', { exact: true }).fill('Demo/Brief')
  await source.fill('First draft.')
  await source.press('Control+s')
  await button('Edit').click()
  await source.fill('My revision.')

  const other = await context.newPage()
  const failures: string[] = []
  other.on('pageerror', error => failures.push(error.name))
  other.on('response', response => {
    if (response.status() >= 400) failures.push(new URL(response.url()).pathname)
  })
  await other.goto(library)
  const second = buttons(other)
  await second('Open Demo/Brief.md').click()
  await second('Edit').click()
  await other.getByLabel('Markdown', { exact: true }).fill('---\naliases: [Showcase]\n---\nOther revision.')
  await second('Save note').click()
  await expect(other.getByRole('article').getByText('Other revision.', { exact: true })).toBeVisible()
  await expect(second('Open Demo/Brief.md')).toContainText('Other revision.')
  await expect(second('Open Demo/Brief.md')).not.toContainText('aliases:')
  await other.close()
  expect(failures).toEqual([])

  expectHttpError(page, '/api/v1/operations/note.update/call', 409)
  await button('Save note').click()
  await expect(button('Save a copy')).toBeVisible()
  await expect(source).toHaveValue('My revision.')
  await button('Save a copy').click()
  await expect(page.getByLabel('Note path', { exact: true })).toHaveValue('Demo/Brief copy.md')
  await source.fill('My revision. See [[Showc')
  await expect(button('Demo/Brief.md')).toBeVisible()
  await source.press('Enter')
  await expect(source).toHaveValue('My revision. See [[Demo/Brief.md]]')
  await button('Save note').click()
  await button('Move').click()
  await page.getByLabel('New path').fill('Archive/Alternate.md')
  await button('Save path').click()
  await expect(button('Open Archive/Alternate.md')).toBeVisible()
  await button('Open Demo/Brief.md').click()
  await expect(page.getByRole('article').getByText('Other revision.', { exact: true })).toBeVisible()
  await button('Backlink from Archive/Alternate.md').click()
  await button('Edit').click()
  await expect(source).toHaveValue('My revision. See [[Demo/Brief.md]]')
})

test('tag search matches properties and inline tags separately from ordinary text', async ({ daemon, page }) => {
  const project = await createProject(daemon, { name: 'Planning', slug: 'planning', domain: 'planning.example.com' })
  await page.goto('/projects/' + project.id + '/library?tab=notes')
  const button = buttons(page)
  for (const [path, body] of [
    ['Brief', '---\ntags: [research, launch]\n---\nFirst draft.'],
    ['Interviews', 'Follow up on findings. #Research #launch/mobile'],
    ['Archive', 'Research archive. `#research`'],
  ]) {
    await button('New note').click()
    await page.getByLabel('Note path', { exact: true }).fill(path)
    await page.getByLabel('Markdown', { exact: true }).fill(body)
    await button('Save note').click()
    await expect(button('Edit')).toBeVisible()
  }
  const search = page.getByLabel('Search notes', { exact: true })
  const results = page.getByRole('navigation', { name: 'Project notes' }).getByRole('button', { name: /^Open / })
  async function check(query: string, paths: string[]) {
    await search.fill(query)
    await search.press('Enter')
    await expect(results).toHaveCount(paths.length)
    for (const name of paths) await expect(button('Open ' + name + '.md')).toBeVisible()
  }
  await check('#RESEARCH', ['Brief', 'Interviews'])
  await check('#launch', ['Brief'])
  await check('#launch/mobile', ['Interviews'])
  await check('research', ['Archive', 'Brief', 'Interviews'])
})

test('a reader can jump to repeated headings and filter notes by tag on desktop and phone', async ({ daemon, page }) => {
  const project = await createProject(daemon, { name: 'Design', slug: 'design', domain: 'design.example.com' })
  await page.goto('/projects/' + project.id + '/library?tab=notes')
  const button = buttons(page)
  const field = page.getByRole('searchbox', { name: 'Search notes' })
  const row = button('Open Product/Why-project-notes.md')
  await button('New note').click()
  await page.getByLabel('Note path', { exact: true }).fill('Product/Why-project-notes')
  await page.getByLabel('Markdown', { exact: true }).fill(
    '---\ntags: [notes, agents]\naliases: [Notes rationale]\n---\n# Decisions\n\n## Sources\n\nThe first choice.\n\n#\n\n## Sources\n\nThe second choice.',
  )
  await button('Save note').click()
  for (const width of [1440, 320]) {
    await page.setViewportSize({ width, height: 800 })
    const choice = button('Sources').nth(1)
    await choice.press('Enter')
    await expect(button('Untitled section')).toHaveCount(0)
    const target = page.getByRole('article').getByRole('heading', { name: 'Sources' }).nth(1)
    await expect(target).toBeFocused()
    await expect(target).toBeInViewport()
    await expect(choice).toHaveAttribute('aria-current', 'location')
    const tag = button('Filter by #agents')
    if (width === 320) await tag.press('Enter')
    else await tag.click()
    await expect(field).toBeFocused()
    await expect(field).toHaveValue('#agents')
    await expect(row).toContainText('Why project notes')
    await expect(row).toContainText('The first choice.')
    await expect(row).not.toContainText('aliases:')
    await expect(row).not.toContainText('---')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true)
    await button('Clear input').click()
    await expect(field).toHaveValue('')
    await row.click()
  }
})
