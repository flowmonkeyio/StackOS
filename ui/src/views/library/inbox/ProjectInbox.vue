<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { InboxListInputFolder as Folder, InboxListInputKindAnyOf0 as Kind } from '@/api'
import MarkdownView from '@/components/MarkdownView.vue'
import { UiButton, UiCallout, UiEmptyState, UiIcon, UiInput, UiLoadingState, UiSelect } from '@/components/ui'
import { formatAbsoluteDateTime, formatRelativeDateTime } from '@/lib/stackos/time'
import { humanLabel } from '../viewModel'
import { noteMarkdown } from '../notes/viewModel'
import { useInbox } from './useInbox'

const props = defineProps<{ projectId: number }>()
const {
  folder, kind, sender, invalidSender, page, unreadCount, countError, selection, message, loading, listing, reading, saving,
  listError, failedNext, readError, writeError, status, load, filter, open, close, triage,
} = useInbox(props.projectId)
const reader = ref<HTMLElement>()
const list = ref<HTMLElement>()
const choices = Object.values(Kind)
const kinds = [
  { value: '', label: 'All kinds' },
  ...choices.map(value => ({ value, label: humanLabel(value) })),
]
// No resolver destinations. All links, images and raw HTML become inert text.
const render = noteMarkdown([], 'inert')
const empty = computed(() => {
  if (sender.value.trim()) return { title: 'No matching messages', description: 'Try another sender name or clear the sender filter.' }
  if (kind.value) return { title: 'No matching messages', description: 'Choose another kind to see more messages.' }
  if (folder.value === Folder.archived) return { title: 'No archived messages', description: 'Messages you archive stay here for the project.' }
  if (folder.value === Folder.unread) return { title: 'No unread messages', description: 'Open Inbox to see messages already marked read.' }
  return { title: 'No messages yet', description: 'Agents can send reports, requests and feedback to this project.' }
})

function focusList(index = 0) {
  const buttons = list.value?.querySelectorAll<HTMLButtonElement>('button[data-message]')
  const target = buttons?.[index] ?? buttons?.[buttons.length - 1] ?? list.value
  target?.focus()
}
function selectedIndex() {
  return page.value?.items.findIndex(row => row.message_id === selection.value) ?? 0
}
async function show(id: string) {
  void open(id)
  await nextTick()
  reader.value?.focus()
}
async function back() {
  if (saving.value) return
  const index = selectedIndex()
  close()
  await nextTick()
  focusList(index)
}
async function change(action: 'markRead' | 'archive') {
  const index = selectedIndex()
  await triage(action)
  await nextTick()
  if (selection.value) reader.value?.focus()
  else focusList(index)
}
async function more() {
  const count = page.value?.items.length ?? 0
  await load(true)
  await nextTick()
  if (!listError.value) focusList(count)
}

defineExpose({ refresh: () => load(), loading, unreadCount, saving: computed(() => !!saving.value) })
</script>

<template>
  <div
    class="project-inbox"
    :class="{ selected: selection }"
  >
    <div class="mailbox">
      <div class="filters flex flex-wrap items-center justify-between gap-3">
        <div
          role="group"
          aria-label="Message folders"
          class="flex flex-wrap gap-1"
        >
          <UiButton
            v-for="value in Object.values(Folder)"
            :key="value"
            size="sm"
            :aria-pressed="folder === value"
            :variant="folder === value ? 'secondary' : 'ghost'"
            :disabled="!!saving"
            @click="filter(value, kind)"
          >
            {{ humanLabel(value) }}
            <span
              v-if="value === Folder.unread && unreadCount !== undefined"
              class="tabular-nums text-fg-muted"
            >{{ unreadCount.toLocaleString() }}</span>
          </UiButton>
        </div>
        <div class="search-tools">
          <form
            role="search"
            aria-label="Filter messages"
            @submit.prevent="load()"
          >
            <UiInput
              type="search"
              size="sm"
              aria-label="Filter by sender name or project ID"
              placeholder="Sender name or #ID"
              maxlength="200"
              :invalid="invalidSender"
              :disabled="!!saving"
              :model-value="sender"
              @update:model-value="filter(folder, kind, String($event ?? ''))"
            >
              <template #prefix>
                <UiIcon
                  name="search"
                  class="size-4"
                />
              </template>
            </UiInput>
          </form>
          <UiSelect
            aria-label="Message kind"
            size="sm"
            :options="kinds"
            :model-value="kind ?? ''"
            :disabled="!!saving"
            @update:model-value="value => filter(folder, choices.find(choice => choice === value) ?? null)"
          />
        </div>
      </div>
      <p
        v-if="invalidSender"
        class="m-3 text-sm text-danger-fg"
        role="alert"
      >
        Enter a positive project ID after # or search by sender name.
      </p>
      <p
        v-if="countError"
        class="m-3 text-sm text-fg-muted"
        role="status"
      >
        Unread count unavailable. Refresh Library to try again.
      </p>
      <p
        role="status"
        class="sr-only"
      >
        {{ status }}
      </p>
      <UiCallout
        v-if="listError"
        tone="danger"
        class="m-3"
      >
        {{ listError }}
        <template #actions>
          <UiButton
            size="sm"
            :disabled="!!saving"
            @click="failedNext ? more() : load()"
          >
            Retry
          </UiButton>
        </template>
      </UiCallout>
      <div class="content">
        <div
          ref="list"
          class="messages min-w-0"
          role="region"
          aria-label="Received messages"
          tabindex="-1"
        >
          <UiLoadingState
            v-if="listing && !page"
            label="Loading messages…"
          />
          <UiEmptyState
            v-else-if="page && !page.items.length && !page.next_cursor && !listError"
            v-bind="empty"
            role="status"
            icon="inbox"
          />
          <ul
            v-if="page?.items.length"
            class="grid gap-1"
          >
            <li
              v-for="row in page.items"
              :key="row.message_id"
              class="min-w-0"
            >
              <button
                type="button"
                class="message focus-ring-inset"
                :data-message="row.message_id"
                :aria-current="selection === row.message_id || undefined"
                :disabled="!!saving || listing"
                @click="show(row.message_id)"
              >
                <span
                  v-if="!row.read_at"
                  class="dot"
                ><span class="sr-only">Unread</span></span>
                <span class="sender flex min-w-0 items-baseline gap-1.5">
                  <bdi class="truncate">{{ row.from_project_name }}</bdi>
                  <span class="text-xs text-fg-muted">#{{ row.from_project_id }}</span>
                </span>
                <time
                  :datetime="row.created_at"
                  :title="formatAbsoluteDateTime(row.created_at)"
                >{{ formatRelativeDateTime(row.created_at) }}</time>
                <span
                  class="subject"
                  :class="{ 'font-semibold': !row.read_at }"
                >{{ row.subject }}</span>
                <span class="category">{{ humanLabel(row.kind) }}</span>
              </button>
            </li>
          </ul>
          <UiButton
            v-if="page?.next_cursor && !listError"
            size="sm"
            variant="ghost"
            block
            :loading="listing"
            :disabled="!!saving || reading"
            @click="more"
          >
            Load more
          </UiButton>
        </div>
        <article
          v-if="selection"
          ref="reader"
          class="reader"
          tabindex="-1"
          aria-label="Received message"
          @keydown.esc="back"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <UiButton
              icon-left="chevron-left"
              variant="ghost"
              size="sm"
              :disabled="!!saving"
              @click="back"
            >
              All messages
            </UiButton>
            <div
              v-if="message && !message.archived_at"
              class="flex flex-wrap gap-2"
            >
              <UiButton
                v-if="!message.read_at"
                icon-left="check"
                size="sm"
                :loading="saving === 'markRead'"
                :disabled="!!saving || listing"
                @click="change('markRead')"
              >
                Mark read
              </UiButton>
              <UiButton
                size="sm"
                icon-left="archive"
                :loading="saving === 'archive'"
                :disabled="!!saving || listing"
                @click="change('archive')"
              >
                Archive
              </UiButton>
            </div>
          </div>
          <UiLoadingState
            v-if="reading"
            label="Opening message…"
            shape="detail"
          />
          <UiCallout
            v-else-if="readError"
            tone="danger"
          >
            Could not open this message.
            <template #actions>
              <UiButton
                size="sm"
                @click="show(selection)"
              >
                Retry
              </UiButton>
            </template>
          </UiCallout>
          <template v-else-if="message">
            <UiCallout
              v-if="writeError"
              tone="danger"
            >
              Could not confirm this change. Refresh Library before trying again.
            </UiCallout>
            <div>
              <h2 class="text-xl font-semibold leading-tight">
                {{ message.subject }}
              </h2>
              <p class="mt-2 text-sm text-fg-muted">
                From <bdi>{{ message.from_project_name }}</bdi> (#{{ message.from_project_id }})
                · {{ humanLabel(message.kind) }} · {{ message.archived_at ? 'Archived' : message.read_at ? 'Read' : 'Unread' }}
              </p>
              <time
                class="text-xs text-fg-muted"
                :datetime="message.created_at"
              >{{ formatAbsoluteDateTime(message.created_at) }}</time>
            </div>
            <MarkdownView
              :source="message.body"
              :render-markdown="render"
            />
          </template>
        </article>
      </div>
    </div>
  </div>
</template>

<style scoped>
.project-inbox { container: inbox / inline-size; }
.mailbox { background: var(--panel); border-radius: var(--radius); overflow-wrap: anywhere; }
.filters { padding: 16px var(--inset); border-bottom: 1px solid var(--line); }
.search-tools { display: grid; grid-template-columns: minmax(0, 235px) 165px; gap: 10px; }
.messages { padding: 8px; }
.selected .content {
  display: grid;
  grid-template-columns: clamp(265px, 30%, 360px) minmax(0, 1fr);
  min-height: min(55vh, 530px);
}
.message {
  width: 100%;
  display: grid;
  grid-template-columns: 8px minmax(80px, 20%) minmax(0, 1fr) 130px 100px;
  grid-template-areas: "dot sender subject category time";
  align-items: center;
  gap: 4px 12px;
  padding: 16px;
  border-radius: 12px;
  text-align: left;
  font-size: 0.875rem;
  transition: background var(--duration-fast);
}
.message:enabled:hover { background: var(--hover); }
.message[aria-current] { background: var(--soft); }
.dot { grid-area: dot; width: 7px; height: 7px; border-radius: 50%; background: var(--text); }
.sender { grid-area: sender; font-weight: 500; }
.subject { grid-area: subject; }
.category { grid-area: category; }
.message time { grid-area: time; text-align: right; font-variant-numeric: tabular-nums; }
.category, .message time { font-size: 0.8125rem; color: var(--muted); }
.selected .messages { max-height: 70dvh; overflow-y: auto; }
.selected .message {
  grid-template-columns: 8px minmax(0, 1fr) auto;
  grid-template-areas: "dot sender time" ". subject subject" ". category category";
  padding: 14px 12px;
  column-gap: 9px;
}
.reader {
  min-width: 0;
  display: grid;
  gap: 20px;
  align-content: start;
  padding: clamp(16px, 2cqi, 28px);
  border-left: 1px solid var(--line);
}
.reader :deep(.cs-markdown) { max-width: 72ch; min-width: 0; overflow-x: auto; }
.reader :deep(.cs-markdown :first-child) { margin-top: 0; }
.reader:focus-visible, .messages:focus-visible, .message:focus-visible {
  outline: 2px solid var(--color-border-focus);
  outline-offset: -2px;
  border-radius: 12px;
}
@container inbox (max-width: 720px) {
  .search-tools { width: 100%; grid-template-columns: minmax(0, 1fr) 165px; }
  .selected .content { display: block; min-height: 0; }
  .reader { border: 0; }
  .selected .messages, .selected .filters { display: none; }
  .message {
    grid-template-columns: 8px minmax(0, 1fr) auto;
    grid-template-areas: "dot sender time" ". subject subject" ". category category";
    padding: 14px 12px;
    column-gap: 9px;
  }
}
@container inbox (max-width: 480px) {
  .filters { padding: 12px; }
  .search-tools { grid-template-columns: minmax(0, 1fr); }
}
</style>
