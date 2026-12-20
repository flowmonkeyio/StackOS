import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ApiError } from '@/lib/client'
import { copyTextToClipboard } from '@/lib/clipboard'
import { callOperation } from '@/lib/operations'
import LibraryView from '../../LibraryView.vue'

vi.mock('@/lib/operations', () => ({ callOperation: vi.fn() }))
vi.mock('@/lib/clipboard', () => ({ copyTextToClipboard: vi.fn() }))
const call = vi.mocked(callOperation)
const brief = {
  note_id: 'n1', path: 'Plan/Brief.md', title: 'Brief', etag: 'v1',
  tags: ['demo'], aliases: ['Walkthrough'], trashed: false,
  headings: ['Result'], body: '# Result\n\n[[Video]]',
}
const missing = { wiki: true, target: 'Video', status: 'missing', note_id: null, path: null, create_path: 'Video.md', fragment: '', context: '[[Video]]' }
const links = { outgoing: [missing], backlinks: [], outgoing_total: 1, backlinks_total: 0 }

const wrappers: ReturnType<typeof mount>[] = []
async function open() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id/library', component: LibraryView }] })
  await router.push('/projects/1/library?tab=notes')
  await router.isReady()
  const view = mount({ template: '<RouterView />' }, {
    attachTo: document.body,
    global: { plugins: [router, createPinia()], stubs: {
      teleport: true,
      ProjectPageHeader: { template: '<header><slot name="actions"/></header>' },
    } },
  })
  wrappers.push(view)
  await flushPromises()
  const click = async (name: string) => {
    const button = view.findAll('button').find(el => (el.attributes('aria-label') || el.text()) === name
      || (el.classes().includes('note-item') && 'Open ' + el.attributes('title') === name))
    expect(button, name).toBeTruthy()
    await button!.trigger('click')
    await flushPromises()
  }
  return { view, router, click }
}

afterEach(() => {
  for (const view of wrappers.splice(0)) view.unmount()
  call.mockReset()
  document.body.innerHTML = ''
})

describe('project notes in Library', () => {
  it('shows prose and readable names instead of raw metadata even on a tag or alias match', async () => {
    const snippet = '---\ntags: [demo]\naliases: [Walkthrough]\n---\n\n# Brief\n\nNext [steps](Plan%20A.md)'
    const page = { items: [
      { ...brief, snippet },
      { ...brief, note_id: 'n2', path: 'Why-project-notes.md', title: 'Why-project-notes', snippet: '---\naliases: [Incomplete' },
    ], total: 2 }
    call.mockResolvedValue(page)
    const { view } = await open()
    const list = view.get('nav[aria-label="Project notes"]')
    expect(list.get('[role="status"]').text()).toContain('2')
    expect(list.text()).toContain('Next steps')
    expect(list.text()).not.toMatch(/aliases:|---|# Brief/)
    expect(list.text()).toContain('#demo')
    expect(list.get('[title="Why-project-notes.md"]').text()).toContain('Why project notes')
    await list.get('input').setValue('Walkthrough')
    await list.get('form').trigger('submit')
    await flushPromises()
    expect(list.get('[title="Plan/Brief.md"]').text()).toContain('Next steps')
    expect(list.text()).not.toMatch(/aliases:|---|# Brief|%20/)
  })

  it.each([false, true])('applies a clicked tag to the right collection and returns focus (trash %s)', async trashed => {
    const tag = 'a'.repeat(512)
    const saved = { ...brief, trashed, tags: [tag] }
    call.mockImplementation(async name => {
      if (name === 'note.search') return { items: [saved], total: 1 }
      if (name === 'note.links') return links
      return saved
    })
    const { view, click } = await open()
    if (trashed) await click('Trash')
    await click('Open Plan/Brief.md')
    await click('Filter by #' + tag)
    const field = view.get<HTMLInputElement>('input[type=search]')
    expect(field.element.value).toBe('#' + tag)
    expect(document.activeElement).toBe(field.element)
    expect(call.mock.lastCall?.[1]).toMatchObject({ query: '#' + tag, trash: trashed, offset: 0 })
    await click('Clear input')
    expect(field.element.value).toBe('')
  })

  it('selects the right duplicate heading and copies a scoped reference with a manual fallback', async () => {
    const saved = { ...brief, headings: ['Plan', 'Results', 'Results'], body: '# Plan\n\n## Results\n\nA\n\n## Results\n\nB' }
    call.mockImplementation(async name => {
      if (name === 'note.search') return { items: [saved], total: 1 }
      if (name === 'note.links') return links
      return saved
    })
    const { view, click } = await open()
    await click('Open Plan/Brief.md')
    const results = view.findAll('button').filter(button => button.text() === 'Results')
    await results[1].trigger('click')
    const target = view.findAll('article h2')[1]
    expect(document.activeElement).toBe(target.element)
    expect(results[1].attributes('aria-current')).toBe('location')
    expect(target.attributes('data-current')).toBeDefined()
    const copy = vi.mocked(copyTextToClipboard).mockResolvedValueOnce(false).mockResolvedValueOnce(true)
    await click('Copy reference')
    const ref = copy.mock.lastCall![0]
    for (const value of ['project_id', '1', 'n1', 'Plan/Brief.md', 'Results', 'v1']) expect(ref).toContain(value)
    expect(view.text()).toContain(ref)
    await click('Copy reference')
    expect(view.text()).toContain('Reference copied')
    expect(view.text()).not.toContain(ref)
  })

  it.each([
    { before: '#\n\n', headings: ['Result', 'Final'], number: 1 },
    { before: '## ![](image.png)\n\n', headings: ['', 'Result', 'Final'], number: 2 },
    { before: '---\n# comment\n---   \ntags: [Alpha]\n---\n', headings: ['Result', 'Final'], number: 1 },
    { before: '---\r\n%YAML 1.2\r\n--- \r\ntags: [Alpha]\r\n---\r\n', headings: ['Result', 'Final'], number: 1 },
    { before: '---\ntags: [Alpha]\n---   \nText\n\n---\n', headings: ['Result', 'Final'], number: 1 },
  ])('navigates and cites the saved heading after $before', async ({ before, headings, number }) => {
    const target = { ...missing, target: 'Target', note_id: 'n2', path: 'Target.md', create_path: null, fragment: 'Result', status: 'resolved' }
    call.mockImplementation(async (name, args) => {
      if (name === 'note.search') return { items: [brief], total: 1 }
      if (name === 'note.links') return { ...links, outgoing: [target] }
      return args.note_id === brief.note_id ? { ...brief, body: '[[Target#Result]]' }
        : { ...brief, note_id: 'n2', path: 'Target.md', body: before + '## Result\n\n## Final', headings }
    })
    const { view, click } = await open()
    await click('Open Plan/Brief.md')
    await view.get('article [data-note-index]').trigger('click')
    await flushPromises()
    expect(document.activeElement?.textContent).toBe('Result')
    expect(view.findAll('aside section:first-child button').map(node => node.text())).toEqual(['Result', 'Final'])
    if (before.includes('Alpha')) expect(view.get('article details').text()).toContain('tags: [Alpha]')
    if (before.includes('Text')) expect(view.get('article .cs-markdown').text()).toContain('Text')
    await click('Final')
    await click('Result')
    const copy = vi.mocked(copyTextToClipboard).mockResolvedValueOnce(true)
    await click('Copy reference')
    expect(JSON.parse(copy.mock.lastCall![0])).toMatchObject({ heading: 'Result', heading_number: number })
  })

  it.each([0, 1])('retires link actions when the selected note changed on page offset %i', async offset => {
    call.mockImplementation(async (name, args) => {
      if (name === 'note.search') return { items: [brief], total: 1 }
      if (name === 'note.links') return { ...links, source_etag: args.offset === offset ? 'v2' : 'v1', outgoing_total: 2 }
      return brief
    })
    const { view, click } = await open()
    await click('Open Plan/Brief.md')
    if (offset) await click('Load more links')
    expect(view.text()).toContain('This note changed')
    expect(view.find('[data-note-index]').exists()).toBe(false)
    expect(view.text()).not.toContain('Create Video')
    expect(view.find('[aria-label="Create Video"]').exists()).toBe(false)
    await click('Reload note')
    expect(call.mock.calls.filter(([name]) => name === 'note.get')).toHaveLength(2)
  })

  it('shows where a backlink points and warns if the requested section is gone', async () => {
    const broken = { ...missing, target: 'Target', note_id: 'n2', path: 'Target.md', create_path: null, fragment: 'Absent' }
    const backlink = { ...broken, note_id: brief.note_id, path: brief.path, context: 'Read [this](Target.md#Absent)' }
    call.mockImplementation(async (name, args) => {
      if (name === 'note.search') return { items: [brief], total: 1 }
      if (name === 'note.links') return args.note_id === brief.note_id
        ? { ...links, outgoing: [broken] }
        : { outgoing: [], outgoing_total: 0, backlinks_total: 1, backlinks: [backlink] }
      return args.note_id === brief.note_id ? { ...brief, body: '[[Target#Absent]]' }
        : { ...brief, note_id: 'n2', path: 'Target.md', body: '# Here', headings: ['Here'] }
    })
    const { view, click } = await open()
    await click('Open Plan/Brief.md')
    await view.get('article [data-note-index]').trigger('click')
    await flushPromises()
    expect(view.get('article').text()).toContain('Could not find the heading “Absent”')
    expect(view.get('aside[aria-label="Note navigation"]').text()).toContain('Missing heading “Absent”')
    const link = view.findAll('aside button').find(row => row.text().includes('Backlink from'))!
    expect(link.text()).toContain('Read this')
    expect(link.text()).not.toContain('Target.md#')
    await link.trigger('click')
    await flushPromises()
    expect(view.get('article').text()).not.toContain('Could not find the heading')
    expect(call.mock.calls.filter(([name]) => name === 'note.get').at(-1)?.[1].note_id).toBe(brief.note_id)
  })

  it('refreshes the loaded results without dropping a later selected note', async () => {
    const items = Array.from({ length: 110 }, (_, i) => ({
      ...brief, note_id: 'id' + i, title: 'Note ' + i, path: 'Note ' + i + '.md',
    }))
    call.mockImplementation(async (name, args) => {
      if (name === 'note.search') {
        const start = Number(args.offset)
        return { items: items.slice(start, start + Number(args.limit)), total: items.length }
      }
      if (name === 'note.links') return links
      return items[105]
    })
    const { view, click } = await open()
    await click('Load more')
    await click('Load more')
    await click('Open Note 105.md')
    await click('Refresh Library')
    expect(view.get('[title="Note 105.md"]').attributes('aria-current')).toBe('true')
    expect(view.findAll('.note-item')).toHaveLength(110)
  })

  it('reports the affected link when a move is refused and does not suggest a copy for a storage error', async () => {
    call.mockImplementation(async name => {
      if (name === 'note.search') return { items: [brief], total: 1 }
      if (name === 'note.links') return links
      if (name === 'note.move') throw new ApiError('Move would break links.', 409, { detail: 'Move would break links.', data: { path: 'Origin.md', target: 'Brief' } })
      if (name === 'note.update') throw new ApiError('Project notes exceed the collection size limit.', 409, {})
      return brief
    })
    const { view, click } = await open()
    await click('Open Plan/Brief.md')
    await click('Move')
    await view.get('input:not([type=search])').setValue('Elsewhere')
    await click('Save path')
    expect(view.text()).toContain('Origin.md')
    await view.get('input:not([type=search])').setValue('Plan/Brief.md')
    await click('Cancel')
    await click('Edit')
    await view.get('textarea').setValue('Keep me')
    await click('Save note')
    expect(view.text()).toContain('collection size limit')
    expect(view.text()).not.toContain('Save a copy')
    expect(view.get<HTMLTextAreaElement>('textarea').element.value).toBe('Keep me')
  })

  it('distinguishes the pending read, failure and empty list with working recovery', async () => {
    let fail!: (error: Error) => void
    call.mockImplementationOnce(() => new Promise((_, reject) => { fail = reject }))
      .mockResolvedValue({ items: [], total: 0 })
    const { view, click } = await open()
    const list = view.get('nav[aria-label="Project notes"]')
    expect(view.text()).not.toContain('Select a note')
    expect(list.get('h2').text()).toBe('Notes')
    expect(list.text()).toContain('Searching…')
    expect(view.find('.ui-empty-state').exists()).toBe(false)
    fail(new Error('Offline'))
    await flushPromises()
    expect(list.text()).toContain('Could not load project notes')
    expect(view.find('.ui-empty-state').exists()).toBe(false)
    await click('Retry')
    expect(list.get('h2').text()).toContain('0')
    expect(view.findAll('.ui-empty-state')).toHaveLength(1)
    expect(list.text()).toContain('No notes yet')
    await click('Trash')
    expect(list.get('h2').text()).toContain('Trash')
    expect(list.text()).toContain('Trash is empty')
    expect(list.text()).not.toContain('No notes yet')
    expect(call.mock.lastCall?.[1]).toMatchObject({ trash: true, query: '' })
  })

  it('keeps search focus, the reader and the draft when a filter has no results', async () => {
    call.mockImplementation(async (name, args) => {
      if (name === 'note.search') return args.query ? { items: [], total: 0 } : { items: [brief], total: 1 }
      if (name === 'note.links') return links
      return brief
    })
    const { view, click } = await open()
    const search = view.get<HTMLInputElement>('[aria-label="Search notes"]')
    async function filter(query: string) {
      search.element.focus()
      await search.setValue(query)
      await view.get('[role="search"]').trigger('submit')
      await flushPromises()
      expect(document.activeElement).toBe(search.element)
      expect(view.text()).toContain('No matching notes')
    }
    await click('Open Plan/Brief.md')
    const article = view.get('article').element
    await filter('zzz')
    expect(view.get('article').element).toBe(article)
    await click('Clear search')
    expect(document.activeElement).toBe(search.element)
    expect(search.element.value).toBe('')
    await click('Edit')
    const draft = view.get<HTMLTextAreaElement>('textarea').element
    await view.get('textarea').setValue('Unsaved changes')
    await filter('zzz')
    expect(view.get('textarea').element).toBe(draft)
    expect(draft.value).toBe('Unsaved changes')
  })

  it('creates Markdown, reads it, offers a missing target and guards the new draft', async () => {
    call.mockImplementation(async name => {
      if (name === 'note.search') return { total: 0, items: [] }
      if (name === 'note.links') return links
      if (name === 'note.create') return { project_id: 1, run_id: null, data: brief }
      return brief
    })
    const { view, click, router } = await open()
    expect(call).toHaveBeenCalledWith('note.search', expect.objectContaining({ project_id: 1 }), expect.anything())
    await click('New note')
    await view.get('input[aria-label="Note path"]').setValue('Plan/Brief')
    await view.get('textarea').setValue(brief.body)
    await click('Save note')
    expect(call).toHaveBeenCalledWith('note.create', expect.objectContaining({ project_id: 1, path: brief.path, body: brief.body }))
    expect(view.get('article').text()).toContain('Result')
    await click('Create Video')
    expect(view.get<HTMLInputElement>('input[aria-label="Note path"]').element.value).toContain('Video')
    await view.get('textarea').setValue('Keep this draft')
    const pending = router.push('/projects/2/library?tab=notes')
    await flushPromises()
    await click('Keep editing')
    await pending
    expect(router.currentRoute.value.params.id).toBe('1')
    expect(view.get<HTMLTextAreaElement>('textarea').element.value).toBe('Keep this draft')
  })

  it('keeps a conflicting draft without retrying with a newer etag', async () => {
    call.mockImplementation(async name => {
      if (name === 'note.search') return { items: [brief], total: 1 }
      if (name === 'note.links') return links
      if (name === 'note.update') throw new ApiError('Stale revision', 409, { detail: 'Stale revision', data: { code: 'stale_revision', etag: 'v2' } })
      return brief
    })
    const { view, click } = await open()
    await click('Open Plan/Brief.md')
    await click('Edit')
    await view.get('textarea').setValue('My draft')
    await click('Save note')
    expect(call).toHaveBeenCalledWith('note.update', { project_id: 1, note_id: 'n1', expected_etag: 'v1', body: 'My draft' })
    expect(view.get<HTMLTextAreaElement>('textarea').element.value).toBe('My draft')
    expect(view.text()).toContain('Save a copy')
    expect(call.mock.calls.filter(([op]) => op === 'note.update')).toHaveLength(1)
  })

  it.each(['note.search', 'note.update'])('keeps local edits and retires saved results after %s loses access', async denied => {
    let expired = false
    call.mockImplementation(async name => {
      if (expired && name === denied) throw new ApiError('Access denied', 403, {})
      if (name === 'note.search') return { items: [brief], total: 1 }
      if (name === 'note.links') return links
      return brief
    })
    const { view, click } = await open()
    await click('Open Plan/Brief.md')
    await click('Edit')
    await view.get('textarea').setValue('Personal draft')
    expired = true
    await click(denied === 'note.update' ? 'Save note' : 'Refresh Library')
    expect(view.get<HTMLTextAreaElement>('textarea').element.value).toBe('Personal draft')
    expect(view.find('[title="Plan/Brief.md"]').exists()).toBe(false)
    expect(view.text()).toContain('Access changed')
  })

  it('completes aliases beyond page one with an unambiguous path', async () => {
    call.mockImplementation(async (_, args) => {
      if (args.offset === 1) return { items: [{ ...brief, path: 'Brief.md' }], total: 2 }
      return { items: [{ ...brief, aliases: [] }], total: 2 }
    })
    const { view, click } = await open()
    await click('New note')
    const textarea = view.get<HTMLTextAreaElement>('textarea')
    await textarea.setValue('Find [[walk')
    await vi.waitFor(() => expect(view.find('[aria-label="Link suggestions"]').exists()).toBe(true))
    await textarea.trigger('keydown', { key: 'Enter' })
    expect(textarea.element.value).toBe('Find [[Brief.md]]')
  })

  it('keeps preview offline and only renders resolved actions outside code', async () => {
    const body = '[[Video]] and `[[Video]]`\n\n![Remote](https://example.org/file.png) [outside](https://example.org)\n\n<img src="/api/local"> <script>alert(1)</script>'
    call.mockImplementation(async name => {
      if (name === 'note.search') return { items: [brief], total: 1 }
      if (name === 'note.links') return links
      return { ...brief, body }
    })
    const { view, click } = await open()
    await click('Open Plan/Brief.md')
    expect(view.get('article').find('img,a,script,[src],[href]').exists()).toBe(false)
    expect(view.get('article').findAll('[data-note-index]')).toHaveLength(1)
    expect(view.get('article code').text()).toBe('[[Video]]')
    await view.get('article [data-note-index]').trigger('click')
    await flushPromises()
    expect(view.get<HTMLInputElement>('input[aria-label="Note path"]').element.value).toBe('Video.md')
  })

  it('preserves a leading indented code block in the reader and draft preview', async () => {
    const body = '    [[Video]]\n\n[[Video]]'
    call.mockImplementation(async name => {
      if (name === 'note.search') return { items: [brief], total: 1 }
      if (name === 'note.links') return links
      return { ...brief, body }
    })
    const { view, click } = await open()
    await click('Open Plan/Brief.md')
    expect(view.get('article').findAll('[data-note-index]')).toHaveLength(1)
    expect(view.get('article pre code').text()).toBe('[[Video]]')
    await click('Edit')
    await click('Preview')
    expect(view.get('form pre code').text()).toBe('[[Video]]')
    expect(view.find('form [data-note-index]').exists()).toBe(false)
  })

  it('uses the resolved destination directory for missing relative Markdown links', async () => {
    call.mockImplementation(async name => {
      if (name === 'note.search') return { items: [brief], total: 1 }
      if (name === 'note.links') return { ...links, outgoing: [
        { ...missing, target: 'My video.md', create_path: 'My video.md' },
        { ...missing, wiki: false, target: 'My video.md', create_path: 'Plan/My video.md' },
      ] }
      return { ...brief, body: '[See this](My%20video.md) and [[My video.md]]' }
    })
    const { view, click } = await open()
    await click('Open Plan/Brief.md')
    await view.get('article [data-note-index]').trigger('click')
    await flushPromises()
    expect(view.get<HTMLInputElement>('input[aria-label="Note path"]').element.value).toBe('Plan/My video.md')
  })

  it('moves a note, confirms trash and restores its current revision', async () => {
    let current = { ...brief }
    call.mockImplementation(async (name, args) => {
      if (name === 'note.search') return { items: [current], total: 1 }
      if (name === 'note.links') return links
      if (name === 'note.move') current = { ...current, path: String(args.path), etag: 'v2' }
      if (name === 'note.trash') current = { ...current, trashed: true, etag: 'v3' }
      if (name === 'note.restore') current = { ...current, trashed: false, etag: 'v4' }
      return name === 'note.get' ? current : { project_id: 1, run_id: null, data: current }
    })
    const { view, click } = await open()
    await click('Open Plan/Brief.md')
    await click('Move')
    await view.get('input:not([type=search])').setValue('Drafts/Brief')
    await click('Save path')
    expect(call).toHaveBeenCalledWith('note.move', { project_id: 1, note_id: 'n1', expected_etag: 'v1', path: 'Drafts/Brief.md' })
    await click('Move to trash')
    expect(call.mock.calls.some(([name]) => name === 'note.trash')).toBe(false)
    await view.get('[role="dialog"] [data-variant="danger"]').trigger('click')
    await flushPromises()
    expect(call).toHaveBeenCalledWith('note.trash', { project_id: 1, note_id: 'n1', expected_etag: 'v2' })
    await click('Trash')
    await click('Open Drafts/Brief.md')
    await click('Restore')
    expect(call).toHaveBeenCalledWith('note.restore', { project_id: 1, note_id: 'n1', expected_etag: 'v3' })
    expect(view.get('article').text()).toContain('Result')
  })

  it('discards late replies when switching between projects', async () => {
    let reply!: (result: unknown) => void
    call.mockImplementation(async (name, args) => {
      if (name === 'inbox.list') return { items: [], next_cursor: null, unread_count: 1 }
      return args.project_id === 1 ? new Promise(resolve => { reply = resolve }) : { items: [], total: 0 }
    })
    const { view, router } = await open()
    await router.push('/projects/2/library?tab=notes')
    await flushPromises()
    reply({ items: [brief], total: 1 })
    await flushPromises()
    expect(view.text()).not.toContain('Brief')
    expect(call.mock.lastCall?.[1].project_id).toBe(2)
  })
})
