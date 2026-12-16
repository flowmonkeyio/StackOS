import { nextTick, onBeforeUpdate, ref, type Ref } from 'vue'
import { onBeforeRouteLeave, useRouter } from 'vue-router'
import { useSchedulesStore, type ScheduledRun } from '@/stores/schedules'

type Visit = {
  project: number
  path: string
  request: number
  task: string
  schedule: number
  plan: number | null
  trigger: 'link' | 'name' | 'detail'
  top: number
  query: string
  status: string
  filter: number | null
  tail: number
}

function trigger(request: number, source: Visit['trigger']) {
  return document.querySelector<HTMLElement>('[data-run-request="' + request + '"] [data-run-trigger="' + source + '"]')
}

/** The shell consumes a drawer visit for Work. Record its opener before that visit exists. */
export function useRunHistoryLocation(projectId: Readonly<Ref<number>>) {
  const router = useRouter()
  const history = router.options.history
  const store = useSchedulesStore()
  const previous = history.state?.scheduleReturn as Visit | undefined
  let origin = previous && previous.project === projectId.value && previous.path === router.currentRoute.value.fullPath
    && Number.isSafeInteger(previous.request) && previous.request > 0 && Number.isFinite(previous.top)
    && typeof previous.query === 'string' && typeof previous.status === 'string'
    && ['name', 'detail', 'link'].includes(previous.trigger) ? previous : undefined
  const activeTab = ref(origin ? 'runs' : 'automations')
  const runSearch = ref('')
  const runStatus = ref('')
  const schedule = ref<number | null>(null)
  function remember(row: ScheduledRun, source: Visit['trigger']) {
    const path = router.currentRoute.value.fullPath
    const opener = trigger(row.request_id, source)
    if (!row.task_key || !opener || history.location !== path || row.project_id !== projectId.value) return
    const scheduleReturn: Visit = {
      project: projectId.value, path, request: row.request_id, task: row.task_key, schedule: row.schedule_id,
      plan: row.run_plan_id, trigger: source, top: opener.getBoundingClientRect().top, query: runSearch.value,
      status: runStatus.value, filter: schedule.value, tail: store.runs.at(-1)?.request_id ?? row.request_id,
    }
    history.replace(path, { ...history.state, scheduleReturn })
  }

  function clearReturn() {
    origin = undefined
    if (history.state?.scheduleReturn && history.location === router.currentRoute.value.fullPath) {
      history.replace(history.location, { ...history.state, scheduleReturn: null })
    }
  }
  // An ordinary dismissal consumes the shell's separate dialog visit. When
  // the page later leaves, discard its earlier opener unless this is the
  // matching Work destination. Never write into the destination of a pop.
  onBeforeRouteLeave(to => {
    const visit = history.state?.scheduleReturn as Visit | undefined
    if (visit && (activeTab.value !== 'runs' || to.path !== '/projects/' + visit.project + '/tasks' ||
      to.query.task !== visit.task || to.query.view !== 'graph')) clearReturn()
  })
  function clearRuns() {
    runSearch.value = ''
    runStatus.value = ''
    schedule.value = null
    clearReturn()
  }
  onBeforeUpdate(() => {
    if (store.runsAccessLost) clearRuns()
    if (schedule.value != null && !store.items.some(row => row.id === schedule.value)) schedule.value = null
  })
  function readRuns(id: number, more = false) {
    const visit = origin
    if (!visit || visit.project !== id || visit.path !== router.currentRoute.value.fullPath ||
      activeTab.value !== 'runs' || runSearch.value || runStatus.value || schedule.value != null) {
      return store.refreshRuns(id, more)
    }
    const tail = Number.isSafeInteger(visit.tail) && visit.tail > 0 && visit.tail <= visit.request
      ? visit.tail : visit.request
    return store.refreshRuns(id, more, tail)
  }
  function restore() {
    if (store.runsAccessLost) {
      clearRuns()
      return
    }
    if (!origin || store.runsLoading || store.loading || store.runsAt == null) return
    const visit = origin
    if (activeTab.value !== 'runs' || runSearch.value || runStatus.value || schedule.value != null ||
      store.runsError || router.currentRoute.value.fullPath !== visit.path || projectId.value !== visit.project) {
      clearReturn()
      return
    }
    const row = store.runs.find(item => item.request_id === visit.request)
    clearReturn()
    if (!row || row.project_id !== visit.project || row.task_key !== visit.task || row.run_plan_id !== visit.plan ||
      row.schedule_id !== visit.schedule || (visit.filter != null && !store.items.some(item => item.id === visit.filter))) return
    runSearch.value = visit.query
    runStatus.value = visit.status
    schedule.value = visit.filter
    void nextTick(() => {
      if (document.activeElement !== document.body || router.currentRoute.value.fullPath !== visit.path) return
      const opener = trigger(visit.request, visit.trigger)
      if (!opener) return
      opener.focus({ preventScroll: true })
      const delta = opener.getBoundingClientRect().top - visit.top
      if (delta) window.scrollBy({ top: delta, behavior: 'instant' })
    })
  }
  return { activeTab, runSearch, runStatus, schedule, remember, clearReturn, clearRuns, readRuns, restore }
}
