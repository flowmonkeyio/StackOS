// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { toLibrarySource } from '@/lib/librarySources'
import { filterSources, libraryLocation, parseLibraryQuery, formatSize, sourceType } from './viewModel'

const source = (kind: 'decision' | 'resource_record' | 'artifact', row: object) => toLibrarySource(kind, { id: 1, project_id: 1, title: 'Same', ...row } as never)

describe('Library view model', () => {
  it('keeps duplicate titles and mixed IDs, and filters by explicit ownership only', () => {
    const rows = [source('decision', { decision: 'Core' }), source('resource_record', { plugin_slug: 'engineering', resource_key: 'engineering-evidence' }), source('resource_record', { id: 2, plugin_slug: 'engineering', resource_key: 'engineering-decision' })]
    expect(filterSources(rows, { search: 'same', plugin: '', type: '' })).toHaveLength(3)
    expect(filterSources(rows, { search: '', plugin: 'engineering', type: '' }).map(x => x.identity)).toEqual(['resource_record:1', 'resource_record:2'])
    expect(filterSources(rows, { search: '', plugin: '', type: 'decision' }).map(x => x.identity)).toEqual(['decision:1'])
    expect(sourceType(rows[1]!)).toBe('engineering-evidence')
  })

  it('exports the final destination and accepts only typed source selection', () => {
    expect(libraryLocation(7, { tab: 'files', plugin: 'old plugin', type: 'image', item: 'artifact:52' })).toEqual({ path: '/projects/7/library', query: { tab: 'files', plugin: 'old plugin', type: 'image', item: 'artifact:52' } })
    expect(parseLibraryQuery({ tab: 'bad', item: 'context_snapshot:1', plugin: ['engineering'] })).toEqual({ tab: 'saved', item: '', plugin: 'engineering', type: '' })
  })

  it('keeps unknown file sizes distinct from a genuine zero and matches exact typed IDs', () => {
    expect(formatSize(null)).toBe('—')
    expect(formatSize(0)).toBe('0 B')
    expect(formatSize(12300)).toBe('12.3 KB')
    const rows = [source('decision', {}), source('resource_record', {})]
    expect(filterSources(rows, { search: 'decision:1', type: '', plugin: '' })).toEqual([rows[0]])
  })
})
