import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import {
  InboxListInputFolder as Folder, InboxListInputKindAnyOf0 as Kind,
  type SchemaInboxDetail, type SchemaInboxPage, type SchemaInboxSummary,
  type SchemaWriteEnvelopeInboxSummary,
} from '@/api'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import { createProjectRequestGate } from '@/lib/stackos/projectRequestGate'
import { useInboxCount } from './useInboxCount'

// Library keys the entire reader by project. No message data survives a remount.
export function useInbox(projectId: number) {
  const requests = createProjectRequestGate()
  const count = useInboxCount(lostAccess)
  const folder = ref(Folder.inbox)
  const kind = ref<Kind | null>(null)
  const sender = ref('')
  const senderId = computed(() => /^#\d+$/.test(sender.value.trim()) ? Number(sender.value.trim().slice(1)) : null)
  const invalidSender = computed(() => senderId.value !== null && (!Number.isSafeInteger(senderId.value) || senderId.value < 1))
  let delay: ReturnType<typeof setTimeout> | undefined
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
    count.replace()
    clearTimeout(delay)
    close()
    sender.value = ''
    page.value = undefined
    listing.value = failedNext.value = false
    saving.value = undefined
    listError.value = 'Inbox access changed. Refresh to check again.'
    return true
  }

  function detail(id: string) {
    return callOperation<SchemaInboxDetail>('inbox.get', { project_id: projectId, message_id: id })
  }

  function inFolder(row: SchemaInboxSummary | SchemaInboxDetail) {
    if (folder.value === Folder.archived) return !!row.archived_at
    return !row.archived_at && (folder.value !== Folder.unread || !row.read_at)
  }

  async function load(append = false) {
    clearTimeout(delay)
    if (saving.value) return
    if (invalidSender.value) return
    const id = senderId.value
    const name = id === null ? sender.value.trim() || null : null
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
          from_project_id: id, sender_query: name,
        })
        if (!request.isCurrent()) return
        items.push(...result.items)
        cursor = result.next_cursor
      } while (cursor && items.length < target)
      // New arrivals can displace an open row beyond the refreshed pages.
      // Leave earlier rows alone on append, but reconcile a displaced reader
      // until its row returns or the last page confirms it left this folder.
      const selected = selection.value
      const retained = append && previous?.items.some(item => item.message_id === selected)
      const row = items.find(item => item.message_id === selected)
      const displaced = selected && !row && cursor ? await detail(selected) : undefined
      if (!request.isCurrent()) return
      page.value = { ...result, items }
      count.replace(result.unread_count)
      if (selected && selected === selection.value && !retained) {
        const current = row ?? displaced
        if (!current || !inFolder(current)) close()
        else if (displaced) {
          message.value = displaced
          readError.value = writeError.value = false
        } else if (message.value) {
          message.value = { ...message.value, read_at: current.read_at, archived_at: current.archived_at }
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

  function filter(nextFolder: Folder, nextKind: Kind | null, nextSender = sender.value) {
    if (saving.value || (nextFolder === folder.value && nextKind === kind.value && nextSender === sender.value)) return
    const typing = nextSender !== sender.value && !!nextSender.trim()
    clearTimeout(delay)
    requests.invalidateOperation('list')
    close()
    folder.value = nextFolder
    kind.value = nextKind
    sender.value = nextSender
    page.value = undefined
    failedNext.value = false
    listError.value = status.value = ''
    listing.value = !invalidSender.value
    if (invalidSender.value) return
    if (typing) delay = setTimeout(() => load(), 200)
    else void load()
  }

  function updateSummary(summary: SchemaInboxSummary | SchemaInboxDetail) {
    const current = page.value
    if (!current) return
    const before = current.items.find(item => item.message_id === summary.message_id)
    if (before) {
      const changed = { ...before, read_at: summary.read_at, archived_at: summary.archived_at }
      page.value = {
        ...current,
        items: inFolder(changed) ? current.items.map(item => item === before ? changed : item)
          : current.items.filter(item => item !== before),
      }
    }
    // A later page may already include the effect of another reader's change.
    if (saving.value || before?.read_at !== summary.read_at || before?.archived_at !== summary.archived_at) {
      count.replace()
      void count.refresh(projectId)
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
      const result = await detail(id)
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
  onBeforeUnmount(() => { clearTimeout(delay); requests.invalidate() })
  return { folder, kind, sender, invalidSender, page, unreadCount: count.unreadCount, countError: count.countError,
    selection, message, loading, listing, reading, saving,
    listError, failedNext, readError, writeError, status, load, filter, open, close, triage }
}
