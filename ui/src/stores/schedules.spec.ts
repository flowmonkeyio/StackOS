// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { useSchedulesStore } from './schedules'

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
  beforeEach(() => {
    setActivePinia(createPinia())
  })
  afterEach(() => {
    globalThis.fetch = ORIG_FETCH
    vi.restoreAllMocks()
  })

  it('refresh() loads the list', async () => {
    globalThis.fetch = vi.fn(async () => {
      return new Response(JSON.stringify([JOB]), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      })
    }) as typeof fetch
    const store = useSchedulesStore()
    await store.refresh(1)
    expect(store.items.length).toBe(1)
  })

  it('uses only registered project-scoped schedule setup operations', async () => {
    const store = useSchedulesStore()
    const calls: Array<{ url: string; args: unknown }> = []
    globalThis.fetch = vi.fn(async (input, init) => {
      calls.push({ url: String(input), args: init?.body ? JSON.parse(String(init.body)).arguments : null })
      return json({ data: JOB })
    }) as typeof fetch
    await store.toggle(7, 4, true)
    await store.remove(7, 4)
    expect(calls).toEqual([
      { url: '/api/v1/operations/schedule.toggle/call', args: { response_mode: 'raw', project_id: 7, job_id: 4, enabled: true } },
      { url: '/api/v1/operations/schedule.remove/call', args: { response_mode: 'raw', project_id: 7, job_id: 4 } },
    ])
  })

  it('pages actual executions and patches only the linked task usage', async () => {
    const requests: Record<string, unknown>[] = []
    globalThis.fetch = vi.fn(async (_input, init) => {
      const args = JSON.parse(String(init?.body)).arguments
      requests.push(args)
      return json({ items: [{ project_id: 1, request_id: requests.length, task_key: `workflow-${requests.length}`, agent_stats: null, active_execution: null }], next_cursor: requests.length === 1 ? 1 : null })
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

  it.each([401, 403, 404])('retires denied rows, actions and pagination on %i even when a previous refresh completes late', async status => {
    const store = useSchedulesStore()
    const old = deferred<Response>()
    const page = () => json({ items: [{ project_id: 1, request_id: 24, run_plan_id: 42 }], next_cursor: 24 })
    globalThis.fetch = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(page())
      .mockImplementationOnce(() => old.promise)
      .mockResolvedValueOnce(Response.json({ detail: 'Access revoked' }, { status }))
      .mockResolvedValueOnce(page())
    expect(await store.refreshRuns(1)).toBe(true)
    const pending = store.refreshRuns(1)
    expect(store.runs).toHaveLength(1)
    expect(await store.refreshRuns(1)).toBe(false)
    expect(store.runs).toEqual([])
    expect(store.nextCursor).toBeNull()
    expect(store.runsError).toContain('Access revoked')
    expect(store.runsLoading).toBe(false)
    old.resolve(page())
    expect(await pending).toBe(false)
    expect(store.runs).toEqual([])
    expect(await store.refreshRuns(1)).toBe(true)
    expect(store.runsError).toBeNull()
    expect(store.runs[0].run_plan_id).toBe(42)
  })

  it('ignores a superseded history even when list reads switch away and back to the same project', async () => {
    const store = useSchedulesStore()
    const old = deferred<Response>()
    globalThis.fetch = vi.fn<typeof fetch>().mockImplementationOnce(() => old.promise)
      .mockImplementation(async () => json([]))
    const pending = store.refreshRuns(1)
    await store.refresh(2)
    await store.refresh(1)
    old.resolve(json({ items: [{ project_id: 1, request_id: 4 }], next_cursor: 4 }))
    await pending
    expect(store.runs).toEqual([])
    expect(store.nextCursor).toBeNull()
  })

  it('retains the authorized page and cursor after transient failure, refuses foreign rows, and clears denied schedules', async () => {
    const store = useSchedulesStore()
    globalThis.fetch = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(json([JOB]))
      .mockResolvedValueOnce(json({ items: [{ project_id: 1, request_id: 4 }], next_cursor: 4 }))
      .mockResolvedValueOnce(Response.json({ detail: 'Network failed' }, { status: 503 }))
      .mockResolvedValueOnce(json({ items: [{ project_id: 2, request_id: 99 }], next_cursor: 99 }))
      .mockResolvedValueOnce(Response.json({ detail: 'Denied' }, { status: 403 }))
    await store.refresh(1)
    await store.refreshRuns(1)
    await store.refreshRuns(1, true)
    expect(store.runsError).toContain('Network failed')
    expect(store.nextCursor).toBe(4)
    expect(store.runs[0].request_id).toBe(4)
    await store.refreshRuns(1)
    expect(store.runsError).toBeTruthy()
    expect(store.runs).toEqual([])
    expect(store.nextCursor).toBeNull()
    await store.refresh(1)
    expect(store.items).toEqual([])
  })

  it.each(['scope', 'denied'] as const)('retires all pages after %s interrupts revalidation of the old tail', async outcome => {
    const store = useSchedulesStore()
    const row = (request_id: number) => ({ project_id: 1, request_id })
    const last = deferred<Response>()
    globalThis.fetch = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(json({ items: [row(30), row(25)], next_cursor: null }))
      .mockResolvedValueOnce(json({ items: [row(34), row(30)], next_cursor: 30 }))
      .mockImplementationOnce(() => last.promise)
      .mockResolvedValueOnce(json({ items: [{ project_id: 2, request_id: 10 }], next_cursor: null }))
    await store.refreshRuns(1)
    const pending = store.refreshRuns(1)
    await vi.waitFor(() => expect(globalThis.fetch).toHaveBeenCalledTimes(3))
    if (outcome === 'scope') {
      await store.refreshRuns(2)
      last.resolve(json({ items: [row(25)] }))
    } else last.resolve(Response.json({ detail: 'Revoked' }, { status: 403 }))
    expect(await pending).toBe(false)
    expect(store.runs.map(row => row.request_id)).toEqual(outcome === 'scope' ? [10] : [])
    expect(store.nextCursor).toBeNull()
    expect(store.runsLoading).toBe(false)
  })

  it.each([30, 35, 0, -1, 28.5])('rejects a non-descending or invalid continuation %d without losing accepted runs', async cursor => {
    const store = useSchedulesStore()
    const row = (request_id: number) => ({ project_id: 1, request_id })
    globalThis.fetch = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(json({ items: [row(25)], next_cursor: null }))
      .mockResolvedValueOnce(json({ items: [row(30)], next_cursor: 30 }))
      .mockResolvedValueOnce(json({ items: [row(cursor)], next_cursor: cursor }))
    await store.refreshRuns(1)
    expect(await store.refreshRuns(1)).toBe(false)
    expect(globalThis.fetch).toHaveBeenCalledTimes(3)
    expect(store.runs.map(run => run.request_id)).toEqual([25])
    expect(store.runsError).toBeTruthy()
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
    globalThis.fetch = vi.fn(async (input) => {
      const projectId = String(input).includes('/projects/1/') ? 1 : 2
      if (projectId === 1) await projectOne.promise
      return new Response(JSON.stringify([{ ...JOB, id: projectId, project_id: projectId }]), {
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
