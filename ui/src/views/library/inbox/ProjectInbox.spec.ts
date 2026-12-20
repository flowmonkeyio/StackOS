import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import LibraryView from '../../LibraryView.vue'

vi.mock('@/lib/operations', () => ({ callOperation: vi.fn() }))
const call = vi.mocked(callOperation)
const row = {
  message_id: 'a'.repeat(32), from_project_name: 'Northwind', from_project_id: 9,
  subject: 'Import stopped', created_at: '2026-12-19T09:20:00', kind: 'failure',
  read_at: null, archived_at: null,
}
const second = { ...row, message_id: 'b'.repeat(32), subject: 'Dry run', kind: 'feature_request' }
const page = { items: [row], unread_count: 1, next_cursor: null }
const empty = { items: [], unread_count: 0, next_cursor: null }
const wrappers: ReturnType<typeof mount>[] = []

async function open(tab = 'inbox') {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id/library', component: LibraryView }] })
  await router.push('/projects/1/library?tab=' + tab)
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
    const button = view.findAll('.project-inbox button,header button').find(el => {
      if (el.attributes('data-message')) return el.text().includes(name)
      if (name === 'Unread') return el.text().startsWith('Unread')
      return (el.attributes('aria-label') || el.text()) === name
    })
    expect(button, name).toBeTruthy()
    await button!.trigger('click')
    await flushPromises()
  }
  return { view, router, click }
}

afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  call.mockReset()
  document.body.innerHTML = ''
})

describe('Library Inbox', () => {
  it('requests only a scoped count on other tabs and rejects late counts after navigation', async () => {
    let finish!: (result: unknown) => void
    let total = 9
    call.mockImplementation(async (name, args) => {
      if (name === 'note.search') return { items: [], total: 0 }
      if (name !== 'inbox.list') throw new Error('Unexpected operation')
      if (!args.count_only) return page
      if (args.project_id === 1) return new Promise(resolve => { finish = resolve })
      if (total < 0) throw new ApiError('Unavailable', 403, {})
      return { ...empty, unread_count: total }
    })
    const { view, router, click } = await open('notes')
    const badge = () => view.get('#cs-tab-inbox').text()
    expect(call.mock.calls.filter(([op]) => op === 'inbox.list')).toEqual([
      ['inbox.list', { project_id: 1, count_only: true }],
    ])
    expect(badge()).toBe('Inbox')
    await router.push('/projects/2/library?tab=notes')
    await flushPromises()
    finish({ ...empty, unread_count: 42 })
    await flushPromises()
    expect(badge()).toContain('9')
    total = 0
    await click('Refresh Library')
    expect(badge()).toContain('0')
    total = -1
    await click('Refresh Library')
    expect(badge()).toBe('Inbox')
    await router.push('/projects/1/library?tab=notes')
    await flushPromises()
    await router.push('/projects/1/library?tab=inbox')
    await flushPromises()
    finish({ ...empty, unread_count: 42 })
    await flushPromises()
    expect(badge()).toBe('Inbox1')
  })

  it('keeps the project total when filtering loaded and unloaded senders and pages by ID', async () => {
    call.mockResolvedValueOnce(page)
      .mockResolvedValueOnce({ ...page, unread_count: 8, items: [] })
      .mockResolvedValueOnce({ ...page, unread_count: 8, next_cursor: row.message_id })
      .mockResolvedValueOnce({ ...page, unread_count: 8, items: [second] })
      .mockResolvedValueOnce({ ...page, unread_count: 8 })
    const { view, click } = await open()
    const search = async (text: string) => {
      await view.get('input[type=search]').setValue(text)
      await view.get('form[role=search]').trigger('submit')
      await flushPromises()
    }
    await search('A missing name')
    expect(call.mock.lastCall?.[1]).toMatchObject({ sender_query: 'A missing name', from_project_id: null })
    expect(view.text()).toContain('No matching messages')
    expect(view.get('#cs-tab-inbox').text()).toContain('8')
    await search('#9')
    expect(call.mock.lastCall?.[1]).toMatchObject({ sender_query: null, from_project_id: 9, cursor: null })
    await click('Load more')
    expect(call.mock.lastCall?.[1]).toMatchObject({ from_project_id: 9, cursor: row.message_id })
    expect(view.findAll('[data-message]')).toHaveLength(2)
    await click('Unread')
    expect(call.mock.lastCall?.[1]).toMatchObject({ folder: 'unread', from_project_id: 9, cursor: null })
    await search('#9007199254740993')
    expect(view.text()).toContain('Enter a positive project ID')
    expect(call).toHaveBeenCalledTimes(5)
  })

  it('keeps the confirmed write when the total fails and recovers on refresh', async () => {
    const read = { ...row, read_at: row.created_at }
    call.mockResolvedValueOnce(page).mockResolvedValueOnce({ ...row, body: 'Report' })
      .mockResolvedValueOnce({ data: read }).mockRejectedValueOnce(new Error())
      .mockResolvedValueOnce({ ...empty, items: [read] })
    const { view, click } = await open()
    await click(row.subject)
    await click('Mark read')
    expect(view.get('#cs-tab-inbox').text()).toBe('Inbox')
    expect(view.text()).toContain('Unread count unavailable')
    expect(view.text()).not.toMatch(/Mark read|Could not confirm/)
    await click('Refresh Library')
    expect(view.text()).not.toContain('Unread count unavailable')
    expect(view.get('#cs-tab-inbox').text()).toContain('0')
  })

  it('does not let a stale count overwrite a fresh page, even on access loss', async () => {
    let settle!: (result: unknown) => void
    const read = { ...row, read_at: row.created_at }
    call.mockResolvedValueOnce(page).mockResolvedValueOnce({ ...read, body: 'Report' })
      .mockImplementationOnce(() => new Promise(resolve => { settle = resolve }))
      .mockResolvedValueOnce({ ...page, unread_count: 25, items: [read] })
      .mockResolvedValueOnce({ data: { ...read, archived_at: row.created_at } })
      .mockRejectedValueOnce(new ApiError('Denied', 403, {}))
    const { view, click } = await open()
    await click(row.subject)
    await click('Refresh Library')
    settle(empty)
    await flushPromises()
    expect(view.get('#cs-tab-inbox').text()).toContain('25')
    await click('Archive')
    expect(view.get('#cs-tab-inbox').text()).toBe('Inbox')
    expect(view.text()).toContain('Inbox access changed')
    expect(view.find('article, [data-message]').exists()).toBe(false)
  })

  it('closes a displaced reader when another project reader archived it and ignores a late reply after exit', async () => {
    const moved = { ...row, body: 'Report', archived_at: row.created_at, read_at: row.created_at }
    const next = { ...page, items: [second], next_cursor: second.message_id }
    let finish!: (result: unknown) => void
    call.mockResolvedValueOnce(page).mockResolvedValueOnce({ ...row, body: 'Report' })
      .mockResolvedValueOnce(next).mockResolvedValueOnce(moved)
      .mockResolvedValueOnce({ ...second, body: 'Another report' })
      .mockResolvedValueOnce({ ...page, next_cursor: row.message_id })
      .mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
      .mockResolvedValueOnce(empty)
    const { view, click, router } = await open()
    await click(row.subject)
    await click('Refresh Library')
    expect(call.mock.lastCall).toEqual(['inbox.get', { project_id: 1, message_id: row.message_id }])
    expect(view.find('article').exists()).toBe(false)
    await click(second.subject)
    await click('Refresh Library')
    await router.push('/projects/2/library?tab=inbox')
    await flushPromises()
    finish({ ...second, body: 'Late reply' })
    await flushPromises()
    expect(view.text()).toContain('No messages yet')
    expect(view.text()).not.toMatch(/Late reply|Another report/)
  })

  it('updates an open message when Load more brings back its newly read row', async () => {
    const report = { ...row, body: 'First message' }
    call.mockResolvedValueOnce(page).mockResolvedValueOnce(report)
      .mockResolvedValueOnce({ items: [second], unread_count: 2, next_cursor: second.message_id })
      .mockResolvedValueOnce(report)
      .mockResolvedValueOnce({ ...page, items: [{ ...row, read_at: row.created_at }] })
    const { view, click } = await open()
    await click(row.subject)
    await click('Refresh Library')
    await click('Load more')
    expect(view.get('article').text()).toContain('First message')
    expect(view.get('article').text()).not.toContain('Mark read')
    expect(view.get('[aria-current="true"]').text()).toContain(row.subject)
    expect(view.get('#cs-tab-inbox').text()).toContain('1')
  })

  it.each(['Inbox', 'Unread'])('retires a displaced message when the last %s page no longer contains it', async folder => {
    const report = { ...row, body: 'First message' }
    call.mockResolvedValueOnce(page)
    if (folder === 'Unread') call.mockResolvedValueOnce(page)
    call.mockResolvedValueOnce(report)
      .mockResolvedValueOnce({ items: [second], unread_count: 2, next_cursor: second.message_id })
      .mockResolvedValueOnce(report)
      .mockResolvedValueOnce({ ...empty, unread_count: 1 })
    const { view, click } = await open()
    if (folder === 'Unread') await click('Unread')
    await click(row.subject)
    await click('Refresh Library')
    expect(view.get('article').text()).toContain('First message')
    await click('Load more')
    expect(view.find('article').exists()).toBe(false)
    expect(view.text()).not.toMatch(/Mark read|Load more/)
    expect(view.get('[data-message]').text()).toContain(second.subject)
    expect(view.get('#cs-tab-inbox').text()).toContain('1')
  })

  it('preserves a valid selection on an earlier page when Load more exhausts the list', async () => {
    call.mockResolvedValueOnce({ ...page, next_cursor: row.message_id })
      .mockResolvedValueOnce({ ...row, body: 'First message' })
      .mockResolvedValueOnce({ ...page, items: [second] })
    const { view, click } = await open()
    await click(row.subject)
    await click('Load more')
    expect(view.get('article').text()).toContain('First message')
    expect(view.get('[aria-current="true"]').text()).toContain(row.subject)
    expect(call).toHaveBeenCalledTimes(3)
  })

  it('keeps content inert, state explicit and the selected message out of the URL', async () => {
    const body = '**Evidence** [site](https://example.test) ![image](https://example.test/a) <img src="/b"> [^1] [[Note]]'
    call.mockResolvedValueOnce(page).mockResolvedValueOnce({ ...row, body })
    const { view, router, click } = await open()
    expect(call).toHaveBeenCalledTimes(1)
    expect(call.mock.calls[0][0]).toBe('inbox.list')
    expect(view.find('#cs-tab-inbox').attributes('aria-selected')).toBe('true')
    expect(view.text()).not.toMatch(/Browse plugins|New note|Reply|Compose/)
    await click(row.subject)
    expect(call.mock.calls.map(args => args[0])).toEqual(['inbox.list', 'inbox.get'])
    expect(call.mock.calls[1][1]).toMatchObject({ project_id: 1, message_id: row.message_id })
    expect(view.get('article strong').text()).toBe('Evidence')
    expect(view.get('article').text()).toContain('site (https://example.test)')
    expect(view.get('article').text()).toContain('image (https://example.test/a)')
    expect(view.find('article a, article img, article [data-note-index]').exists()).toBe(false)
    expect(view.text()).toContain('Mark read')
    expect(router.currentRoute.value.query).toEqual({ tab: 'inbox' })
  })

  it('discards held detail after newer selection and on project switch', async () => {
    let settle!: (value: unknown) => void
    const held = () => new Promise(resolve => { settle = resolve })
    call.mockResolvedValueOnce({ ...page, items: [row, second] }).mockImplementationOnce(held)
      .mockResolvedValueOnce({ ...second, body: 'New selection' }).mockImplementationOnce(held)
      .mockResolvedValueOnce(empty)
    const { view, router, click } = await open()
    await click(row.subject)
    await click(second.subject)
    settle({ ...row, body: 'Old selection' })
    await flushPromises()
    expect(view.get('article').text()).toContain('New selection')
    await click(row.subject)
    await router.push('/projects/2/library?tab=inbox')
    await flushPromises()
    settle({ ...row, body: 'Old project' })
    await flushPromises()
    expect(call.mock.lastCall?.[1]).toMatchObject({ project_id: 2 })
    expect(view.text()).toContain('No messages yet')
    expect(view.text()).not.toMatch(/New selection|Old project|Northwind/)
    expect(view.find('article').exists()).toBe(false)
  })

  it('keeps a failed next page retry on the same cursor and ignores outdated filter results', async () => {
    let settle!: (value: unknown) => void
    call.mockResolvedValueOnce({ ...page, next_cursor: row.message_id })
      .mockRejectedValueOnce(new Error()).mockResolvedValueOnce({ ...page, items: [second] })
      .mockImplementationOnce(() => new Promise(resolve => { settle = resolve })).mockResolvedValueOnce(empty)
    const { view, click } = await open()
    await click('Load more')
    expect(view.text()).toContain(row.subject)
    await click('Retry')
    expect(call.mock.lastCall?.[1]).toMatchObject({ project_id: 1, cursor: row.message_id })
    expect(view.text()).toContain(second.subject)
    await click('Unread')
    await click('Archived')
    settle(page)
    await flushPromises()
    expect(call.mock.lastCall?.[1]).toMatchObject({ folder: 'archived' })
    expect(view.text()).not.toContain(row.subject)
    expect(view.text()).toContain('No archived messages')
  })

  it('reconciles an archive by another reader on open and retires content after access changes', async () => {
    call.mockResolvedValueOnce(page)
      .mockResolvedValueOnce({ ...row, body: 'A report', read_at: row.created_at, archived_at: row.created_at })
      .mockResolvedValueOnce(empty)
      .mockRejectedValueOnce(new ApiError('Unavailable', 503, {}))
      .mockRejectedValueOnce(new ApiError('Denied', 422, { detail: 'Denied', data: { code: 'missing_scope' } }))
    const { view, click } = await open()
    await click(row.subject)
    expect(view.find('[data-message]').exists()).toBe(false)
    expect(view.get('[role=group]').text()).toContain('Unread 0')
    expect(view.get('article').text()).toContain('Archived')
    expect(view.get('article').findAll('button').map(button => button.text())).toEqual(['All messages'])
    await click('Refresh Library')
    expect(view.text()).toContain('Refresh failed')
    expect(view.text()).toContain('A report')
    await click('Retry')
    expect(view.text()).toContain('Inbox access changed')
    expect(view.text()).not.toContain('A report')
  })

  it.each([
    ['Refresh Library', 'inbox.list'],
    [second.subject, 'inbox.get'],
    ['Mark read', 'inbox.markRead'],
    ['Archive', 'inbox.archive'],
  ])('retires the list, body and actions when %s reports project cleanup', async (action, operation) => {
    const conflict = new ApiError('Conflict', 409, {
      detail: 'project cleanup is incomplete; retry the confirmed deletion',
      code: -32008,
      data: { project_id: 1, cleanup: { status: 'incomplete' } },
    })
    call.mockResolvedValueOnce({ ...page, items: [row, second] })
      .mockResolvedValueOnce({ ...row, body: 'A report' })
      .mockRejectedValueOnce(conflict)
    const { view, click } = await open()
    await click(row.subject)
    expect(view.get('article').text()).toContain('A report')
    await click(action)
    expect(call.mock.lastCall?.[0]).toBe(operation)
    expect(view.text()).toContain('Inbox access changed')
    expect(view.find('article, [data-message]').exists()).toBe(false)
    expect(view.text()).not.toMatch(/A report|Northwind|Mark read|Unread 1/)
  })

  it('preserves a valid selection on a conflict unrelated to cleanup', async () => {
    const conflict = new ApiError('Conflict', 409, { detail: 'Conflict', code: -32008, data: { project_id: 1 } })
    call.mockResolvedValueOnce(page).mockResolvedValueOnce({ ...row, body: 'A report' })
      .mockRejectedValueOnce(conflict).mockResolvedValueOnce(page)
    const { view, click } = await open()
    await click(row.subject)
    await click('Refresh Library')
    expect(view.text()).toContain('Refresh failed')
    expect(view.get('article').text()).toContain('A report')
    await click('Retry')
    expect(view.text()).not.toContain('Refresh failed')
    expect(view.get('article').text()).toContain('A report')
  })

  it('removes the triaged message from Unread and keeps the next message focused', async () => {
    call.mockResolvedValueOnce(page).mockResolvedValueOnce({ ...page, items: [row, second], unread_count: 2 })
      .mockResolvedValueOnce({ ...row, body: 'A report' }).mockResolvedValueOnce({ data: { ...row, read_at: row.created_at } })
      .mockResolvedValueOnce({ ...empty, unread_count: 1 })
    const { view, click } = await open()
    await click('Unread')
    await click(row.subject)
    await click('Mark read')
    expect(call.mock.calls.at(-2)).toEqual(['inbox.markRead', { project_id: 1, message_id: row.message_id }])
    expect(call.mock.lastCall).toEqual(['inbox.list', { project_id: 1, count_only: true }])
    expect(view.find('article').exists()).toBe(false)
    expect(view.get('[role=group]').text()).toContain('Unread 1')
    expect(document.activeElement).toBe(view.get('[data-message]').element)
    expect(view.text()).not.toContain(row.subject)
  })

  it('reports failed loads and writes without claiming success, refreshes from the page header', async () => {
    const fail = new Error('untrusted payload')
    call.mockRejectedValueOnce(fail).mockResolvedValueOnce(page).mockRejectedValueOnce(fail)
      .mockResolvedValueOnce({ ...row, body: 'A report' }).mockRejectedValueOnce(fail)
      .mockResolvedValueOnce(empty)
    const { view, click } = await open()
    expect(view.text()).not.toContain('No messages yet')
    await click('Retry')
    await click(row.subject)
    await click('Retry')
    await click('Archive')
    expect(view.text()).toContain('A report')
    expect(view.text()).toContain('Mark read')
    expect(view.text()).not.toContain('untrusted payload')
    expect(view.get('article [role=status]').text()).toMatch(/refresh/i)
    await click('Refresh Library')
    expect(view.text()).toContain('No messages yet')
    expect(view.find('article').exists()).toBe(false)
  })
})
