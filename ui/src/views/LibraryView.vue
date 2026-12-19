<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import TabBar from '@/components/TabBar.vue'
import ProjectPageHeader from '@/components/domain/ProjectPageHeader.vue'
import { UiButton, UiPageShell } from '@/components/ui'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'
import LibraryBrowser from './library/LibraryBrowser.vue'
import ProjectNotes from './library/notes/ProjectNotes.vue'
import { libraryLocation, parseLibraryQuery, type LibraryQuery } from './library/viewModel'

const route = useRoute()
const router = useRouter()
const history = router.options.history
const { projectId, isValid } = useProjectRouteScope(route)
const query = computed(() => parseLibraryQuery(route.query))
const browser = ref<InstanceType<typeof LibraryBrowser>>()
const notes = ref<InstanceType<typeof ProjectNotes>>()
const tabs = [{ key: 'saved', label: 'Saved information' }, { key: 'files', label: 'Files' }, { key: 'notes', label: 'Notes' }]

function changeTab(tab: string) {
  if (tab === 'notes') update({ tab, plugin: '', type: '', item: '' })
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
  if (failure || to.path !== from.path || to.path !== route.path) return
  const previous = parseLibraryQuery(from.query)
  const current = parseLibraryQuery(to.query)
  if (previous.tab !== current.tab) return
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
      :description="query.tab === 'notes'
        ? 'Write and link local Markdown notes for this project.'
        : query.tab === 'files'
          ? 'Inspect saved files, original references and earlier versions.'
          : 'Find decisions, learnings, experiments and records from this project.'"
    >
      <template #actions>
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
          v-else
          icon-left="puzzle"
          :href="`/projects/${projectId}/plugins`"
        >
          Browse plugins
        </UiButton>
        <UiButton
          icon-left="refresh"
          icon-only
          aria-label="Refresh Library"
          title="Refresh Library"
          :loading="notes?.loading || browser?.loading"
          :disabled="notes?.saving"
          @click="query.tab === 'notes' ? notes?.refresh() : browser?.refresh()"
        />
      </template>
      <template #tabs>
        <TabBar
          :tabs="tabs"
          :active-key="query.tab"
          aria-label="Library"
          @change="changeTab"
        />
      </template>
    </ProjectPageHeader>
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
