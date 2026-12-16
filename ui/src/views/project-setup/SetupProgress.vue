<script setup lang="ts">
import { computed } from 'vue'
import type { SetupRow } from './viewModel'

const props = defineProps<{ rows: SetupRow[]; status: string }>()
const verified = computed(() => props.rows.filter(row => row.meter === 'ready').length)
const legend = computed(() => ['update', 'active', 'pending'].flatMap(kind => {
  const rows = props.rows.filter(row => row.meter === kind)
  const count = rows.length
  if (!count) return []
  const label = kind === 'update' ? count === 1 ? 'update available' : 'updates available'
    : kind === 'active' ? props.status === 'queued' ? 'queued' : 'in progress'
      : rows.every(row => row.status === 'activation_pending') ? 'awaiting verification' : 'not verified'
  return [{ kind, count, label }]
}))
</script>

<template>
  <div class="setup-progress">
    <div class="flex flex-wrap items-center justify-between gap-2">
      Workflow status
      <strong class="key">
        <i
          v-if="verified"
          class="ready"
          aria-hidden="true"
        />
        {{ verified }} of {{ rows.length }} workflows ready
      </strong>
    </div>
    <div
      class="meter"
      aria-hidden="true"
    >
      <i
        v-for="row in rows"
        :key="row.key"
        :class="row.meter"
      />
    </div>
    <div
      v-if="legend.length"
      class="legend"
    >
      <span
        v-for="item in legend"
        :key="item.kind"
        class="key"
      >
        <i
          :class="item.kind"
          aria-hidden="true"
        />
        {{ item.count }} {{ item.label }}
      </span>
    </div>
  </div>
</template>

<style scoped>
.setup-progress { padding: 15px 16px; background: var(--soft); border-radius: 14px; min-width: 0; display: grid; gap: 12px; font-size: 13px; font-variant-numeric: tabular-nums; }
.meter { display: flex; gap: min(4px, calc(40% / v-bind('rows.length'))); }
.meter i { flex: 1; height: 10px; border-radius: 4px; }
.key { display: inline-flex; align-items: center; gap: 6px; }
.key i { flex: none; width: 11px; height: 11px; border-radius: 3px; }
.legend { display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: 12px; color: var(--muted); }
.pending { background: var(--line-strong); }
.ready { background: var(--chart-ink); }
.active { background: var(--blue); }
.update { background: var(--pattern), var(--orange); }
</style>
