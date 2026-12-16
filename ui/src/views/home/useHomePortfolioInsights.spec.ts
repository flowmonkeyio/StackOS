// @vitest-environment node

import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { callOperation } from '@/lib/operations'
import { useHomePortfolioInsights } from './useHomePortfolioInsights'
import { useProjectsStore } from '@/stores/projects'
import { portfolioFixture } from './overviewFixtures'

vi.mock('@/lib/operations', () => ({ callOperation: vi.fn() }))
const project = {
  id: 7,
  name: 'Portal',
  latest_task: { key: 'release', title: 'Release', status: 'complete' },
  ticket_count: 2,
}

describe('useHomePortfolioInsights', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.mocked(callOperation).mockReset()
  })

  it('reads the canonical paginated portfolio including completed work', async () => {
    vi.mocked(callOperation).mockResolvedValue({
      items: [project],
      next_cursor: 7,
      total_estimate: 2,
    })
    const portfolio = useHomePortfolioInsights()
    await portfolio.load()
    expect(callOperation).toHaveBeenCalledWith(
      'project.portfolio',
      expect.objectContaining({ is_active: true, sort: 'recent', limit: 50 }),
    )
    expect(portfolio.items.value[0]?.latest_task?.status).toBe('complete')
    expect(portfolio.nextCursor.value).toBe(7)
    vi.mocked(callOperation).mockResolvedValue({
      items: [{ ...project, id: 8 }],
      next_cursor: null,
      total_estimate: 2,
    })
    await portfolio.loadMore()
    expect(callOperation).toHaveBeenLastCalledWith(
      'project.portfolio',
      expect.objectContaining({ after_id: 7 }),
    )
    expect(portfolio.items.value.map((item) => item.id)).toEqual([7, 8])
  })

  it('publishes the entire active and archived directory together and rejects a drifting page', async () => {
    const portfolio = useHomePortfolioInsights(true)
    const archived = portfolioFixture({ id: 4, is_active: false })
    const first = { items: [project], next_cursor: 7, total_estimate: 2 }
    vi.mocked(callOperation).mockResolvedValueOnce(first)
      .mockResolvedValueOnce({ items: [archived], next_cursor: null, total_estimate: 2 })
    await portfolio.load()
    expect(callOperation).toHaveBeenLastCalledWith('project.portfolio',
      expect.objectContaining({ after_id: 7, is_active: null, limit: 50 }))
    expect(portfolio.items.value.map(row => row.id)).toEqual([7, 4])
    vi.mocked(callOperation).mockResolvedValueOnce(first).mockResolvedValueOnce(first)
    await portfolio.load()
    expect(portfolio.error.value).toContain('project list changed')
    expect(portfolio.items.value.map(row => row.id)).toEqual([7, 4])
    expect(callOperation).toHaveBeenCalledTimes(4)
  })

  it('ignores an older request after the filter changes', async () => {
    const projects = useProjectsStore()
    const cached = { ...portfolioFixture({ id: 7, name: 'Current cached name' }), order_index: 7, locale: 'en-US', niche: null, schedule_json: null }
    projects.items = [cached]
    let oldReply!: (value: unknown) => void
    vi.mocked(callOperation).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          oldReply = resolve
        }),
    )
    const portfolio = useHomePortfolioInsights()
    const old = portfolio.load()
    vi.mocked(callOperation).mockResolvedValue({
      items: [{ ...project, id: 9 }],
      next_cursor: null,
    })
    await portfolio.setFilters({
      query: 'new',
      is_active: null,
      sort: 'name',
      ticket_status: 'complete',
    })
    oldReply({ items: [{ ...cached, name: 'Obsolete filtered result', updated_at: '2026-09-08T00:00:00Z' }], next_cursor: 7 })
    await old
    expect(portfolio.items.value.map((item) => item.id)).toEqual([9])
    expect(projects.getById(7)?.name).toBe('Current cached name')
  })

  it('keeps last-good data and an explicit error when background refresh fails', async () => {
    vi.mocked(callOperation).mockResolvedValue({ items: [project], next_cursor: null })
    const portfolio = useHomePortfolioInsights()
    await portfolio.load()
    vi.mocked(callOperation).mockRejectedValue(new Error('offline'))
    await portfolio.load()
    expect(portfolio.items.value).toHaveLength(1)
    expect(portfolio.error.value).toBeTruthy()
  })

  it('removes a confirmed deleted project immediately and fences late portfolio responses without hiding a same-name neighbor', async () => {
    const projects = useProjectsStore()
    const target = { ...portfolioFixture({ id: 7 }), order_index: 7, locale: 'en-US', niche: null, schedule_json: null }
    projects.items = [target]
    const page = { items: [target, { ...target, id: 8 }], total_estimate: 2, next_cursor: null }
    vi.mocked(callOperation).mockResolvedValueOnce(page)
    const portfolio = useHomePortfolioInsights()
    await portfolio.load()
    let finish!: (value: typeof page) => void
    vi.mocked(callOperation).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve }))
    const late = portfolio.load()
    vi.mocked(callOperation).mockResolvedValueOnce({ data: { project_id: 7, status: 'deleted' } })
    await projects.deleteProject(target)
    expect(portfolio.items.value.map((p) => p.id)).toEqual([8])
    expect(portfolio.total.value).toBe(1)
    finish(page)
    await late
    expect(portfolio.items.value.map((p) => p.id)).toEqual([8])
    expect(projects.items).toEqual([])
  })
})
