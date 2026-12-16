import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'

import { PatternDetailSource, PatternSummarySource } from '@/api'
import type { SchemaPatternDetail as PatternDetail, SchemaPatternPage, SchemaWriteEnvelopePatternSummary } from '@/api'
import PatternsView from './PatternsView.vue'
import { ApiError } from '@/lib/client'
import { withDialogHistory } from '@/lib/dialogHistory'
import { formatAbsoluteDateTime, formatShortDate } from '@/lib/stackos/time'

const operation = vi.hoisted(() => vi.fn())
vi.mock('@/lib/operations', () => ({ callOperation: operation }))
const entry = (id = 1, extra: Partial<PatternDetail> = {}): PatternDetail => ({
  id,
  pattern_ref: `pattern:${id}`,
  key: `fixture-${id}`,
  title: `Guidance ${id}`,
  summary: 'When this applies',
  tags: ['arbitrary-topic'],
  etag: `${id}:1`,
  revision: 1,
  source: PatternDetailSource.custom,
  source_label: 'Custom',
  created_at: '2026-11-12T12:00:00Z',
  updated_at: '2026-11-12T12:00:00Z',
  body: 'Use [Vue](https://vuejs.org/guide/).\n\n```ts\nconst count = ref(0)\n```\n<script>bad()</script>',
  ...extra,
})
const page = (
  items: PatternDetail[] = [],
  next_cursor: number | null = null,
  catalog_total = items.length,
): SchemaPatternPage => ({
  items: items.map(({ body: _body, source, ...summary }) => ({
    ...summary,
    source: PatternSummarySource[source],
  })),
  next_cursor,
  total_estimate: catalog_total,
  catalog_total,
})
const receipt = (detail = entry()): SchemaWriteEnvelopePatternSummary => ({
  data: page([detail]).items[0]!, project_id: null, run_id: null,
})
const wrappers: VueWrapper[] = []
async function open(path = '/patterns') {
  const router = createRouter({
    history: withDialogHistory(createMemoryHistory()),
    routes: [
      { path: '/patterns/:patternId?', component: PatternsView },
      { path: '/elsewhere', component: { template: '<p>Elsewhere</p>' } },
    ],
  })
  await router.push(path)
  await router.isReady()
  const wrapper = mount(
    { template: '<RouterView />' },
    { attachTo: document.body, global: { plugins: [router] } },
  )
  wrappers.push(wrapper)
  await flushPromises()
  return { router, wrapper }
}
function button(text: string, root: ParentNode = document.body) {
  const target = [...root.querySelectorAll<HTMLButtonElement>('button')].find(
    (x) => x.textContent?.trim() === text,
  )
  if (!target) throw new Error(`Missing button: ${text}`)
  return target
}
async function click(text: string, root?: ParentNode) {
  button(text, root).click()
  await flushPromises()
}
async function field(label: string, value: string) {
  const labelNode = [...document.querySelectorAll('label')].find(
    (x) => x.textContent?.trim().replace('*', '').trim() === label,
  )!
  const input = document.getElementById(labelNode.htmlFor) as HTMLInputElement
  input.value = value
  input.dispatchEvent(new Event('input', { bubbles: true }))
  await flushPromises()
}
function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (error: unknown) => void
  const promise = new Promise<T>((a, b) => {
    resolve = a
    reject = b
  })
  return { promise, resolve, reject }
}

describe('Patterns', () => {
  beforeEach(() => {
    operation
      .mockReset()
      .mockImplementation(async (name) => name === 'pattern.list' ? page() : name === 'pattern.get' ? entry() : receipt())
  })
  afterEach(() => {
    wrappers.forEach((w) => w.unmount())
    wrappers.length = 0
    document.body.innerHTML = ''
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  it('retains only compatible reads, shows stale rows with retry and clears denied rows', async () => {
    operation.mockResolvedValueOnce(page([entry()]))
    const { wrapper } = await open()
    const pending = deferred<SchemaPatternPage>()
    operation.mockReturnValueOnce(pending.promise)
    const link = wrapper.get('a[href="/patterns/1"]').element
    await wrapper.get('button[aria-label="Refresh patterns"]').trigger('click')
    expect(wrapper.get('a[href="/patterns/1"]').element).toBe(link)
    expect(wrapper.text()).toContain('Refreshing patterns')
    pending.reject(new ApiError('Offline', 503, null))
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('Last checked')
    expect(button('Add pattern').disabled).toBe(true)
    operation.mockResolvedValueOnce(page([entry(2)]))
    await click('Retry')
    expect(wrapper.text()).toContain('Guidance 2')
    expect(button('Add pattern').disabled).toBe(false)
    operation.mockRejectedValueOnce(new ApiError('Denied', 403, null))
    await wrapper.get('[aria-label="Refresh patterns"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('Guidance 2')
    expect(wrapper.text()).toContain('access')
    expect(button('Add pattern').disabled).toBe(true)
  })

  it('keeps the list position and opener across detail, dirty Back and Escape', async () => {
    operation.mockImplementation(async name => name === 'pattern.list' ? page([entry()]) : entry())
    const { router, wrapper } = await open()
    await wrapper.get('input[type="search"]').setValue('Guidance')
    await flushPromises()
    const scroll = vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
    const y = vi.spyOn(window, 'scrollY', 'get').mockReturnValue(530)
    await wrapper.get('a[href="/patterns/1"]').trigger('click')
    await flushPromises()
    y.mockReturnValue(0)
    const edit = button('Edit pattern')
    edit.focus()
    await click('Edit pattern')
    await field('Title', 'Retained')
    router.back()
    await flushPromises()
    expect(document.querySelectorAll('[role="dialog"]')).toHaveLength(2)
    document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(document.querySelector<HTMLInputElement>('#pattern-editor input')?.value).toBe('Retained')
    router.back()
    await flushPromises()
    await click('Discard changes')
    expect(document.activeElement).toBe(edit)
    await click('Back to Patterns')
    expect(wrapper.get<HTMLInputElement>('input[type="search"]').element.value).toBe('Guidance')
    expect(document.activeElement).toBe(wrapper.get('a[href="/patterns/1"]').element)
    expect(scroll).toHaveBeenLastCalledWith(0, 530)
  })

  it.each(['list', 'detail'])('retires an open %s tag picker and its actions when access is revoked', async scope => {
    const record = entry(1, { title: 'Private title', tags: ['one', 'two', 'three', 'four', 'five', 'private-tag'] })
    const fromList = scope === 'list'
    operation.mockResolvedValueOnce(fromList ? page([record]) : record)
    const { wrapper } = await open(fromList ? '/patterns' : '/patterns/1')
    const pending = deferred<PatternDetail | SchemaPatternPage>()
    operation.mockReturnValueOnce(pending.promise)
    await wrapper.get(fromList ? '[aria-label="Refresh patterns"]' : '[aria-label="Refresh pattern"]').trigger('click')
    await click(fromList ? '+4' : 'All 6 tags')
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain('private-tag')
    pending.reject(new ApiError('Denied', 403, null))
    await flushPromises()
    expect(document.body.textContent).not.toMatch(/Private title|private-tag/)
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    expect(wrapper.get('[role="alert"]').text()).toContain('access')
    expect(operation).toHaveBeenCalledTimes(2)
  })

  it.each(['Delete pattern', 'Edit pattern'])('retires the record and %s dialog on a rejected write', async action => {
    const { wrapper } = await open('/patterns/1')
    await click(action)
    operation.mockRejectedValueOnce(new ApiError('Denied', 401, null))
    await click(action === 'Edit pattern' ? 'Save pattern' : action, document.querySelector('[role="dialog"]')!)
    expect(document.body.textContent).not.toContain('Guidance 1')
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    expect(wrapper.get('[role="alert"]').text()).toContain('access')
    expect(operation).toHaveBeenCalledTimes(2)
  })

  it('retires the tag picker when its row disappears, even if the same ID returns later', async () => {
    const item = entry(1, { tags: ['one', 'two', 'three'] })
    operation.mockResolvedValueOnce(page([item])).mockResolvedValueOnce(page([item]))
    const { wrapper } = await open()
    await wrapper.get('input[type="search"]').setValue('Guidance')
    await flushPromises()
    const pending = deferred<SchemaPatternPage>()
    operation.mockReturnValueOnce(pending.promise)
    await wrapper.get('[aria-label="Refresh patterns"]').trigger('click')
    await click('+1')
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain('Guidance 1')
    pending.resolve({ ...page([], null, 1), total_estimate: 0 })
    await flushPromises()
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    operation.mockResolvedValueOnce(page([{ ...item, title: 'Renamed', etag: '1:2' }]))
    await click('Clear filters')
    expect(wrapper.text()).toContain('Renamed')
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    await click('+1')
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain('Renamed')
  })

  it.each(['Delete pattern', 'Edit pattern'])('retires a deleted record on %s and never retries its stale revision', async action => {
    const editing = action === 'Edit pattern'
    operation.mockResolvedValueOnce(page([entry()]))
    const { wrapper } = await open()
    await wrapper.get('a[href="/patterns/1"]').trigger('click')
    await flushPromises()
    await click(action)
    if (editing) {
      await field('Markdown guidance', 'My unsaved edit')
      await click('Preview Markdown')
    }
    operation.mockRejectedValueOnce(new ApiError('Missing', 404, { code: -32004, detail: 'Pattern not found' }))
    await click(editing ? 'Save pattern' : action, document.querySelector('[role="dialog"]')!)
    expect(operation.mock.lastCall?.[1]).toMatchObject({ expected_etag: '1:1' })
    expect(wrapper.text()).toContain('Pattern not found')
    expect(wrapper.find('article').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Guidance 1')
    if (editing) {
      const body = document.querySelector<HTMLTextAreaElement>('#pattern-copy')!
      expect(body.value).toBe('My unsaved edit')
      expect(body.readOnly).toBe(true)
      expect(button('Save pattern').disabled).toBe(true)
      const copy = vi.fn().mockResolvedValue(undefined)
      vi.stubGlobal('navigator', { clipboard: { writeText: copy } })
      try {
        await click('Copy draft')
        expect(copy).toHaveBeenCalledWith(expect.stringContaining('My unsaved edit'))
      } finally {
        vi.unstubAllGlobals()
      }
      document.getElementById('pattern-editor')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
      await flushPromises()
      await click('Cancel')
      await click('Discard changes')
    }
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    expect(operation).toHaveBeenCalledTimes(3)
    expect(document.activeElement).toBe(button('Back to Patterns'))
    operation.mockResolvedValueOnce(page())
    await click('Back to Patterns')
    expect(operation.mock.lastCall?.[0]).toBe('pattern.list')
    expect(wrapper.text()).toContain('No patterns yet')
    expect(wrapper.text()).not.toContain('Guidance 1')
  })

  it('closes the recovered draft if the replacement read denies access', async () => {
    const { wrapper } = await open('/patterns/1')
    await click('Edit pattern')
    await field('Markdown guidance', 'Unsaved edit')
    operation.mockRejectedValueOnce(new ApiError('Changed', 412, null))
    await click('Save pattern')
    const pending = deferred<PatternDetail>()
    operation.mockReturnValueOnce(pending.promise)
    await click('Reload pattern')
    await click('View draft')
    expect(document.querySelector('[role="dialog"]')).not.toBeNull()
    pending.reject(new ApiError('Denied', 403, null))
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('access')
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    expect(wrapper.text()).not.toContain('View draft')
  })

  it('reloads a filtered page on return when the detail revision changed', async () => {
    operation.mockResolvedValueOnce(page([entry()])).mockResolvedValueOnce(page([entry()]))
    const { wrapper } = await open()
    await wrapper.get('input[type="search"]').setValue('Guidance')
    await flushPromises()
    operation.mockResolvedValueOnce(entry(1, { etag: '1:2', title: 'Revised title' }))
    await wrapper.get('a[href="/patterns/1"]').trigger('click')
    await flushPromises()
    operation.mockResolvedValueOnce(page([], null, 1))
    await click('Back to Patterns')
    expect(operation.mock.lastCall?.slice(0, 2)).toEqual(['pattern.list', expect.objectContaining({ query: 'Guidance' })])
    expect(wrapper.text()).toContain('No matching patterns')
    expect(wrapper.text()).not.toContain('Guidance 1')
    expect(document.activeElement).toBe(wrapper.get('input[type="search"]').element)
  })

  it('retains freeform commas when inserting, appending and removing adjacent tags', async () => {
    operation.mockResolvedValueOnce(entry(1, { tags: ['test, data', 'third', 'red,green'] }))
    await open('/patterns/1')
    await click('Edit pattern')
    await field('Tags', 'first, test, data, red,green, fourth')
    await click('Save pattern')
    expect(operation.mock.calls.find(row => row[0] === 'pattern.upsert')?.[1].tags)
      .toEqual(['first', 'test, data', 'red,green', 'fourth'])
  })

  it('offers a readable draft without a save path if conflict reload finds a deleted pattern', async () => {
    const { router, wrapper } = await open('/patterns/1')
    await click('Edit pattern')
    await field('Markdown guidance', 'My local edit')
    operation.mockRejectedValueOnce(new ApiError('Changed', 412, null))
    await click('Save pattern')
    operation.mockRejectedValueOnce(new ApiError('Missing', 404, null))
    await click('Reload pattern')
    expect(wrapper.text()).toContain('Pattern not found')
    await click('View draft')
    const draft = document.querySelector<HTMLTextAreaElement>('[role="dialog"] textarea')!
    expect(draft.readOnly).toBe(true)
    expect(draft.value).toContain('My local edit')
    expect(document.body.textContent).not.toContain('Save pattern')
    await click('Close')
    const leaving = router.push('/elsewhere')
    await flushPromises()
    await click('Keep editing')
    await leaving
    expect(router.currentRoute.value.path).toBe('/patterns/1')
    expect(operation.mock.calls.filter(row => row[0] === 'pattern.upsert')).toHaveLength(1)
  })

  it('retains valid detail after temporary errors, retires it on missing or denied access', async () => {
    const { wrapper } = await open('/patterns/1')
    operation.mockRejectedValueOnce(new ApiError('Offline', 503, null))
    await wrapper.get('[aria-label="Refresh pattern"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('article').text()).toContain('Vue')
    expect(wrapper.get('[role="alert"]').text()).toContain('Last checked')
    expect(button('Edit pattern').disabled).toBe(true)
    operation.mockRejectedValueOnce(new ApiError('Missing', 404, null))
    await click('Retry')
    expect(wrapper.find('article').exists()).toBe(false)
    expect(wrapper.text()).toContain('Pattern not found')
    operation.mockRejectedValueOnce(new ApiError('Denied', 403, null))
    await wrapper.get('[aria-label="Refresh pattern"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('access')
    expect(wrapper.text()).not.toContain('Guidance 1')
  })

  it('opens all tags and applies exact tags outside the first two through the bounded list call', async () => {
    const tags = ['alpha', 'beta', 'gamma']
    operation.mockResolvedValue(page([entry(1, { tags })]))
    const { wrapper } = await open()
    await click('+1')
    await click('gamma')
    await click('Apply filters')
    expect(operation.mock.lastCall?.[1]).toMatchObject({ tags: ['gamma'], limit: 25 })
    expect(wrapper.find('[aria-label="Remove tag gamma"]').exists()).toBe(true)
  })

  it('browses from a deep link without issuing an extra unfiltered request', async () => {
    const { router } = await open('/patterns/1')
    await click('arbitrary-topic')
    expect(router.currentRoute.value.path).toBe('/patterns')
    expect(operation.mock.calls.map(row => row[0])).toEqual(['pattern.get', 'pattern.list'])
    expect(operation.mock.lastCall?.[1]).toMatchObject({ tags: ['arbitrary-topic'] })
  })

  it('prevents a fresh edit or delete against a known stale revision after dismissing the conflict', async () => {
    const { wrapper } = await open('/patterns/1')
    await click('Delete pattern')
    operation.mockRejectedValueOnce(new ApiError('Changed', 412, null))
    await click('Delete pattern', document.querySelector('[role="dialog"]')!)
    await click('Cancel')
    expect(button('Edit pattern').disabled).toBe(true)
    expect(button('Delete pattern').disabled).toBe(true)
    operation.mockResolvedValueOnce(entry(1, { etag: '1:2' }))
    await wrapper.get('[aria-label="Refresh pattern"]').trigger('click')
    await flushPromises()
    expect(button('Edit pattern').disabled).toBe(false)
    expect(button('Delete pattern').disabled).toBe(false)
  })

  it('validates required fields and tag limits before saving, including from preview', async () => {
    await open()
    await click('Add pattern')
    await field('Tags', 'a'.repeat(101))
    await click('Preview Markdown')
    await click('Save pattern')
    expect(document.querySelectorAll('#pattern-editor [aria-invalid="true"]')).toHaveLength(3)
    expect(document.activeElement).toBe(document.querySelector('#pattern-editor input'))
    await field('Tags', Array.from({ length: 51 }, (_, n) => 'label-' + n).join(','))
    expect(document.body.textContent).toContain('up to 50 tags')
    expect(operation.mock.calls.map(row => row[0])).toEqual(['pattern.list'])
  })

  it('reveals a 412 from preview, preserves the draft and requires review before another write', async () => {
    const { wrapper } = await open('/patterns/1')
    await click('Edit pattern')
    await field('Markdown guidance', '## draft')
    await click('Preview Markdown')
    const body = document.querySelector<HTMLElement>('.ui-dialog__body')!
    body.scrollTop = 440
    const pending = deferred<SchemaWriteEnvelopePatternSummary>()
    operation.mockReturnValueOnce(pending.promise)
    await click('Save pattern')
    document.getElementById('pattern-editor')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(operation.mock.calls.filter(row => row[0] === 'pattern.upsert')).toHaveLength(1)
    expect(button('Save pattern').disabled).toBe(true)
    pending.reject(new ApiError('Conflict', 412, null))
    await flushPromises()
    expect(body.scrollTop).toBe(0)
    expect(document.activeElement).toBe(document.querySelector('[role="dialog"] [role="alert"]'))
    expect(button('Save pattern').disabled).toBe(true)
    operation.mockResolvedValueOnce(entry(1, { etag: '1:2', body: 'Current service copy' }))
    await click('Reload pattern')
    expect(wrapper.text()).toContain('Current service copy')
    await click('Reopen draft')
    expect(document.querySelector<HTMLTextAreaElement>('#pattern-copy')?.value).toBe('## draft')
    await click('Save pattern')
    expect(operation.mock.calls.filter(row => row[0] === 'pattern.upsert').at(-1)?.[1]).toMatchObject({
      body: '## draft', expected_etag: '1:2',
    })
  })

  it('requires a fresh review after a delete conflict and never repeats the original etag', async () => {
    const { wrapper } = await open('/patterns/1')
    await click('Delete pattern')
    operation.mockRejectedValueOnce(new ApiError('Changed', 412, null))
    await click('Delete pattern', document.querySelector('[role="dialog"]')!)
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain('changed')
    operation.mockResolvedValueOnce(entry(1, { etag: '1:2', title: 'Changed elsewhere' }))
    await click('Reload pattern')
    expect(wrapper.get('h1').text()).toBe('Changed elsewhere')
    expect(operation.mock.calls.filter(row => row[0] === 'pattern.delete')).toHaveLength(1)
  })

  it('keeps naive UTC Updated dates consistent with the tooltip and detail across a local day boundary', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-11-13T12:00:00Z'))
    const timestamp = '2026-11-13T03:14:32.014182'
    const explicitUtc = `${timestamp}Z`
    const record = entry(1, { updated_at: timestamp })
    operation.mockImplementation(async name => name === 'pattern.list' ? page([record]) : record)
    const { wrapper, router } = await open()
    const updated = wrapper.get('article time')
    expect(updated.text()).toBe(formatShortDate(explicitUtc))
    expect(updated.attributes('title')).toBe(formatAbsoluteDateTime(explicitUtc))
    await router.push('/patterns/1')
    await flushPromises()
    expect(wrapper.text()).toContain(`Updated ${formatAbsoluteDateTime(explicitUtc)}`)
  })

  it('keeps loading, empty catalog, no matches and request failure distinct with retry', async () => {
    const pending = deferred<ReturnType<typeof page>>()
    operation.mockReturnValueOnce(pending.promise)
    const { wrapper } = await open()
    expect(wrapper.text()).toContain('Loading patterns')
    pending.resolve(page())
    await flushPromises()
    expect(wrapper.text()).toContain('No patterns yet')
    operation.mockResolvedValueOnce(page([], null, 2))
    await wrapper.get('input[type="search"]').setValue('missing')
    await flushPromises()
    expect(wrapper.text()).toContain('No matching patterns')
    operation.mockRejectedValueOnce(new Error('Offline'))
    await wrapper.get('input[type="search"]').setValue('retry')
    await flushPromises()
    expect(wrapper.text()).toContain('Could not load patterns')
    expect(wrapper.text()).not.toContain('No patterns yet')
    operation.mockResolvedValueOnce(page([entry()]))
    await click('Retry')
    expect(wrapper.text()).toContain('Guidance 1')
  })

  it('combines text, any-tag and source in the shared bounded query and resets paging', async () => {
    operation.mockResolvedValue(page([entry()], 10, 40))
    const { wrapper } = await open()
    await click('Next')
    expect(operation.mock.lastCall?.[1]).toMatchObject({ cursor: 10, limit: 25 })
    await wrapper.get('input[type="search"]').setValue('article text')
    await click('arbitrary-topic')
    await wrapper.get('[aria-label="Pattern source"]').trigger('click')
    await click('StackOS')
    expect(operation.mock.lastCall?.[1]).toEqual({
      query: 'article text',
      tags: ['arbitrary-topic'],
      source: 'stackos',
      cursor: null,
      limit: 25,
    })
    expect(button('Previous').disabled).toBe(true)
    await wrapper.get('[aria-label="Remove tag arbitrary-topic"]').trigger('click')
    expect(operation.mock.lastCall?.[1].tags).toEqual([])
    await click('Clear filters')
    expect(operation.mock.lastCall?.[1]).toMatchObject({
      query: null,
      tags: [],
      source: 'all',
      cursor: null,
    })
  })

  it('renders all three server-derived source labels and selectively loads sanitized Markdown detail', async () => {
    operation.mockImplementation(async (name) =>
      name === 'pattern.list'
        ? page([
            entry(),
            entry(2, { source: PatternDetailSource.stackos, source_label: 'StackOS' }),
            entry(3, { source: PatternDetailSource.customized, source_label: 'StackOS · Customized' }),
          ])
        : entry(),
    )
    const { wrapper, router } = await open()
    expect(wrapper.text()).toContain('StackOS · Customized')
    expect(wrapper.text()).toContain('Custom')
    expect(operation.mock.calls.map((x) => x[0])).toEqual(['pattern.list'])
    await router.push('/patterns/1')
    await flushPromises()
    expect(operation.mock.lastCall?.slice(0, 2)).toEqual(['pattern.get', { pattern_id: 1 }])
    expect(wrapper.get('article a').attributes('href')).toBe('https://vuejs.org/guide/')
    expect(wrapper.get('article pre code').text()).toContain('const count = ref(0)')
    expect(wrapper.find('article script').exists()).toBe(false)
    await click('Back to Patterns')
    expect(router.currentRoute.value.path).toBe('/patterns')
  })

  it('distinguishes missing detail from failed detail and ignores late list/detail responses', async () => {
    const oldList = deferred<ReturnType<typeof page>>()
    const oldDetail = deferred<PatternDetail>()
    operation.mockImplementation((name, args) => {
      if (name === 'pattern.list')
        return args.query ? Promise.resolve(page([entry(2)])) : oldList.promise
      return args.pattern_id === 1 ? oldDetail.promise : Promise.resolve(entry(2))
    })
    const { wrapper, router } = await open()
    await wrapper.get('input[type="search"]').setValue('new')
    oldList.resolve(page([entry(1)]))
    await flushPromises()
    expect(wrapper.text()).toContain('Guidance 2')
    expect(wrapper.text()).not.toContain('Guidance 1')
    await router.push('/patterns/1')
    await router.push('/patterns/2')
    oldDetail.resolve(entry(1))
    await flushPromises()
    expect(wrapper.get('h1').text()).toBe('Guidance 2')
    operation.mockRejectedValueOnce(new ApiError('Missing', 404, { detail: 'Missing' }))
    await router.push('/patterns/3')
    await flushPromises()
    expect(wrapper.text()).toContain('Pattern not found')
    operation.mockRejectedValueOnce(new Error('Unavailable'))
    await router.push('/patterns/4')
    await flushPromises()
    expect(wrapper.text()).toContain('Could not load pattern')
    expect(wrapper.text()).not.toContain('Pattern not found')
  })

  it('retains a failed save draft, previews Markdown and creates through the shared envelope', async () => {
    const { wrapper, router } = await open()
    await click('Add pattern')
    await field('Title', 'Synthetic example')
    await field('Summary', 'Useful for a specific task')
    await field('Tags', 'flexible, Vue')
    await field('Markdown guidance', entry().body)
    await click('Preview Markdown')
    expect(document.querySelector('[aria-label="Markdown preview"] a')?.getAttribute('href')).toBe(
      'https://vuejs.org/guide/',
    )
    operation.mockImplementation(async (name) => {
      if (name === 'pattern.upsert') throw new Error('Save unavailable')
      return page()
    })
    document
      .getElementById('pattern-editor')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await flushPromises()
    expect(document.body.textContent).toContain('Save unavailable')
    expect((document.querySelector('#pattern-editor input') as HTMLInputElement).value).toBe(
      'Synthetic example',
    )
    operation.mockImplementation(async (name) =>
      name === 'pattern.upsert'
        ? receipt()
        : name === 'pattern.get'
          ? entry()
          : page([entry()]),
    )
    document
      .getElementById('pattern-editor')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/patterns/1')
    const saves = operation.mock.calls.filter((x) => x[0] === 'pattern.upsert')
    expect(saves[1][1]).toMatchObject({ title: 'Synthetic example', tags: ['flexible', 'Vue'] })
    expect(saves[1][1]).not.toHaveProperty('expected_etag')
    expect(wrapper.get('h1').text()).toBe('Guidance 1')
  })

  it('requires discard confirmation for close and navigation, and copies the etag on edits', async () => {
    const { router } = await open('/patterns/1')
    await click('Edit pattern')
    await field('Title', 'Changed')
    await click('Cancel', document.getElementById('pattern-editor')!.closest('[role="dialog"]')!)
    expect(document.body.textContent).toContain('Discard changes?')
    await click('Keep editing')
    expect(document.querySelectorAll('[role="dialog"]')).toHaveLength(1)
    expect(document.getElementById('pattern-editor')).not.toBeNull()
    const navigation = router.push('/elsewhere')
    await flushPromises()
    await click('Keep editing')
    expect(document.querySelectorAll('[role="dialog"]')).toHaveLength(1)
    await navigation
    expect(router.currentRoute.value.path).toBe('/patterns/1')
    operation.mockImplementation(async (name) =>
      name === 'pattern.upsert'
        ? receipt()
        : name === 'pattern.get'
          ? entry()
          : page([entry()]),
    )
    document
      .getElementById('pattern-editor')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await flushPromises()
    expect(operation.mock.calls.find((x) => x[0] === 'pattern.upsert')?.[1]).toMatchObject({
      key: 'fixture-1',
      title: 'Changed',
      expected_etag: '1:1',
    })
    await click('Edit pattern')
    await field('Title', 'Discard me')
    const leaving = router.push('/elsewhere')
    await flushPromises()
    await click('Discard changes')
    const result = await leaving
    expect(result).toBeUndefined()
    expect(router.currentRoute.value.path).toBe('/elsewhere')
  })

  it('names the app-wide bundled deletion in the real dialog body; cancel is inert and failure retries', async () => {
    operation.mockImplementation(async (name) =>
      name === 'pattern.list'
        ? page([entry()])
        : entry(1, { source: PatternDetailSource.stackos, source_label: 'StackOS' }),
    )
    const { router } = await open('/patterns/1')
    await click('Delete pattern')
    const dialog = document.querySelector('[role="dialog"]')!
    expect(dialog.textContent).toContain('Guidance 1')
    expect(dialog.textContent).toContain('every project in this installation')
    expect(dialog.textContent).toContain('persists across software updates')
    expect(dialog.querySelector('.ui-dialog__body')?.textContent ?? dialog.textContent).toContain(
      'Guidance 1',
    )
    await click('Cancel', dialog)
    expect(operation.mock.calls.some((x) => x[0] === 'pattern.delete')).toBe(false)
    await click('Delete pattern')
    operation.mockRejectedValueOnce(new Error('Delete unavailable'))
    await click('Delete pattern', document.querySelector('[role="dialog"]')!)
    expect(document.body.textContent).toContain('Delete unavailable')
    operation.mockImplementation(async (name) =>
      name === 'pattern.delete' ? receipt() : page(),
    )
    await click('Delete pattern', document.querySelector('[role="dialog"]')!)
    expect(router.currentRoute.value.path).toBe('/patterns')
    expect(operation.mock.calls.filter((x) => x[0] === 'pattern.delete').at(-1)?.[1]).toEqual({
      pattern_id: 1,
      expected_etag: '1:1',
    })
    expect(document.body.textContent).toContain('No patterns yet')
  })

  it('explains revision conflicts in operator language while retaining the complete draft', async () => {
    await open('/patterns/1')
    await click('Edit pattern')
    await field('Title', 'Kept local draft')
    operation.mockRejectedValueOnce(new ApiError('Call pattern.get', 409, { detail: 'Call pattern.get' }))
    document.getElementById('pattern-editor')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await flushPromises()
    expect(document.body.textContent).toContain('This pattern changed elsewhere. Your edits are kept.')
    expect(document.body.textContent).not.toContain('Call pattern.get')
    expect((document.querySelector('#pattern-editor input') as HTMLInputElement).value).toBe('Kept local draft')
  })

  it('does not navigate or reload after a save settles beyond the owning component lifetime', async () => {
    const pending = deferred<SchemaWriteEnvelopePatternSummary>()
    const { wrapper, router } = await open()
    await click('Add pattern')
    await field('Title', 'Pending example')
    await field('Markdown guidance', 'Example usage')
    operation.mockReturnValueOnce(pending.promise)
    document
      .getElementById('pattern-editor')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await flushPromises()
    wrapper.unmount()
    const retainedPath = router.currentRoute.value.path
    const count = operation.mock.calls.length
    pending.resolve(receipt())
    await flushPromises()
    expect(operation.mock.calls).toHaveLength(count)
    expect(router.currentRoute.value.path).toBe(retainedPath)
  })
})
