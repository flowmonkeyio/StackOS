<script setup lang="ts">
import { computed } from 'vue'
import { Handle, Position } from '@xyflow/vue'
import { UiBadge } from '@/components/ui'
import AgentUsageSummary from '@/components/domain/AgentUsageSummary.vue'
import ActiveExecutionLine from '@/components/domain/ActiveExecutionLine.vue'
import { executionStatus } from '@/lib/task-tracker/execution'
import type { TrackerVueNodeData } from '@/lib/task-tracker/graphModel'
import { isTerminalTrackerStatus } from '@/lib/task-tracker/status'

const props = withDefaults(defineProps<{ data: TrackerVueNodeData; metricsVisible?: boolean }>(), { metricsVisible: true })
const isBlocked = computed(() => !isTerminalTrackerStatus(props.data.status) && (props.data.blockedBy?.length ?? 0) > 0)
const state = computed(() => executionStatus(props.data.status, props.data.activeExecution, props.data.deliveryStopped
  ? { status: 'stopped', ticketKey: props.data.itemKey, reason: props.data.deliveryStopReason ?? null } : null))
const blocker = computed(() => `Blocked by: ${props.data.blockedBy?.join(', ')}`)
</script>

<template>
  <div
    class="ticket-graph-node"
    :style="{ '--ticket-status-color': `var(--color-${isBlocked ? 'warning' : state.tone}-default)` }"
    :class="[
      `ticket-graph-node--status-${data.status}`,
      { 'ticket-graph-node--blocked': isBlocked, 'ticket-graph-node--active': !!data.activeExecution, 'ticket-graph-node--recent': data.recentlyUpdated, 'ticket-graph-node--automated': data.taskAutomated },
    ]"
  >
    <Handle
      id="in"
      aria-hidden="true"
      type="target"
      :position="Position.Left"
      :is-connectable="false"
      class="ticket-graph-node__handle"
    />
    <Handle
      id="out"
      aria-hidden="true"
      type="source"
      :position="Position.Right"
      :is-connectable="false"
      class="ticket-graph-node__handle"
    />
    <div class="ticket-graph-node__top">
      <span
        class="ticket-graph-node__key"
        :title="data.itemKey"
      >{{ typeof data.raw.id === 'number' ? `#${data.raw.id}` : data.itemKey }}</span>
      <UiBadge
        tone="info"
        variant="subtle"
      >
        {{ data.priorityKey.toUpperCase() }}
      </UiBadge>
      <UiBadge
        class="ticket-graph-node__floating-state"
        :tone="state.tone"
        :dot="true"
        variant="subtle"
        :title="data.deliveryStopped ? data.deliveryStopReason ?? undefined : data.recentlyUpdated ? 'Updated' : undefined"
      >
        {{ state.label }}
      </UiBadge>
    </div>
    <p
      class="ticket-graph-node__title"
      :title="data.label"
    >
      {{ data.label }}
    </p>
    <p
      class="ticket-graph-node__subtitle"
      :title="data.deliveryStopped ? data.deliveryStopReason ?? undefined : data.subtitle"
    >
      {{ data.deliveryStopped ? data.deliveryStopReason : data.subtitle }}
    </p>
    <AgentUsageSummary
      v-if="data.taskAutomated && metricsVisible !== false"
      class="ticket-graph-node__usage"
      :metrics="data.agentStats"
      :active="!!data.activeExecution"
      compact
      title="Own ticket usage"
    />
    <div class="ticket-graph-node__footer">
      <ActiveExecutionLine
        :metrics-active="metricsVisible"
        :item="data.lifecycle"
        :execution="data.activeExecution"
        :last-execution="data.taskAutomated ? data.agentStats?.last_execution : null"
        :owner="data.owner"
        class="ticket-graph-node__execution"
        focusable
      />
    </div>
    <p
      v-if="isBlocked"
      class="ticket-graph-node__blocked"
      :title="blocker"
      tabindex="0"
    >
      {{ blocker }}
    </p>
  </div>
</template>

<style scoped>
.ticket-graph-node {
  position: relative;
  box-sizing: border-box;
  width: var(--tracker-ticket-node-width, 328px);
  height: var(--tracker-ticket-node-height, 224px);
  padding: 14px 16px 56px;
  --ticket-outline: color-mix(in srgb, var(--ticket-relation, var(--ticket-status-color)) 36%, var(--line-strong));
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--ticket-relation, var(--panel)) 6%, var(--panel));
  box-shadow: inset 0 0 0 var(--ticket-border, 1px) var(--ticket-outline);
}
.ticket-graph-node--active { --ticket-outline: var(--blue); }
.ticket-graph-node:hover { --ticket-outline: var(--faint); }
.ticket-graph-node__top {
  display: flex;
  height: 24px;
  min-width: 0;
  align-items: center;
  gap: 8px;
}
.ticket-graph-node__key {
  min-width: 0;
  max-width: 100px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: var(--ticket-label-size, 13px);
  font-variant-numeric: tabular-nums;
}
.ticket-graph-node__top .ui-badge { font-size: var(--ticket-label-size, 12px); }
.ticket-graph-node__floating-state { flex: none; margin-left: auto; }
.ticket-graph-node__handle {
  z-index: 2;
  width: 10px;
  height: 10px;
  border: 2px solid var(--ticket-relation, var(--faint));
  background: var(--panel);
}
.ticket-graph-node__title {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
  overflow: hidden;
  overflow-wrap: anywhere;
  margin-top: 12px;
  color: var(--text);
  font-size: var(--ticket-title-size, 18px);
  letter-spacing: -.022em;
  font-weight: var(--ticket-title-weight, 590);
  line-height: 1.2;
}
.ticket-graph-node__subtitle {
  margin-top: 6px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--muted);
  font-size: var(--ticket-label-size, 13px);
  line-height: 19px;
}
/* The automated footprint stays stable while offscreen metrics are retired. */
.ticket-graph-node--automated .ticket-graph-node__title {
  -webkit-line-clamp: 2;
  height: 42px;
  line-height: 21px;
  margin-top: 6px;
}
.ticket-graph-node--automated .ticket-graph-node__subtitle { margin-top: 1px; }
.ticket-graph-node__usage { margin-top: 4px; }
.ticket-graph-node__footer {
  position: absolute;
  inset: auto 0 0;
  height: 56px;
  display: flex;
  align-items: center;
  border-top: 1px solid var(--line);
  padding: 0 16px;
}
.ticket-graph-node__execution { width: 100%; }
.ticket-graph-node__blocked {
  position: absolute;
  bottom: -11px;
  left: 20px;
  right: 20px;
  z-index: 4;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  width: fit-content;
  max-width: calc(100% - 40px);
  margin: 0 auto;
  padding: 3px 9px;
  border: 1px solid var(--color-warning-border);
  border-radius: var(--radius-full);
  background: var(--amber-bg);
  color: var(--amber);
  font-size: var(--ticket-label-size, 12px);
  line-height: 16px;
}
.ticket-graph-node__blocked:focus-visible { outline: 2px solid var(--focus); outline-offset: 2px; }
</style>
