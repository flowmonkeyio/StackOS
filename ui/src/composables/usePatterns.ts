import { onBeforeUnmount, ref } from 'vue'

import { PatternListInputSource } from '@/api'
import type {
  SchemaPatternDeleteInput,
  SchemaPatternDetail,
  SchemaPatternGetInput,
  SchemaPatternListInput,
  SchemaPatternPage,
  SchemaPatternSummary,
  SchemaPatternUpsertInput,
  SchemaWriteEnvelopePatternSummary,
} from '@/api'
import { ApiError, formatApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import { formatAbsoluteDateTime } from '@/lib/stackos/time'

export const patternPageSize = 25

function denied(err: unknown) {
  return err instanceof ApiError && [401, 403].includes(err.status)
}

export interface PatternDraft {
  key: string
  title: string
  summary: string
  tags: string[]
  body: string
}

export function usePatterns(onAccessLost: () => void) {
  const page = ref<SchemaPatternPage | null>(null)
  const loading = ref(false)
  const error = ref('')
  const pageChecked = ref('')
  const query = ref('')
  const source = ref(PatternListInputSource.all)
  const tags = ref<string[]>([])
  const cursor = ref<number | null>(null)
  const previous = ref<(number | null)[]>([])
  const detail = ref<SchemaPatternDetail | null>(null)
  const detailLoading = ref(false)
  const detailError = ref('')
  const detailChecked = ref('')
  const missing = ref(false)
  let listRequest = 0
  let detailRequest = 0
  let listAbort: AbortController | null = null
  let detailAbort: AbortController | null = null
  let disposed = false

  // A different query, cursor or completed write invalidates the previous
  // result. A refresh of the same page can safely keep it in place.
  function invalidatePage() {
    ++listRequest
    listAbort?.abort()
    page.value = null
    pageChecked.value = ''
    loading.value = false
    error.value = ''
  }

  // Reads and conditional writes can both report that a pattern was
  // removed. Retire its list entry and reader together, including late reads.
  function retireRecord(reason: 'missing' | 'denied') {
    if (disposed) return
    invalidatePage()
    ++detailRequest
    detailAbort?.abort()
    detail.value = null
    detailChecked.value = ''
    detailLoading.value = false
    detailError.value = ''
    missing.value = reason === 'missing'
  }

  function loseAccess(scope: 'detail' | 'list') {
    if (disposed) return
    retireRecord('denied')
    tags.value = []
    query.value = ''
    source.value = PatternListInputSource.all
    cursor.value = null
    previous.value = []
    if (scope === 'detail') detailError.value = 'You no longer have access to this pattern.'
    else error.value = 'You no longer have access to Patterns.'
    onAccessLost()
  }

  async function load() {
    const request = ++listRequest
    listAbort?.abort()
    listAbort = new AbortController()
    loading.value = true
    error.value = ''
    try {
      const args: Pick<SchemaPatternListInput, 'query' | 'source' | 'tags' | 'limit' | 'cursor'> = {
        query: query.value || null,
        source: source.value,
        tags: [...tags.value],
        limit: patternPageSize,
        cursor: cursor.value,
      }
      const result = await callOperation<SchemaPatternPage>(
        'pattern.list',
        args,
        { signal: listAbort.signal },
      )
      if (!disposed && request === listRequest) {
        page.value = result
        pageChecked.value = formatAbsoluteDateTime(new Date().toISOString())
      }
    } catch (err) {
      if (!disposed && request === listRequest) {
        if (denied(err)) loseAccess('list')
        else error.value = formatApiError(err)
      }
    } finally {
      if (!disposed && request === listRequest) loading.value = false
    }
  }

  function filter(values: { query?: string; source?: SchemaPatternListInput['source']; tags?: string[] }) {
    invalidatePage()
    if (values.query !== undefined) query.value = values.query
    if (values.source !== undefined) source.value = values.source
    if (values.tags !== undefined) tags.value = values.tags
    cursor.value = null
    previous.value = []
    return load()
  }

  function next() {
    if (!page.value?.next_cursor || loading.value || error.value) return
    previous.value.push(cursor.value)
    cursor.value = page.value.next_cursor
    invalidatePage()
    return load()
  }

  function back() {
    if (!previous.value.length || loading.value) return
    cursor.value = previous.value.pop() ?? null
    invalidatePage()
    return load()
  }

  async function select(id: number | null) {
    const request = ++detailRequest
    detailAbort?.abort()
    if (detail.value?.id !== id) {
      detail.value = null
      detailChecked.value = ''
    }
    detailError.value = ''
    missing.value = false
    detailLoading.value = id !== null
    if (id === null) return
    if (!Number.isSafeInteger(id) || id <= 0) {
      missing.value = true
      detailLoading.value = false
      return
    }
    detailAbort = new AbortController()
    try {
      const args: Pick<SchemaPatternGetInput, 'pattern_id'> = { pattern_id: id }
      const result = await callOperation<SchemaPatternDetail>(
        'pattern.get',
        args,
        { signal: detailAbort.signal },
      )
      if (!disposed && request === detailRequest) {
        if (result.id !== id) throw new Error('The service returned a different pattern. Try again.')
        // A changed row may no longer match the originating query. Re-read
        // that same filtered page on return instead of patching a single row.
        const summary = page.value?.items.find(item => item.id === id)
        if (summary && summary.etag !== result.etag) invalidatePage()
        detail.value = result
        detailChecked.value = formatAbsoluteDateTime(new Date().toISOString())
      }
    } catch (err) {
      if (!disposed && request === detailRequest) {
        if (denied(err)) loseAccess('detail')
        else if (err instanceof ApiError && err.status === 404) retireRecord('missing')
        else detailError.value = formatApiError(err)
      }
    } finally {
      if (!disposed && request === detailRequest) detailLoading.value = false
    }
  }

  async function save(draft: PatternDraft, etag?: string) {
    const args: Pick<SchemaPatternUpsertInput, 'key' | 'title' | 'summary' | 'body' | 'tags'>
      & Partial<Pick<SchemaPatternUpsertInput, 'expected_etag'>> = {
      ...draft,
      ...(etag ? { expected_etag: etag } : {}),
    }
    try {
      const result = await callOperation<SchemaWriteEnvelopePatternSummary>('pattern.upsert', args)
      return result.data
    } catch (err) {
      if (denied(err)) loseAccess(etag ? 'detail' : 'list')
      else if (etag && err instanceof ApiError && err.status === 404) retireRecord('missing')
      throw err
    }
  }

  async function remove(entry: Pick<SchemaPatternSummary, 'id' | 'etag'>) {
    const args: Pick<SchemaPatternDeleteInput, 'pattern_id' | 'expected_etag'> = {
      pattern_id: entry.id,
      expected_etag: entry.etag,
    }
    try {
      await callOperation<SchemaWriteEnvelopePatternSummary>('pattern.delete', args)
    } catch (err) {
      if (denied(err)) loseAccess('detail')
      else if (err instanceof ApiError && err.status === 404) retireRecord('missing')
      throw err
    }
  }

  onBeforeUnmount(() => {
    disposed = true
    listAbort?.abort()
    detailAbort?.abort()
  })

  return {
    page,
    loading,
    error,
    pageChecked,
    query,
    source,
    tags,
    previous,
    detail,
    detailLoading,
    detailError,
    detailChecked,
    missing,
    load,
    invalidatePage,
    filter,
    next,
    back,
    select,
    save,
    remove,
  }
}
