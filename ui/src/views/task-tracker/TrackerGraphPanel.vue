<script setup lang="ts">
import { computed, nextTick, onMounted, onUpdated, ref, useTemplateRef } from 'vue'
import { Background, Controls, MiniMap, VueFlow } from '@xyflow/vue'
import type { EdgeMouseEvent, NodeMouseEvent, Viewport, VueFlowInstance } from '@xyflow/vue'

import StatusBadge from '@/components/StatusBadge.vue'
import { UiButton, UiEmptyState, UiIcon, UiLoadingState } from '@/components/ui'
import TrackerGraphFilters from './TrackerGraphFilters.vue'
import {
  TRACKER_TICKET_NODE_HEIGHT,
  TRACKER_TICKET_NODE_WIDTH,
  type TrackerFlowModel,
} from '@/lib/task-tracker/graphModel'
import type { TrackerStatus } from '@/lib/task-tracker/types'

import TicketGraphNode from './TicketGraphNode.vue'
import type { GraphBlockFilter, TrackerGraphTicketSelection } from './viewTypes'
import { useVisibleMetricDemand } from './useVisibleMetricDemand'

import '@xyflow/vue/dist/style.css'

const TICKET_NODE_WIDTH = TRACKER_TICKET_NODE_WIDTH
const TICKET_NODE_HEIGHT = TRACKER_TICKET_NODE_HEIGHT
const READABLE_FOCUS_ZOOM = 0.82

const props = defineProps<{
  flow: TrackerFlowModel
  loading: boolean
  flowId: string
  flowRenderKey: string
  graphFitOnInit: boolean
  focusNodeIds: string[]
  primaryFocusNodeId: string | null
  currentNodeId?: string | null
  refocusKey: string
  initialViewport: Viewport | null
  activeTaskTitle: string
  activeTaskAvailable: boolean
  ticketStatLabel: string
  edgeStatLabel: string
  statusRows: Array<{ key: TrackerStatus; label: string; count: number }>
  statusFilters: TrackerStatus[]
  blockRows: Array<{ key: GraphBlockFilter; label: string; count: number }>
  blockFilters: GraphBlockFilter[]
  filtersActive: boolean
  selectionVisible: boolean
  selectionLabel: string
  selectedTicket: TrackerGraphTicketSelection | null
  selectedEdgeLabel: string | null
  selectionStats: string[]
}>()

const emit = defineEmits<{
  (e: 'applyFilters', statuses: TrackerStatus[], blocks: GraphBlockFilter[]): void
  (e: 'openTaskDetail'): void
  (e: 'nodeClick', value: NodeMouseEvent): void
  (e: 'edgeClick', value: EdgeMouseEvent): void
  (e: 'paneClick', value: MouseEvent): void
  (e: 'graphCanvasClick', value: MouseEvent): void
  (e: 'openSelectedDetail'): void
  (e: 'clearGraphFocus'): void
  (e: 'viewportChangeEnd', value: Viewport): void
  (e: 'viewportReady', value: string): void
  (e: 'metricDemand', keys: string[]): void
}>()
const root = ref<HTMLElement | null>(null)
const demand = useVisibleMetricDemand(root, '.vue-flow__node[data-id]', node => {
  const id = node.dataset.id
  return id?.startsWith('ticket:') ? id.slice(7) : undefined
}, keys => emit('metricDemand', keys))
const demanded = computed(() => new Set(demand.keys.value))
function viewportChanged(value: Viewport): void {
  demand.schedule()
  emit('viewportChangeEnd', value)
}

const DEFAULT_VIEWPORT: Viewport = { x: 48, y: 72, zoom: 0.68 }
// Share the same floor for initial and explicit Fit, including wide graphs on a phone.
const MIN_GRAPH_ZOOM = 0.01
const initialViewportValue = computed(() => props.initialViewport ?? DEFAULT_VIEWPORT)
const overview = computed(() => initialViewportValue.value.zoom < 0.65)
const selectedId = computed(() => props.selectedTicket ? `ticket:${props.selectedTicket.key}` : null)
const ticketNumber = computed(() => {
  if (!selectedId.value) return null
  const id = props.flow.nodes.find(node => node.id === selectedId.value)?.data.raw?.id
  return typeof id === 'number' ? id : null
})
// The session lists prerequisites first when present. Use the graph direction
// for the arrow so singular counts and localized labels behave identically.
const hasPrerequisite = computed(() => props.flow.edges.some(edge =>
  edge.target === selectedId.value && edge.data?.kind === 'dependency',
))

function miniMapColor(node: { id: string }): string {
  if (node.id === selectedId.value) return 'var(--accent)'
  return node.id === props.currentNodeId ? 'var(--chart-tickets)' : 'var(--faint)'
}

const flowCssVariables = {
  '--tracker-ticket-node-width': `${TICKET_NODE_WIDTH}px`,
  '--tracker-ticket-node-height': `${TICKET_NODE_HEIGHT}px`,
}
const canvas = useTemplateRef<VueFlowInstance>('canvas')
const appliedRefocusKey = ref<string | null>(null)
const viewportReady = ref(false)
const nodesReady = ref(false)
const viewportSettled = computed(
  () => viewportReady.value && (!props.refocusKey || props.refocusKey === appliedRefocusKey.value),
)
let lastViewportIntentSignature = ''
let initialViewportRenderKey = ''

// Vue Flow reads the options on Fit. Reserve the actual overlays at that point
// without refitting an operator's viewport on selection, pan or resize.
const fitViewOptions = {
  minZoom: MIN_GRAPH_ZOOM,
  get padding() {
    const gap = 12
    const space = { left: gap, top: gap, right: gap, bottom: gap }
    const frame = root.value?.querySelector('.tracker-flow-frame')
    if (!frame) return space
    const canvas = frame.getBoundingClientRect()
    const selection = frame.querySelector('.tracker-graph-selection')?.getBoundingClientRect()
    const minimap = frame.querySelector('.vue-flow__minimap')?.getBoundingClientRect()
    const controls = frame.querySelector('.vue-flow__controls')?.getBoundingClientRect()
    if (minimap?.width) space.right += canvas.right - minimap.left
    if (selection?.height) {
      // Take the smaller share of the canvas for the top-right inspector.
      // A tall inspector shares the minimap's edge on shallow canvases.
      const top = selection.bottom - canvas.top
      const right = canvas.right - selection.left
      if (right * canvas.height < top * canvas.width) space.right = Math.max(space.right, right + gap)
      else space.top += top
    }
    if (controls?.width) {
      if (controls.width > controls.height) space.bottom += canvas.bottom - controls.top
      else space.left += controls.right - canvas.left
    }
    return space
  },
}

function showCurrent() {
  const node = props.flow.nodes.find(item => item.id === props.currentNodeId)
  if (!canvas.value || !node || !nodesReady.value) return
  const center = nodeCenter(node)
  const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  emit('clearGraphFocus')
  void canvas.value.setCenter(center.x, center.y, { zoom: READABLE_FOCUS_ZOOM, duration: reduced ? 0 : 200 })
}

async function applyViewportIntent(): Promise<void> {
  await nextTick()
  const instance = canvas.value
  if (!instance || props.loading || (props.flow.nodes.length > 0 && !nodesReady.value)) return
  await applyInitialViewport(instance)
  if (instance !== canvas.value) return
  const pendingRefocusKey =
    props.refocusKey && props.refocusKey !== appliedRefocusKey.value ? props.refocusKey : ''
  if (!props.flow.nodes.length) {
    markViewportReady(pendingRefocusKey)
    return
  }
  const availableNodeIds = new Set(props.flow.nodes.map((node) => node.id))
  const focusNodeIds = props.focusNodeIds.filter((id) => availableNodeIds.has(id))
  const activeFlowNodeId = props.flow.nodes.find((node) => node.data?.active)?.id ?? null
  const primaryFocusNodeId =
    props.primaryFocusNodeId && availableNodeIds.has(props.primaryFocusNodeId)
      ? props.primaryFocusNodeId
      : (activeFlowNodeId ?? focusNodeIds[0] ?? props.flow.nodes[0]?.id ?? null)
  const shouldRefocus = Boolean(props.refocusKey) && props.refocusKey !== appliedRefocusKey.value
  if (props.graphFitOnInit && (shouldRefocus || (!props.initialViewport && !viewportReady.value))) {
    // Vue Flow 2 treats numeric padding as pixels. Preserve the former
    // per-side margins of (1 - 1 / (1 + padding)) / 2.
    await instance.fitView({ padding: props.flow.nodes.length <= 12 ? '3.7%' : '6.9%', minZoom: MIN_GRAPH_ZOOM, maxZoom: 0.9, duration: 0 })
    if (instance === canvas.value) markViewportReady(pendingRefocusKey)
    return
  }
  if (shouldRefocus && primaryFocusNodeId) {
    const primaryNode = props.flow.nodes.find((node) => node.id === primaryFocusNodeId)
    const refocusKey = props.refocusKey
    appliedRefocusKey.value = refocusKey
    if (primaryNode) {
      const center = nodeCenter(primaryNode)
      await instance.setCenter(center.x, center.y, {
        zoom: READABLE_FOCUS_ZOOM,
        duration: viewportReady.value ? 200 : 0,
      })
      if (instance === canvas.value) markViewportReady(refocusKey)
      return
    }
  }
  markViewportReady(pendingRefocusKey)
}

async function applyInitialViewport(instance: VueFlowInstance): Promise<void> {
  if (!props.initialViewport || initialViewportRenderKey === props.flowRenderKey) return
  initialViewportRenderKey = props.flowRenderKey
  await instance.setViewport(props.initialViewport, { duration: 0 })
}

function markViewportReady(refocusKey = ''): void {
  if (refocusKey) appliedRefocusKey.value = refocusKey
  viewportReady.value = true
  emit('viewportReady', refocusKey)
}

function nodeCenter(node: TrackerFlowModel['nodes'][number]): { x: number; y: number } {
  return {
    x: node.position.x + nodeWidth(node) / 2,
    y: node.position.y + nodeHeight(node) / 2,
  }
}

function nodeWidth(node: TrackerFlowModel['nodes'][number]): number {
  return numericStyleValue(styleValue(node, 'width')) ?? TICKET_NODE_WIDTH
}

function nodeHeight(node: TrackerFlowModel['nodes'][number]): number {
  return numericStyleValue(styleValue(node, 'height')) ?? TICKET_NODE_HEIGHT
}

function styleValue(node: TrackerFlowModel['nodes'][number], key: 'width' | 'height'): unknown {
  return typeof node.style === 'function' ? null : node.style?.[key]
}

function numericStyleValue(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value !== 'string') return null
  const parsed = Number.parseFloat(value)
  return Number.isFinite(parsed) ? parsed : null
}

async function onNodesInitialized(): Promise<void> {
  nodesReady.value = true
  viewportReady.value = false
  await applyViewportIntent()
}

function onCanvasMount(): void {
  nodesReady.value = false
  initialViewportRenderKey = ''
}

function onCanvasClick(event: MouseEvent): void {
  if (event.target instanceof Element && event.target.closest('.tracker-graph-selection')) return
  emit('graphCanvasClick', event)
}

function onGraphKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Enter' && event.key !== ' ') return
  const target = event.target
  if (!(target instanceof Element) || !target.matches('.vue-flow__node, .vue-flow__edge')) return
  event.preventDefault()
  event.stopPropagation()
  // Selection belongs to the tracker. Vue Flow's keyboard changes do not
  // emit its click events, and SVG edge groups have no click() method.
  target.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }))
}

onUpdated(() => {
  const signature = [props.flowRenderKey, props.refocusKey, props.flow.nodes.length].join(':')
  if (signature !== lastViewportIntentSignature) {
    lastViewportIntentSignature = signature
    if (props.refocusKey && props.refocusKey !== appliedRefocusKey.value) {
      viewportReady.value = false
    }
    void applyViewportIntent()
  }
})

onMounted(() => {
  void applyViewportIntent()
})
</script>

<template>
  <section
    ref="root"
    class="tracker-flow-shell"
    aria-label="Task dependency graph"
  >
    <div class="tracker-flow-shell__controls">
      <div class="tracker-flow-shell__stats">
        <span>{{ ticketStatLabel }}</span>
        <span>{{ edgeStatLabel }}</span>
      </div>
      <TrackerGraphFilters
        :key="activeTaskTitle"
        :status-rows="statusRows"
        :status-filters="statusFilters"
        :block-rows="blockRows"
        :block-filters="blockFilters"
        @apply="(statuses, blocks) => emit('applyFilters', statuses, blocks)"
      />
      <UiButton
        v-if="filtersActive"
        variant="link"
        size="sm"
        aria-label="Clear graph filters"
        @click="emit('applyFilters', [], [])"
      >
        Clear
      </UiButton>
      <UiButton
        v-if="currentNodeId"
        class="tracker-flow-shell__current"
        icon-left="arrow-up-right"
        title="Focus current ticket"
        size="sm"
        :disabled="loading"
        @click="showCurrent"
      >
        Current
      </UiButton>
    </div>

    <div
      v-if="loading"
      class="tracker-flow-loading"
    >
      <UiLoadingState
        label="Loading selected graph…"
        class="w-full"
        shape="summary"
      />
    </div>

    <div
      v-else
      class="tracker-flow-frame"
      :class="{ 'tracker-flow-frame--settled': viewportSettled }"
      @click.capture="onCanvasClick"
      @keydown.capture="onGraphKeydown"
    >
      <VueFlow
        :id="flowId"
        ref="canvas"
        :key="flowRenderKey"
        class="tracker-flow"
        :class="{ 'tracker-flow--settled': viewportSettled, 'tracker-flow--overview': overview }"
        :style="flowCssVariables"
        :nodes="flow.nodes"
        :edges="flow.edges"
        :default-viewport="initialViewportValue"
        attribution-position="bottom-left"
        :fit-view="false"
        :min-zoom="MIN_GRAPH_ZOOM"
        :max-zoom="1.5"
        :nodes-draggable="false"
        :nodes-connectable="false"
        :elements-selectable="false"
        :edges-reconnectable="false"
        :elevate-edges-on-select="false"
        :delete-key-code="null"
        pan-on-scroll
        @vue:before-mount="onCanvasMount"
        @nodes-initialized="onNodesInitialized"
        @viewport-change-end="viewportChanged"
        @node-click="$emit('nodeClick', $event)"
        @edge-click="$emit('edgeClick', $event)"
        @pane-click="$emit('paneClick', $event)"
      >
        <template #node-tracker-ticket="nodeProps">
          <TicketGraphNode
            :data="nodeProps.data"
            :metrics-visible="demanded.has(nodeProps.data.itemKey)"
          />
        </template>
        <Background
          :gap="overview ? 36 : 22"
          :size="overview ? 3 : 1.8"
          color="color-mix(in srgb, var(--faint) 36%, transparent)"
        />
        <MiniMap
          pannable
          zoomable
          :width="184"
          :height="108"
          :node-border-radius="36"
          :node-color="miniMapColor"
          mask-stroke-color="var(--line-strong)"
        />
        <Controls
          :show-interactive="false"
          :fit-view-options="fitViewOptions"
        />
        <UiEmptyState
          v-if="!flow.nodes.length"
          class="pointer-events-none absolute inset-0 flex items-center justify-center"
          :title="filtersActive ? 'No tickets match these filters' : 'No tickets yet'"
          :description="filtersActive ? 'Clear the graph filters to see all tickets.' : 'Tickets and dependencies will appear as work is planned.'"
        />
        <div
          v-if="selectionVisible"
          class="tracker-graph-selection nowheel nopan"
          role="group"
          :aria-label="selectionLabel"
          @pointerdown.stop
          @mousedown.stop
        >
          <div class="tracker-graph-selection__identity">
            <span>{{ selectionLabel }}<span
              v-if="ticketNumber !== null"
              class="font-mono"
            > #{{ ticketNumber }}</span></span>
            <StatusBadge
              v-if="selectedTicket"
              domain="tracker"
              :status="selectedTicket.status"
            />
          </div>
          <div class="tracker-graph-selection__actions">
            <UiButton
              v-if="selectedTicket"
              variant="primary"
              size="sm"
              @click.stop="$emit('openSelectedDetail')"
            >
              Details
            </UiButton>
            <UiButton
              variant="ghost"
              size="sm"
              @click.stop="$emit('clearGraphFocus')"
            >
              Clear
            </UiButton>
          </div>
          <h2 class="tracker-graph-selection__title">
            {{ selectedTicket?.title ?? 'Dependency context' }}
          </h2>
          <div class="tracker-graph-selection__meta">
            <span
              v-if="selectedTicket"
              class="font-mono"
            >{{ selectedTicket.key }}</span>
            <span v-if="selectedEdgeLabel">{{ selectedEdgeLabel }}</span>
            <span
              v-for="(stat, index) in selectionStats"
              :key="stat"
              class="tracker-graph-selection__stat"
            >
              <UiIcon
                name="arrow-right"
                :class="index === 0 && hasPrerequisite ? 'is-upstream' : 'is-downstream'"
              />
              {{ stat }}
            </span>
            <span v-if="selectedTicket?.assignee">Owner {{ selectedTicket.assignee }}</span>
            <span v-if="selectedTicket?.run_plan_id">Run {{ selectedTicket.run_plan_id }}</span>
          </div>
        </div>
      </VueFlow>
    </div>
  </section>
</template>

<style scoped>
.tracker-flow-shell {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 245px;
  overflow: hidden;
  border-radius: var(--radius);
  background: var(--panel);
  isolation: isolate;
  container-type: inline-size;
}

.tracker-flow-shell__controls {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 8px;
  align-items: center;
  padding: 4px var(--inset) 12px;
  color: var(--muted);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}
.tracker-flow-shell__controls :deep(.ui-button) {
  font-size: 13px;
  min-height: 32px;
  padding-inline: 12px;
}
.tracker-flow-shell__controls :deep(.ui-button:not([data-variant="link"])) {
  color: var(--text);
}
.tracker-flow-shell__stats {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 10px;
  margin-inline-end: auto;
  align-items: center;
}
.tracker-flow-shell__stats > span + span {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}
.tracker-flow-shell__stats > span + span::before {
  content: '';
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: var(--faint);
}

.tracker-graph-selection {
  position: absolute;
  inset: 12px 12px auto auto;
  z-index: 8;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 4px 12px;
  width: fit-content;
  max-width: min(640px, calc(100% - 24px));
  max-height: min(46%, calc(100% - 72px));
  padding: 8px 12px 12px 16px;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-md);
  background: var(--panel);
  overflow: auto;
  overflow-wrap: anywhere;
  overscroll-behavior: contain;
  pointer-events: auto;
}
.tracker-graph-selection__identity,
.tracker-graph-selection__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.45;
  font-variant-numeric: tabular-nums;
}
.tracker-graph-selection__identity { font-weight: var(--fw-medium); }
.tracker-graph-selection__actions { display: flex; align-items: center; gap: 4px; }
.tracker-graph-selection__actions .ui-button { padding-inline: 12px; }
.tracker-graph-selection__title {
  grid-column: 1 / -1;
  min-width: 0;
  font-size: 16px;
  line-height: 1.32;
  font-weight: 590;
  letter-spacing: var(--tracking-tight);
  text-wrap: pretty;
}
.tracker-graph-selection__meta { grid-column: 1 / -1; gap: 4px 14px; }
.tracker-graph-selection__stat { display: inline-flex; align-items: center; gap: 4px; }
.tracker-graph-selection__stat svg { width: 14px; height: 14px; stroke-width: 2; }
.tracker-graph-selection__stat .is-upstream { color: var(--amber); transform: rotate(180deg); }
.tracker-graph-selection__stat .is-downstream { color: var(--green); }

.tracker-flow-frame {
  container: graph / size;
  position: relative;
  flex: 1 1 0;
  width: 100%;
  /* The parent owns the minimum height. Keep bottom controls inside it. */
  min-height: 0;
  min-width: 0;
  opacity: 0;
  pointer-events: none;
}

.tracker-flow-loading {
  display: flex;
  flex: 1 1 auto;
  min-height: 0;
  align-items: center;
}

.tracker-flow-frame--settled {
  opacity: 1;
  pointer-events: auto;
}

.tracker-flow {
  position: relative;
  width: 100%;
  height: 100%;
  --xy-background-color: color-mix(in srgb, var(--bg) 68%, var(--panel));
  --xy-attribution-background-color: var(--panel);
}
.tracker-flow-loading,
.tracker-flow-frame {
  border: 1px solid var(--line);
  border-radius: 0 0 var(--radius) var(--radius);
  overflow: hidden;
  background: var(--bg);
}
.tracker-flow :deep(.vue-flow__edge),
.tracker-flow :deep(.vue-flow__node[data-id^="ticket:"]) { cursor: pointer; }
.tracker-flow :deep(.vue-flow__node) { border-radius: var(--radius-md); }
.tracker-flow :deep(.vue-flow__node:focus-visible) {
  outline: 3px solid var(--focus);
  outline-offset: 5px;
}
.tracker-flow--overview {
  --ticket-title-size: 20px;
  --ticket-title-weight: 640;
  --ticket-label-size: 14px;
  --ticket-border: 2px;
  --ticket-selection: 4px;
}

/* Keep the two directional paths distinct without changing the layout or hit regions. */
.tracker-flow :deep(.tracker-node-muted .ticket-graph-node) {
  --ticket-outline: var(--line-strong);
  background: var(--bg);
  color: var(--muted);
}
.tracker-flow :deep(.tracker-node-muted .ticket-graph-node__title) { color: var(--muted); }
.tracker-flow :deep(.tracker-node-upstream) { --ticket-relation: var(--amber); }
.tracker-flow :deep(.tracker-node-downstream) { --ticket-relation: var(--green); }
.tracker-flow :deep(.tracker-node-upstream .ticket-graph-node),
.tracker-flow :deep(.tracker-node-downstream .ticket-graph-node) {
  --ticket-outline: color-mix(in srgb, var(--ticket-relation) 72%, var(--line));
}
.tracker-flow :deep(.tracker-node-selected .ticket-graph-node) {
  --ticket-relation: var(--focus);
  outline: var(--ticket-selection, 3px) solid var(--focus);
  outline-offset: 2px;
  background: var(--panel);
}

.tracker-flow :deep(.vue-flow__edge-path) {
  vector-effect: non-scaling-stroke;
}
.tracker-flow :deep(.tracker-edge-muted) {
  --color-border-strong: var(--text);
}
.tracker-flow :deep(.tracker-edge-active) {
  --color-accent-primary: var(--focus);
}
/* Vue Flow applies the graph projection's default strokes inline. */
.tracker-flow :deep(.tracker-edge-highlighted .vue-flow__edge-path) {
  stroke-width: 1.65px !important;
}
.tracker-flow :deep(.tracker-edge-active .vue-flow__edge-path),
.tracker-flow :deep(.vue-flow__edge:is(:hover, :focus-visible) .vue-flow__edge-path) {
  stroke-width: 2.25px !important;
  stroke: var(--focus) !important;
  opacity: 1 !important;
}

.tracker-flow :deep(.vue-flow__controls) {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  margin-bottom: 44px;
  padding: 4px;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-full);
  background: var(--panel);
  box-shadow: none;
}
.tracker-flow :deep(.vue-flow__controls-button) {
  box-sizing: border-box;
  width: 36px;
  height: 36px;
  padding: 10px;
  border: 0;
  border-radius: var(--radius-full);
  background: transparent;
  color: var(--text);
  transition: background-color var(--duration-fast);
}
.tracker-flow :deep(.vue-flow__controls-button svg) {
  max-width: 14px;
  max-height: 14px;
  fill: currentColor;
}
.tracker-flow :deep(.vue-flow__controls-button:enabled:hover) { background: var(--hover); }
.tracker-flow :deep(.vue-flow__controls-button:focus-visible) {
  outline: 2px solid var(--focus);
  outline-offset: 0;
}
.tracker-flow :deep(.vue-flow__controls-button:disabled) {
  color: var(--color-fg-disabled);
  cursor: not-allowed;
}
.tracker-flow :deep(.vue-flow__attribution) {
  margin: 10px;
  padding: 0;
  border-radius: var(--radius-sm);
}
.tracker-flow :deep(.vue-flow__attribution a) {
  display: block;
  padding-inline: 6px;
  color: var(--muted);
  font-size: 11px;
  line-height: 24px;
}
.tracker-flow :deep(.vue-flow__attribution a:is(:hover, :focus-visible)) {
  color: var(--text);
  text-decoration: underline;
}
.tracker-flow :deep(.vue-flow__minimap) {
  overflow: hidden;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-md);
  background: var(--panel);
}
.tracker-flow :deep(.vue-flow__minimap-mask) {
  fill: color-mix(in srgb, var(--line-strong) 54%, transparent);
}
@media (max-width: 1399px) {
  .tracker-flow :deep(.vue-flow__minimap) { display: none; }
}
@media (max-width: 940px) {
  /* Keep an upper selection, a centered ticket at Current zoom, and the
     bottom controls available together on short, narrow screens. */
  .tracker-flow-shell { flex-basis: clamp(600px, 100dvh - 250px, 850px); }
}
@media (max-width: 400px) {
  .tracker-flow-shell { flex-basis: max(660px, 100dvh - 180px); }
}
@media (max-width: 720px), (max-height: 685px) {
  .tracker-flow :deep(.vue-flow__controls) { flex-direction: row; margin: 10px; }
  .tracker-flow :deep(.vue-flow__attribution) { margin: 0 0 21px 140px; }
  .tracker-graph-selection { inset: 8px 8px auto auto; padding: 6px 10px 8px 12px; gap: 3px 8px; }
  .tracker-graph-selection__title { font-size: 15px; }
}
@media (min-width: 941px) and (max-height: 750px) {
  .tracker-flow-shell__controls { padding-block: 0 8px; }
}
/* Keep a centered ticket clear at Current zoom. This uses the canvas after
   the actual task title, usage and controls have taken their space. */
@container graph (min-width: 650px) and (max-height: 466px) {
  .tracker-graph-selection {
    inset: 8px 8px auto auto;
    display: flex;
    flex-direction: column;
    align-items: stretch;
    width: min(272px, calc(50% - 154px));
    max-height: calc(100% - 16px);
    padding: 10px 12px;
    gap: 6px;
  }
  .tracker-graph-selection__title { font-size: 15px; }
  .tracker-graph-selection__identity,
  .tracker-graph-selection__meta { gap: 2px 10px; line-height: 1.35; }
  .tracker-graph-selection__actions {
    order: 1;
    position: sticky;
    bottom: 0;
    background: var(--panel);
  }
  @container graph (max-width: 800px) {
    .tracker-graph-selection { padding-inline: 10px; gap: 5px; }
  }
  @media (min-width: 1400px) {
    .tracker-graph-selection { max-height: calc(100% - 148px); }
  }
}
@container (max-width: 600px) {
  .tracker-flow-shell__controls { gap: 6px; padding-block: 0 10px; justify-content: space-between; }
  .tracker-flow-shell__controls :deep(.ui-button) { min-height: 36px; padding-inline: 10px; }
  .tracker-flow-shell__stats { width: 100%; font-size: 12px; }
  .tracker-graph-selection { inset-inline: 8px; width: auto; max-width: none; }
  .tracker-graph-selection__identity { gap: 4px; }
  .tracker-graph-selection__meta { gap: 2px 10px; }
  .tracker-graph-selection__actions { gap: 0; }
  .tracker-graph-selection__actions .ui-button { padding-inline: 9px; }
}
</style>
