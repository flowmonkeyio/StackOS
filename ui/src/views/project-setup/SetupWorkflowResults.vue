<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import StatusBadge from '@/components/StatusBadge.vue'
import { UiButton, UiIcon } from '@/components/ui'
import type { SetupRow } from './viewModel'

const props = defineProps<{
  rows: SetupRow[]
  projectId: number
  canUpdate: boolean
  checking: boolean
  writing: boolean
}>()
const emit = defineEmits<{ update: [key: string]; refresh: [] }>()
const route = useRoute()
const history = useRouter().options.history
const table = ref<HTMLTableElement>()
const actions = computed(() => props.rows.some(row => row.updatable || row.checking))

function destination(row: SetupRow) {
  const setupOrigin = { projectId: props.projectId, path: route.fullPath, href: row.path!, key: row.key }
  return { path: row.path!, state: { setupOrigin } }
}

type Visit = { path: string; projectId: number; href: string; key: string; top: number; open: string[] }
function remember(event: MouseEvent, row: SetupRow) {
  if (event.defaultPrevented || event.button || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
  if (!table.value || history.location !== route.fullPath || !(event.currentTarget instanceof HTMLElement)) return
  const open = [...table.value.querySelectorAll<HTMLDetailsElement>('details[open]')].map(item => item.dataset.key!)
  const setupVisit: Visit = { ...destination(row).state.setupOrigin, open, top: event.currentTarget.getBoundingClientRect().top }
  history.replace(route.fullPath, { ...history.state, setupVisit })
}

// Mounted only after this project's fresh setup read. Store no receipt, answer
// or arbitrary URL in the return controls. Re-resolve the exact source first.
onMounted(() => {
  const visit = history.state.setupVisit as Visit | undefined
  if (!visit || !table.value || visit.projectId !== props.projectId || visit.path !== route.fullPath || history.location !== route.fullPath) return
  history.replace(route.fullPath, { ...history.state, setupVisit: null })
  if (!Array.isArray(visit.open) || !Number.isFinite(visit.top)) return
  const link = [...table.value.querySelectorAll<HTMLAnchorElement>('a')].find(item =>
    item.dataset.key === visit.key && item.getAttribute('href') === history.createHref(visit.href))
  if (!link) return
  for (const item of table.value.querySelectorAll<HTMLDetailsElement>('details')) item.open = visit.open.includes(item.dataset.key!)
  link.focus({ preventScroll: true })
  const delta = link.getBoundingClientRect().top - visit.top
  if (delta) window.scrollBy({ top: delta, behavior: 'instant' })
})
</script>

<template>
  <section
    aria-label="Workflow setup results"
    class="setup-results"
  >
    <header>
      <h2 class="t-h3">
        Workflow results
      </h2>
      <span>{{ rows.length }} {{ rows.length === 1 ? 'workflow' : 'workflows' }}</span>
    </header>
    <div
      v-if="rows.length"
      class="results-list"
    >
      <table
        ref="table"
        aria-label="Workflow setup results"
        :class="{ actions }"
      >
        <thead>
          <tr>
            <th scope="col">
              Workflow
            </th>
            <th scope="col">
              Configured result
            </th>
            <th scope="col">
              Status
            </th>
            <th
              v-if="actions"
              scope="col"
              class="action"
            >
              Action
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in rows"
            :key="row.key"
            :data-workflow="row.key"
          >
            <td class="name">
              <RouterLink
                v-if="row.path"
                :to="destination(row)"
                class="focus-ring"
                :data-key="row.key"
                @click.capture="remember($event, row)"
              >
                <span>{{ row.name }}</span>
                <UiIcon
                  name="arrow-up-right"
                  :size="14"
                />
              </RouterLink>
              <span v-else>{{ row.name }}</span>
              <small v-if="row.updatable || row.checking">
                <span><span class="sr-only">Last verified setup: </span>{{ row.previous ?? 'Not verified' }}</span>
                <UiIcon
                  name="arrow-right"
                  :size="13"
                />
                <span><span class="sr-only">Available </span>{{ row.next ?? 'Unavailable' }}</span>
              </small>
              <small v-else>{{ row.previous ? 'Last verified setup: ' + row.previous : 'Not yet verified' }}</small>
            </td>
            <td class="result">
              <p>{{ row.summary }}</p>
              <details
                :data-key="row.key"
                :open="row.partial || row.status === 'activation_blocked'"
              >
                <summary
                  class="focus-ring"
                  :aria-label="'Result details for ' + row.label"
                >
                  Result details
                  <UiIcon
                    name="chevron-down"
                    :size="14"
                  />
                </summary>
                <div>
                  <p
                    v-for="(detail, index) in row.details"
                    :key="index"
                  >
                    {{ detail }}
                  </p>
                  <p v-if="row.status === 'activation_blocked'">
                    <RouterLink
                      class="focus-ring text-fg-link"
                      :to="`/projects/${projectId}/agents`"
                    >Review role defaults</RouterLink>
                  </p>
                  <p
                    v-if="row.partial"
                    class="text-warning-fg"
                  >
                    Files may have changed. The last verified setup is retained. Check the files before continuing.
                  </p>
                  <p>
                    {{ row.key }}<template v-if="row.next">
                      · Available {{ row.next }}
                    </template>
                  </p>
                </div>
              </details>
            </td>
            <td class="state">
              <StatusBadge
                domain="projectSetup"
                :status="row.status"
              />
            </td>
            <td
              v-if="actions"
              class="action"
            >
              <UiButton
                v-if="row.checking"
                size="sm"
                icon-left="refresh"
                :aria-label="'Check update for ' + row.label"
                :loading="checking"
                :disabled="writing"
                @click="emit('refresh')"
              >
                Check
              </UiButton>
              <UiButton
                v-else-if="row.updatable"
                size="sm"
                icon-left="refresh"
                :aria-label="'Update ' + row.label"
                :disabled="!canUpdate"
                @click="emit('update', row.key)"
              >
                Update
              </UiButton>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-else>
      No workflow results yet. This list will show each workflow checked during setup.
    </p>
    <p class="note">
      Setup prepares and verifies workflows. Project work starts separately.
    </p>
  </section>
</template>

<style scoped>
.setup-results { padding-inline: var(--inset); border-radius: var(--radius); background: var(--panel); overflow-wrap: anywhere; }
header { display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; padding-block: var(--inset); gap: 8px; }
header span, .note { color: var(--muted); font-size: 13px; }
.note { padding-block: 14px 18px; }
.results-list { border: 1px solid var(--line); border-radius: 14px; overflow: hidden; }
table, thead, tbody { display: block; width: 100%; }
tr { display: grid; grid-template-columns: minmax(0, 1.05fr) minmax(0, 1.23fr) minmax(156px, .51fr); column-gap: clamp(13px, 1.55cqw, 25px); align-items: start; padding: 17px clamp(14px, 1.35cqw, 22px); }
.actions tr { grid-template-columns: minmax(0, 1.1fr) minmax(0, 1.23fr) minmax(159px, .54fr) 105px; }
tr + tr { border-top: 1px solid var(--line); }
thead tr { font-size: 13px; color: var(--muted); background: var(--soft); padding-block: 12px; }
th { font-weight: 500; text-align: left; }
th.action { padding-right: 8px; }
.name { display: grid; min-width: 0; gap: 5px; font-weight: 555; line-height: 1.45; letter-spacing: -.01em; }
.name a { display: inline-flex; align-items: center; gap: 7px; min-height: 24px; justify-self: start; max-width: 100%; }
.name svg { flex: none; color: var(--muted); }
.name a:hover, summary:hover { color: var(--accent); }
small { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; color: var(--muted); font-weight: 440; font-size: 12px; letter-spacing: normal; font-variant-numeric: tabular-nums; }
.result { font-size: 13.5px; color: var(--muted); line-height: 1.5; padding-top: 2px; min-width: 0; }
.result > p { text-wrap: balance; }
summary { cursor: pointer; color: var(--text); font-size: 13px; font-weight: 520; margin-top: 4px; display: inline-flex; vertical-align: middle; align-items: center; gap: 6px; line-height: 18px; min-height: 28px; padding: 5px 0; }
summary svg { transition: transform 180ms ease-out; }
details[open] summary svg { transform: rotate(180deg); }
details > div { display: grid; gap: 7px; padding-top: 9px; border-top: 1px solid var(--line); font-size: 13px; }
.state { min-height: 34px; display: flex; align-items: center; }
.action { justify-self: end; align-self: start; }
.action .ui-button { min-width: 94px; min-height: 34px; gap: 6px; padding-inline: 12px; font-size: 13px; }
.action .ui-button:hover:enabled { color: var(--accent); background: var(--accent-bg); }
@container setup (max-width: 900px) {
  table tr, .actions tr { grid-template-columns: minmax(0, 1fr) auto; gap: 9px 14px; padding: 16px; }
  thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .result { grid-row: 2; grid-column: 1; }
  .state { grid-row: 1; grid-column: 2; justify-self: end; }
  .action { grid-row: 2; grid-column: 2; }
}
@container setup (max-width: 550px) {
  table tr, .actions tr { gap: 9px; padding: 14px; }
  .name { grid-column: 1 / -1; }
  .state { grid-row: 2; grid-column: 1; justify-self: start; }
  .action { grid-row: 2; grid-column: 2; }
  .result { grid-row: 3; grid-column: 1 / -1; }
  .action .ui-button { min-width: 0; font-size: 12px; padding-inline: 10px; min-height: 36px; }
}
@container setup (max-width: 345px) {
  table tr, .actions tr { grid-template-columns: minmax(0, 1fr); }
  .action { grid-column: 1; grid-row: 3; justify-self: start; }
  .action:empty { display: none; }
  .result { grid-row: 4; }
}
</style>
