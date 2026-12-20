import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import {
  InboxListInputFolder as Folder, InboxListInputKindAnyOf0 as Kind,
  type SchemaInboxDetail, type SchemaInboxPage, type SchemaInboxSummary,
  type SchemaWriteEnvelopeInboxSummary,
} from '@/api'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import { createProjectRequestGate } from '@/lib/stackos/projectRequestGate'

// Library keys the entire reader by project. No message data survives a remount.
export function useInbox(projectId: number) {
  const requests = createProjectRequestGate()
  const folder = ref(Folder.inbox)
  const kind = ref<Kind | null>(null)
  const page = shallowRef<SchemaInboxPage>()
  const selection = ref('')
  const message = shallowRef<SchemaInboxDetail>()
  const listing = ref(false)
  const reading = ref(false)
  const loading = computed(() => listing.value || reading.value)
  const saving = ref<'markRead' | 'archive'>()
  const listError = ref('')
  const failedNext = ref(false)
  const readError = ref(false)
  const writeError = ref(false)
  const status = ref('')

  function close() {
    requests.invalidateOperation('detail')
    selection.value = ''
    message.value = undefined
    reading.value = readError.value = writeError.value = false
  }

  function lostAccess(error: unknown) {
    if (!(error instanceof ApiError)) return false
    const data = error.data as { code?: string; cleanup?: unknown } | undefined
    // A project being deleted is unavailable before its row disappears.
    const cleanup = error.status === 409 && error.code === -32008 && data?.cleanup != null
    if (!cleanup && ![401, 403, 404, 410].includes(error.status) && data?.code !== 'missing_scope') return false
    requests.invalidate()
    close()
    page.value = undefined
    listing.value = failedNext.value = false
    saving.value = undefined
    listError.value = 'Inbox access changed. Refresh to check again.'
    return true
  }

  async function load(append = false) {
    if (saving.value) return
    const request = requests.begin(projectId, 'list')
    listing.value = true
    failedNext.value = false
    listError.value = ''
    status.value = ''
    const previous = page.value
    try {
      // Refresh to the same depth so an open item on a later page stays visible.
      const items = append && previous ? [...previous.items] : []
      const target = append ? 0 : previous?.items.length ?? 0
      let cursor = append ? previous?.next_cursor : null
      let result: SchemaInboxPage
      do {
        result = await callOperation<SchemaInboxPage>('inbox.list', {
          project_id: projectId, folder: folder.value, kind: kind.value, cursor,
        })
        if (!request.isCurrent()) return
        items.push(...result.items)
        cursor = result.next_cursor
      } while (cursor && items.length < target)
      page.value = { ...result, items }
      if (selection.value && !append) {
        const selected = items.find(item => item.message_id === selection.value)
        if (!selected) close()
        else if (message.value) {
          message.value = { ...message.value, read_at: selected.read_at, archived_at: selected.archived_at }
          writeError.value = false
        }
      }
    } catch (error) {
      if (!request.isCurrent() || lostAccess(error)) return
      failedNext.value = append
      listError.value = append ? 'Could not load more messages.'
        : previous ? 'Refresh failed. Showing the previous results.' : 'Could not load messages.'
    } finally {
      if (request.isCurrent()) listing.value = false
      request.finish()
    }
  }

  function filter(nextFolder: Folder, nextKind: Kind | null) {
    if (saving.value || (nextFolder === folder.value && nextKind === kind.value)) return
    close()
    folder.value = nextFolder
    kind.value = nextKind
    page.value = undefined
    void load()
  }

  function updateSummary(summary: SchemaInboxSummary | SchemaInboxDetail) {
    const current = page.value
    if (!current) return
    const before = current.items.find(item => item.message_id === summary.message_id)
    if (!before) return
    const changed = { ...before, read_at: summary.read_at, archived_at: summary.archived_at }
    // Another reader can triage the message between list and open.
    const moved = folder.value === Folder.unread ? !!changed.read_at
      : folder.value === Folder.inbox && !!changed.archived_at
    page.value = {
      ...current,
      unread_count: !before.read_at && changed.read_at ? Math.max(0, current.unread_count - 1) : current.unread_count,
      items: moved ? current.items.filter(item => item !== before)
        : current.items.map(item => item === before ? changed : item),
    }
  }

  async function open(id: string) {
    if (listing.value || saving.value) return
    const request = requests.begin(projectId, 'detail')
    selection.value = id
    message.value = undefined
    readError.value = writeError.value = false
    reading.value = true
    status.value = ''
    try {
      const result = await callOperation<SchemaInboxDetail>('inbox.get', { project_id: projectId, message_id: id })
      if (!request.isCurrent()) return
      message.value = result
      updateSummary(result)
    } catch (error) {
      if (request.isCurrent() && !lostAccess(error)) readError.value = true
    } finally {
      if (request.isCurrent()) reading.value = false
      request.finish()
    }
  }

  async function triage(action: 'markRead' | 'archive') {
    const item = message.value
    if (!item || saving.value || loading.value) return
    const request = requests.begin(projectId, 'write')
    saving.value = action
    writeError.value = false
    try {
      const { data } = await callOperation<SchemaWriteEnvelopeInboxSummary>('inbox.' + action, {
        project_id: projectId, message_id: item.message_id,
      })
      if (!request.isCurrent()) return
      updateSummary(data)
      if (page.value && (data.archived_at || folder.value === Folder.unread)) {
        close()
      } else {
        message.value = { ...item, read_at: data.read_at, archived_at: data.archived_at }
      }
      status.value = data.archived_at ? 'Message archived.' : 'Message marked read.'
    } catch (error) {
      if (request.isCurrent() && !lostAccess(error)) writeError.value = true
    } finally {
      if (request.isCurrent()) saving.value = undefined
      request.finish()
    }
  }

  onMounted(() => load())
  onBeforeUnmount(requests.invalidate)
  return { folder, kind, page, selection, message, loading, listing, reading, saving,
    listError, failedNext, readError, writeError, status, load, filter, open, close, triage }
}
