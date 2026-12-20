<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import TabBar from '@/components/TabBar.vue'
import ProjectPageHeader from '@/components/domain/ProjectPageHeader.vue'
import { UiButton, UiIconButton, UiPageShell } from '@/components/ui'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'
import LibraryBrowser from './library/LibraryBrowser.vue'
import ProjectInbox from './library/inbox/ProjectInbox.vue'
import { useInboxCount } from './library/inbox/useInboxCount'
import ProjectNotes from './library/notes/ProjectNotes.vue'
import { libraryLocation, parseLibraryQuery, type LibraryQuery } from './library/viewModel'

const route = useRoute()
const router = useRouter()
const history = router.options.history
const { projectId, isValid } = useProjectRouteScope(route)
const query = computed(() => parseLibraryQuery(route.query))
const browser = ref<InstanceType<typeof LibraryBrowser>>()
const notes = ref<InstanceType<typeof ProjectNotes>>()
const inbox = ref<InstanceType<typeof ProjectInbox>>()
const active = computed(() => notes.value ?? inbox.value ?? browser.value)
const badge = useInboxCount()
const tabs = computed(() => [
  { key: 'saved', label: 'Saved information' },
  { key: 'files', label: 'Files' },
  { key: 'notes', label: 'Notes' },
  { key: 'inbox', label: 'Inbox', count: query.value.tab === 'inbox' ? inbox.value?.unreadCount : badge.unreadCount.value },
])
const descriptions = {
  saved: 'Find decisions, learnings, experiments and records from this project.',
  files: 'Inspect saved files, original references and earlier versions.',
  notes: 'Write and link local Markdown notes for this project.',
  inbox: 'Review messages sent to this project. Changes apply to everyone.',
}

function refreshBadge() {
  // The Inbox list already includes this total. Never load summaries on other tabs.
  if (isValid.value && query.value.tab !== 'inbox') void badge.refresh(projectId.value)
}
onMounted(refreshBadge)

function refresh() {
  active.value?.refresh()
  refreshBadge()
}

function changeTab(tab: string) {
  if (tab === 'notes' || tab === 'inbox') update({ tab, plugin: '', type: '', item: '' })
  else update({ tab: tab === 'files' ? 'files' : 'saved', type: '', item: '' })
}

function update(patch: Partial<LibraryQuery>) {
  const next = { ...query.value, ...patch }
  const destination = libraryLocation(projectId.value, next)
  if (next.item && !query.value.item) {
    // One route-owned visit for the whole reading session, including Next/Previous.
    const libraryOrigin = { path: route.fullPath, id: projectId.value, opener: next.item }
    void router.push({ ...destination, state: { libraryOrigin } })
    return
  }
  const origin = history.state.libraryOrigin as { id?: number; path?: string } | undefined
  if (!next.item && query.value.item && origin?.id === projectId.value &&
      typeof origin.path === 'string' && history.state.back === origin.path &&
      origin.path.split(/[?#]/)[0] === route.path && history.location === route.fullPath &&
      !patch.tab && patch.type === undefined && patch.plugin === undefined) {
    router.back()
    return
  }
  void router.replace({ ...destination, state: { libraryOrigin: next.item ? history.state.libraryOrigin ?? null : null } })
}

// A route-backed reader has one visit. A browser pop returns from its
// nested source or preview first, just as Escape does in the local reader.
const guard = router.beforeResolve((to, from) => {
  if (from.fullPath === route.fullPath && to.path === from.path && history.location === to.fullPath &&
      from.query.item && !to.query.item && browser.value?.stepBack()) return false
})
const remove = router.afterEach((to, from, failure) => {
  if (failure || to.path !== route.path || to.matched.at(-1) !== from.matched.at(-1)) return
  const previous = parseLibraryQuery(from.query)
  const current = parseLibraryQuery(to.query)
  if (to.path !== from.path || previous.tab !== current.tab) {
    badge.replace()
    refreshBadge()
    return
  }
  if (previous.plugin !== current.plugin || previous.type !== current.type) {
    void nextTick(() => browser.value?.checkSelection())
  }
})
onBeforeUnmount(() => { guard(); remove() })
</script>

<template>
  <UiPageShell>
    <ProjectPageHeader
      :project-id="projectId"
      title="Library"
      :description="descriptions[query.tab]"
    >
      <template #actions>
        <UiIconButton
          icon-left="refresh"
          aria-label="Refresh Library"
          title="Refresh Library"
          :loading="active?.loading"
          :disabled="notes?.saving || inbox?.saving"
          @click="refresh"
        />
        <UiButton
          v-if="query.tab === 'notes'"
          icon-left="plus"
          :variant="notes?.editing ? 'secondary' : 'primary'"
          :disabled="!notes || notes.saving"
          @click="notes?.create()"
        >
          New note
        </UiButton>
        <UiButton
          v-else-if="query.tab !== 'inbox'"
          icon-left="puzzle"
          :href="`/projects/${projectId}/plugins`"
        >
          Browse plugins
        </UiButton>
      </template>
    </ProjectPageHeader>
    <TabBar
      class="library-tabs"
      :tabs="tabs"
      :active-key="query.tab"
      aria-label="Library"
      @change="changeTab"
    />
    <div
      v-if="isValid"
      role="tabpanel"
      :aria-labelledby="`cs-tab-${query.tab}`"
    >
      <ProjectNotes
        v-if="query.tab === 'notes'"
        :key="projectId"
        ref="notes"
        :project-id="projectId"
      />
      <ProjectInbox
        v-else-if="query.tab === 'inbox'"
        :key="projectId"
        ref="inbox"
        :project-id="projectId"
      />
      <LibraryBrowser
        v-else
        ref="browser"
        :key="`${projectId}:${query.tab}`"
        :project-id="projectId"
        :query="query"
        @update="update"
      />
    </div>
  </UiPageShell>
</template>

<style scoped>
@media (max-width: 500px) {
  .library-tabs :deep(.ui-tabs) { width: 100%; }
  .library-tabs :deep([role='tab']) {
    flex: 1 1 auto;
    min-width: min-content;
    padding-inline: 5px;
    font-size: 13px;
  }
  .library-tabs :deep([role='tab'] span) { white-space: normal; }
  .library-tabs :deep(#cs-tab-inbox) { flex-wrap: wrap; row-gap: 1px; }
}
</style>
