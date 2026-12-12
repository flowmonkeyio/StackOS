<script setup lang="ts">
import { computed, nextTick, onMounted, onUpdated, ref, useTemplateRef } from 'vue'
import { Background, Controls, MiniMap, VueFlow } from '@xyflow/vue'
import type { EdgeMouseEvent, NodeMouseEvent, Viewport, VueFlowInstance } from '@xyflow/vue'

import StatusBadge from '@/components/StatusBadge.vue'
import { UiBadge, UiButton, UiEmptyState, UiLoadingState } from '@/components/ui'
import { resolveStatus, type Tone } from '@/design/status'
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
  (e: 'toggleStatus', value: TrackerStatus): void
  (e: 'toggleBlock', value: GraphBlockFilter): void
  (e: 'clearFilters'): void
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
const initialViewportValue = computed(() => props.initialViewport ?? DEFAULT_VIEWPORT)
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

const BLOCK_TONES: Record<GraphBlockFilter, Tone> = {
  blocked: 'danger',
  open: 'success',
}

function statusTone(status: TrackerStatus): Tone {
  return resolveStatus('tracker', status).tone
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
    await instance.fitView({ padding: props.flow.nodes.length <= 12 ? '3.7%' : '6.9%', minZoom: 0.16, maxZoom: 0.9, duration: 0 })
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
    class="tracker-flow-shell rounded-lg border border-default bg-bg-surface shadow-xs"
    aria-label="Task dependency graph"
  >
    <div
      class="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-subtle bg-bg-surface px-4 py-2"
    >
      <div class="flex flex-wrap items-center gap-1.5">
        <span class="t-overline text-fg-subtle">Status</span>
        <UiBadge
          v-for="item in statusRows"
          :key="item.key"
          interactive
          :tone="statusTone(item.key)"
          :variant="statusFilters.includes(item.key) ? 'solid' : 'subtle'"
          :aria-pressed="statusFilters.includes(item.key)"
          @click="$emit('toggleStatus', item.key)"
        >
          {{ item.label }}
          <template #iconRight>
            <span class="tabular-nums">{{ item.count }}</span>
          </template>
        </UiBadge>
      </div>
      <div class="flex flex-wrap items-center gap-1.5">
        <span class="t-overline text-fg-subtle">Block</span>
        <UiBadge
          v-for="item in blockRows"
          :key="item.key"
          interactive
          :tone="BLOCK_TONES[item.key]"
          :variant="blockFilters.includes(item.key) ? 'solid' : 'subtle'"
          :aria-pressed="blockFilters.includes(item.key)"
          @click="$emit('toggleBlock', item.key)"
        >
          {{ item.label }}
          <template #iconRight>
            <span class="tabular-nums">{{ item.count }}</span>
          </template>
        </UiBadge>
      </div>
      <div class="ml-auto flex items-center">
        <UiButton
          v-if="filtersActive"
          variant="ghost"
          size="sm"
          @click="$emit('clearFilters')"
        >
          Clear graph filters
        </UiButton>
      </div>
    </div>

    <div
      v-if="loading"
      class="tracker-flow-loading"
    >
      <UiLoadingState label="Loading selected graph…" />
    </div>

    <div
      v-else
      class="tracker-flow-frame"
      :class="{ 'tracker-flow-frame--settled': viewportSettled }"
      @click.capture="$emit('graphCanvasClick', $event)"
      @keydown.capture="onGraphKeydown"
    >
      <VueFlow
        :id="flowId"
        ref="canvas"
        :key="flowRenderKey"
        class="tracker-flow"
        :class="{ 'tracker-flow--settled': viewportSettled }"
        :style="flowCssVariables"
        :nodes="flow.nodes"
        :edges="flow.edges"
        :default-viewport="initialViewportValue"
        :fit-view="false"
        :min-zoom="0.12"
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
        <Background color="var(--color-border-subtle)" />
        <MiniMap
          pannable
          zoomable
        />
        <Controls :show-interactive="false" />
        <UiEmptyState
          v-if="!flow.nodes.length"
          class="pointer-events-none absolute inset-0 flex items-center justify-center"
          :title="filtersActive ? 'No tickets match these filters' : 'No tickets yet'"
          :description="filtersActive ? 'Clear the graph filters to see all tickets.' : 'Tickets and dependencies will appear as work is planned.'"
        />
        <div
          v-if="selectionVisible"
          class="tracker-graph-selection"
          @pointerdown.stop
          @mousedown.stop
        >
          <div class="grid min-w-0 gap-1">
            <div class="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
              <p class="t-overline text-fg-subtle">
                {{ selectionLabel }}
              </p>
              <StatusBadge
                v-if="selectedTicket"
                domain="tracker"
                :status="selectedTicket.status"
              />
            </div>
            <p class="truncate text-sm font-medium text-fg-strong">
              {{ selectedTicket?.title ?? 'Dependency context' }}
            </p>
            <p class="tracker-graph-selection__meta text-2xs text-fg-muted">
              <span
                v-if="selectedTicket"
                class="font-mono"
              >{{ selectedTicket.key }}</span>
              <span v-if="selectedEdgeLabel">{{ selectedEdgeLabel }}</span>
              <span
                v-for="stat in selectionStats"
                :key="stat"
              >{{ stat }}</span>
              <span v-if="selectedTicket?.assignee">Owner {{ selectedTicket.assignee }}</span>
              <span v-if="selectedTicket?.run_plan_id">Run {{ selectedTicket.run_plan_id }}</span>
            </p>
          </div>
          <div class="tracker-graph-selection__actions flex flex-none items-center gap-1.5">
            <UiButton
              v-if="selectedTicket"
              variant="secondary"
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
  min-height: 560px;
  overflow: hidden;
}

.tracker-flow-shell__stats {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  column-gap: 8px;
  row-gap: 2px;
}

.tracker-flow-shell__stats > span + span::before {
  content: '·';
  margin-right: 8px;
  color: var(--color-fg-subtle);
}

.tracker-graph-selection {
  position: absolute;
  top: 12px;
  right: 12px;
  z-index: 8;
  display: flex;
  align-items: center;
  justify-content: space-between;
  max-width: min(520px, calc(100% - 24px));
  gap: 12px;
  border: 1px solid var(--color-border-default);
  border-radius: var(--radius-lg);
  background: var(--color-bg-surface);
  box-shadow: var(--shadow-md);
  padding: 8px 10px;
  pointer-events: auto;
}

.tracker-graph-selection__meta {
  display: flex;
  flex-wrap: wrap;
  column-gap: 8px;
  row-gap: 2px;
}

.tracker-flow-frame {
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
  min-height: 520px;
  align-items: center;
  background: var(--color-bg-surface-alt);
}

.tracker-flow-frame--settled {
  opacity: 1;
  pointer-events: auto;
}

.tracker-flow {
  position: relative;
  width: 100%;
  height: 100%;
  background: var(--color-bg-surface-alt);
}

.tracker-flow :deep(.vue-flow__edges) {
  z-index: 1;
}

.tracker-flow :deep(.vue-flow__nodes) {
  z-index: 20 !important;
}

.tracker-flow :deep(.vue-flow__node) {
  border-radius: var(--radius-md);
}

.tracker-flow :deep(.vue-flow__node[data-id^="ticket:"]),
.tracker-flow :deep(.vue-flow__edge) {
  cursor: pointer;
}

.tracker-flow :deep(.vue-flow__edge:focus-visible .vue-flow__edge-path) {
  stroke: var(--color-border-focus);
  stroke-width: 2;
}

.tracker-flow :deep(.vue-flow__node.selected),
.tracker-flow :deep(.vue-flow__node:focus) {
  outline: none;
  border-radius: var(--radius-md);
  box-shadow: none;
}

.tracker-flow :deep(.vue-flow__node:focus-visible) {
  outline: 2px solid var(--color-border-focus);
  outline-offset: 2px;
}

/* Zoom controls — small icon buttons on the surface material. */
.tracker-flow :deep(.vue-flow__controls) {
  display: flex;
  flex-direction: column;
  gap: 4px;
  box-shadow: none;
}

.tracker-flow :deep(.vue-flow__controls-button) {
  box-sizing: border-box;
  width: 26px;
  height: 26px;
  padding: 5px;
  border: 1px solid var(--color-border-default);
  border-radius: var(--radius-sm);
  background: var(--color-bg-surface);
  box-shadow: var(--shadow-xs);
  color: var(--color-fg-muted);
}

.tracker-flow :deep(.vue-flow__controls-button svg) {
  fill: currentColor;
}

.tracker-flow :deep(.vue-flow__controls-button:hover) {
  border-color: var(--color-border-strong);
  background: var(--color-bg-surface-alt);
  color: var(--color-fg-default);
}

/* Minimap — surface material with sunken viewport mask. */
.tracker-flow :deep(.vue-flow__minimap) {
  overflow: hidden;
  border: 1px solid var(--color-border-default);
  border-radius: var(--radius-md);
  background-color: var(--color-bg-surface);
  box-shadow: var(--shadow-xs);
}

.tracker-flow :deep(.vue-flow__minimap-mask) {
  fill: color-mix(in srgb, var(--color-bg-sunken) 72%, transparent);
}

.tracker-flow :deep(.vue-flow__minimap-node) {
  fill: var(--color-border-strong);
  stroke: none;
}

:deep(.tracker-node-highlighted .ticket-graph-node) {
  border-color: var(--color-border-strong);
  box-shadow: 0 0 0 1px color-mix(in srgb, var(--color-border-strong) 18%, transparent);
}

:deep(.tracker-node-upstream .ticket-graph-node) {
  border-color: color-mix(in srgb, var(--color-warning-default) 58%, var(--color-border-subtle));
  background: color-mix(in srgb, var(--color-warning-default) 6%, var(--color-bg-surface));
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--color-warning-default) 18%, transparent);
}

:deep(.tracker-node-downstream .ticket-graph-node) {
  border-color: color-mix(in srgb, var(--color-success-default) 52%, var(--color-border-subtle));
  background: color-mix(in srgb, var(--color-success-default) 6%, var(--color-bg-surface));
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--color-success-default) 16%, transparent);
}

:deep(.tracker-node-selected .ticket-graph-node) {
  animation: none;
  border-color: var(--color-accent-primary);
  border-radius: var(--radius-md);
  background: var(--color-bg-surface);
  box-shadow:
    0 0 0 2px color-mix(in srgb, var(--color-accent-primary) 22%, transparent),
    var(--shadow-md);
}

:deep(.tracker-node-muted) {
  opacity: 0.46;
}

:deep(.tracker-edge-dependency .vue-flow__edge-path) {
  stroke: color-mix(in srgb, var(--color-border-strong) 70%, var(--color-bg-surface));
  stroke-width: 1.2;
}

:deep(.tracker-edge-highlighted .vue-flow__edge-path) {
  stroke: var(--color-border-strong);
  stroke-width: 1.2;
}

:deep(.tracker-edge-upstream .vue-flow__edge-path) {
  stroke: color-mix(in srgb, var(--color-warning-default) 76%, var(--color-fg-muted));
  stroke-width: 1.2;
}

:deep(.tracker-edge-downstream .vue-flow__edge-path) {
  stroke: color-mix(in srgb, var(--color-success-default) 72%, var(--color-fg-muted));
  stroke-width: 1.2;
}

:deep(.tracker-edge-muted .vue-flow__edge-path) {
  opacity: 0.2;
}

:deep(.tracker-edge-active .vue-flow__edge-path),
:deep(.tracker-edge-active.selected .vue-flow__edge-path) {
  stroke: var(--color-accent-primary);
  stroke-width: 1.2;
}

@media (max-width: 720px) {
  .tracker-graph-selection {
    top: 10px;
    right: 10px;
    left: 10px;
    max-width: none;
  }

  .tracker-graph-selection__actions {
    justify-content: flex-end;
  }
}
@media (max-width: 1399px) {
  .tracker-flow :deep(.vue-flow__minimap) {
    display: none;
  }
}
</style>
