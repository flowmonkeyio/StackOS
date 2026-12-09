import { describe, expect, it } from 'vitest'
import { parseCatalogueWorkQuery } from './catalogueQuery'

describe('parseCatalogueWorkQuery', () => {
  it('admits only {}, {detail}, and {detail, ticket} with non-empty single strings and no hash', () => {
    expect(parseCatalogueWorkQuery({}, '')).toEqual({ detail: '', ticket: '' })
    expect(parseCatalogueWorkQuery({ detail: 'task-1' }, '')).toEqual({ detail: 'task-1', ticket: '' })
    expect(parseCatalogueWorkQuery({ detail: 'task-1', ticket: 'ticket-1' }, '')).toEqual({
      detail: 'task-1',
      ticket: 'ticket-1',
    })
  })

  it.each([
    ['ticket without detail', { ticket: 'ticket-1' }, ''],
    ['empty detail', { detail: '' }, ''],
    ['whitespace detail', { detail: '   ' }, ''],
    ['empty ticket', { detail: 'task-1', ticket: '' }, ''],
    ['whitespace ticket', { detail: 'task-1', ticket: '  ' }, ''],
    ['null detail', { detail: null }, ''],
    ['null ticket', { detail: 'task-1', ticket: null }, ''],
    ['array detail', { detail: ['a', 'b'] }, ''],
    ['array ticket', { detail: 'a', ticket: ['t1', 't2'] }, ''],
    ['extra key on board', { view: 'graph' }, ''],
    ['extra key with detail', { detail: 'task-1', task: 'task-1' }, ''],
    ['extra key with ticket', { detail: 'task-1', ticket: 't-1', extra: '1' }, ''],
    ['hash on board', {}, '#top'],
    ['hash on detail', { detail: 'task-1' }, '#section'],
    ['hash on ticket', { detail: 'task-1', ticket: 't-1' }, '#'],
  ])('rejects %s', (_label, query, hash) => {
    expect(parseCatalogueWorkQuery(query, hash)).toBeNull()
  })
})
