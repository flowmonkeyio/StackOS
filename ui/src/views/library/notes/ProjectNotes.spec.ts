import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import LibraryView from '../../LibraryView.vue'

vi.mock('@/lib/operations', () => ({ callOperation: vi.fn() }))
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
    const button = view.findAll('button').find(el => (el.attributes('aria-label') || el.text()) === name)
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
  it('previews prose or tags when unfiltered and preserves the matching snippet on search', async () => {
    const snippet = '---\ntags: [demo]\naliases: [Walkthrough]\n---\n\n# Brief\n\nNext steps'
    const page = { items: [
      { ...brief, snippet },
      { ...brief, note_id: 'n2', path: 'Outline.md', snippet: '---\naliases: [Incomplete' },
    ], total: 2 }
    call.mockResolvedValue(page)
    const { view } = await open()
    const list = view.get('nav[aria-label="Project notes"]')
    expect(list.get('[role="status"]').text()).toContain('2')
    expect(list.text()).toContain('Next steps')
    expect(list.text()).not.toMatch(/aliases:|---|# Brief/)
    expect(list.text()).toContain('#demo')
    await list.get('input').setValue('Walkthrough')
    await list.get('form').trigger('submit')
    await flushPromises()
    expect(list.get('[aria-label="Open Plan/Brief.md"]').text()).toContain('aliases: [Walkthrough]')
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
      if (name === 'note.update') throw new ApiError('Stale revision', 409, {})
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
    expect(view.find('[aria-label="Open Plan/Brief.md"]').exists()).toBe(false)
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
    expect(view.get('article').findAll('button')).toHaveLength(1)
    expect(view.get('article code').text()).toBe('[[Video]]')
    await view.get('article button').trigger('click')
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
    expect(view.get('article').findAll('button')).toHaveLength(1)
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
    await view.get('article button').trigger('click')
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
    call.mockImplementation(async (_name, args) => args.project_id === 1
      ? new Promise(resolve => { reply = resolve }) : { items: [], total: 0 })
    const { view, router } = await open()
    await router.push('/projects/2/library?tab=notes')
    await flushPromises()
    reply({ items: [brief], total: 1 })
    await flushPromises()
    expect(view.text()).not.toContain('Brief')
    expect(call.mock.lastCall?.[1].project_id).toBe(2)
  })
})
