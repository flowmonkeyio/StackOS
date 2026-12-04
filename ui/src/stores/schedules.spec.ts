// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { useSchedulesStore } from './schedules'
import { useAuthStore } from './auth'

const ORIG_FETCH = globalThis.fetch

const JOB = {
  id: 1,
  project_id: 1,
  kind: 'weekly-review',
  cron_expr: '0 2 * * *',
  next_run_at: '2026-05-06T02:00:00Z',
  last_run_at: '2026-05-05T02:00:00Z',
  last_run_status: 'success',
  enabled: true,
}

describe('schedules store', () => {
  it('requires explicit authoritative reconciliation after a lost write response', async () => {
    let writes = 0
    let persisted = { ...JOB }
    globalThis.fetch = vi.fn(async (input) => {
      if (String(input).includes('schedule.list')) return json({ items: [persisted] })
      if (!String(input).includes('schedule.toggle')) return json([])
      writes++
      persisted = { ...persisted, enabled: false }
      throw new Error('response lost after application')
    }) as typeof fetch
    const store = useSchedulesStore()
    await store.refresh(1)
    await expect(store.toggle(1, 1, false)).rejects.toThrow()
    await expect(store.toggle(1, 1, false)).rejects.toThrow()
    expect(writes).toBe(1)
    await store.refresh(1)
    expect(store.items[0].enabled).toBe(false)
    expect(store.reconciliation).toContain('matches')
    await expect(store.toggle(1, 1, false)).rejects.toThrow()
    expect(writes).toBe(2)
  })
  beforeEach(() => {
    setActivePinia(createPinia())
  })
  afterEach(() => {
    globalThis.fetch = ORIG_FETCH
    vi.restoreAllMocks()
  })

  it('refresh() loads the list', async () => {
    globalThis.fetch = vi.fn(async () => {
      return new Response(JSON.stringify({ items: [JOB] }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      })
    }) as typeof fetch
    const store = useSchedulesStore()
    await store.refresh(1)
    expect(store.items.length).toBe(1)
  })

  it.each(['success', 'failure'])('fences old mutation %s and finally across identity replacement', async (outcome) => {
    const old = deferred<void>()
    const replacement = deferred<void>()
    let writes = 0
    globalThis.fetch = vi.fn(async (input) => {
      if (String(input).includes('schedule.list')) return json({ items: [JOB] })
      writes++
      if (writes === 1) { await old.promise; if (outcome === 'failure') throw new Error('old private failure') }
      else await replacement.promise
      return json({ project_id: 1, data: JOB })
    }) as typeof fetch
    const store = useSchedulesStore()
    await store.refresh(1)
    const first = store.toggle(1, 1, true).catch(() => {})
    useAuthStore().userId = 'replacement'
    await store.refresh(1)
    const second = store.toggle(1, 1, true)
    old.resolve(); await first
    expect(store.saving).toBe(true)
    expect(store.uncertain).toBe(false)
    replacement.resolve(); await second
    expect(store.saving).toBe(false)
  })

  it('keeps uncertainty after failed refresh and reports differing authoritative state', async () => {
    let listFails = false
    globalThis.fetch = vi.fn(async (input) => {
      if (String(input).includes('schedule.list')) {
        if (listFails) throw new Error('offline')
        return json({ items: [JOB] })
      }
      throw new Error('lost response')
    }) as typeof fetch
    const store = useSchedulesStore()
    await store.refresh(1)
    await expect(store.toggle(1, 1, false)).rejects.toThrow()
    listFails = true; await store.refresh(1)
    expect(store.uncertain).toBe(true); expect(store.stale).toBe(true)
    listFails = false; await store.refresh(1)
    expect(store.uncertain).toBe(false)
    expect(store.reconciliation).toContain('differs')
  })

  it('uses only registered project-scoped schedule setup operations', async () => {
    const store = useSchedulesStore()
    const calls: Array<{ url: string; args: unknown }> = []
    globalThis.fetch = vi.fn(async (input, init) => {
      calls.push({ url: String(input), args: init?.body ? JSON.parse(String(init.body)).arguments : null })
      if (String(input).includes('schedule.list')) return json({ items: calls.some(call => call.url.includes('schedule.remove')) ? [] : [{ ...JOB, project_id: 7, id: 4 }] })
      return json({ project_id: 7, data: String(input).includes('schedule.remove') ? { project_id: 7, job_id: 4, removed: true } : { ...JOB, project_id: 7, id: 4 } })
    }) as typeof fetch
    await store.toggle(7, 4, true)
    await store.remove(7, 4)
    expect(calls).toEqual([
      { url: '/api/v1/operations/schedule.toggle/call', args: { response_mode: 'raw', project_id: 7, job_id: 4, enabled: true } },
      { url: '/api/v1/operations/schedule.list/call', args: { response_mode: 'raw', project_id: 7 } },
      { url: '/api/v1/operations/schedule.remove/call', args: { response_mode: 'raw', project_id: 7, job_id: 4 } },
      { url: '/api/v1/operations/schedule.list/call', args: { response_mode: 'raw', project_id: 7 } },
    ])
  })

  it('pages actual executions and patches only the linked task usage', async () => {
    const requests: Record<string, unknown>[] = []
    globalThis.fetch = vi.fn(async (_input, init) => {
      const args = JSON.parse(String(init?.body)).arguments
      requests.push(args)
      return json({ items: [{ request_id: requests.length, task_key: `workflow-${requests.length}`, agent_stats: null, active_execution: null }], next_cursor: requests.length === 1 ? 1 : null })
    }) as typeof fetch
    const store = useSchedulesStore()
    await store.refreshRuns(1)
    await store.refreshRuns(1, true)
    expect(requests[1]).toMatchObject({ project_id: 1, after_id: 1 })
    expect(store.runs).toHaveLength(2)
    const stats = { reported_usage: { input: 123 } } as never
    store.applyUsage({ tasks: [{ key: 'workflow-1', agent_stats: stats }], tickets: [{ key: 'workflow-2', agent_stats: stats }] })
    expect(store.runs[0].agent_stats).toEqual(stats)
    expect(store.runs[1].agent_stats).toBeNull()
    store.reset()
    expect(store.runs).toEqual([])
  })

  it('ignores run results and failures after changing project', async () => {
    const old = deferred<void>()
    globalThis.fetch = vi.fn(async (_input, init) => {
      const args = JSON.parse(String(init?.body)).arguments
      if (args.project_id === 1) { await old.promise; throw new Error('old project failure') }
      return json({ items: [{ request_id: 2, project_id: 2 }], next_cursor: null })
    }) as typeof fetch
    const store = useSchedulesStore()
    const pending = store.refreshRuns(1)
    await store.refreshRuns(2)
    old.resolve()
    await pending
    expect(store.runs.map(row => row.project_id)).toEqual([2])
    expect(store.runsError).toBeNull()
    expect(store.runsLoading).toBe(false)
  })

  it('keeps schedules scoped to the newest project request', async () => {
    const projectOne = deferred<void>()
    globalThis.fetch = vi.fn(async (_input, init) => {
      const projectId = JSON.parse(String(init?.body)).arguments.project_id
      if (projectId === 1) await projectOne.promise
      return new Response(JSON.stringify({ items: [{ ...JOB, id: projectId, project_id: projectId }] }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      })
    }) as typeof fetch
    const store = useSchedulesStore()

    const older = store.refresh(1)
    await store.refresh(2)
    projectOne.resolve()
    await older

    expect(store.currentProjectId).toBe(2)
    expect(store.items.map((job) => job.project_id)).toEqual([2])
  })
})

function json(body: unknown) { return new Response(JSON.stringify(body), { headers: { 'content-type': 'application/json' } }) }

function deferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void
  const promise = new Promise<T>((next) => {
    resolve = next
  })
  return { promise, resolve }
}
