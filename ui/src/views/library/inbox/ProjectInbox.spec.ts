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

async function open() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id/library', component: LibraryView }] })
  await router.push('/projects/1/library?tab=inbox')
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
    const { view, click } = await open()
    await click('Unread')
    await click(row.subject)
    await click('Mark read')
    expect(call.mock.lastCall).toEqual(['inbox.markRead', { project_id: 1, message_id: row.message_id }])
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
