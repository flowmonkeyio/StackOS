<script setup lang="ts">
import type { ScheduledRun } from '@/stores/schedules'
import { formatTokens } from '@/lib/agentActivity'

defineProps<{ row: ScheduledRun }>()
const nativeUsageFields = [{ key: 'input', label: 'Input' }, { key: 'cache_read', label: 'Cache' }, { key: 'output', label: 'Output' }] as const
function nativeUsage(row: ScheduledRun, key: string): number | null {
  const live = row.native_execution && row.active_execution?.live_usage?.usage
  const usage = row.usage ?? live
  if (!usage || typeof usage !== 'object' || !('status' in usage) || usage.status !== 'measured' || !('measured' in usage)) return null
  const value = (usage.measured as Record<string, unknown> | null)?.[key]
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null
}
</script>

<template>
  <dl
    class="grid grid-cols-3 gap-2 text-xs tabular-nums"
    aria-label="Main thread token usage"
    title="Measured native main-thread tokens. Input includes cached tokens; linked task usage is separate."
  >
    <div
      v-for="field in nativeUsageFields"
      :key="field.key"
      class="min-w-0"
    >
      <dt class="text-fg-muted">
        {{ field.label }}
      </dt>
      <dd
        class="leading-snug"
        :title="`${field.label}: ${nativeUsage(row, field.key) ?? 'Not reported'}`"
      >
        {{ formatTokens(nativeUsage(row, field.key)) }}
      </dd>
    </div>
  </dl>
</template>
