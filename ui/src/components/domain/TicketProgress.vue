<script setup lang="ts">
defineProps<{ completed: number; total: number }>()
</script>

<template>
  <span class="ticket-progress">
    <span
      v-if="total > 0"
      class="ticket-progress__track"
      role="progressbar"
      aria-label="Tickets complete"
      aria-valuemin="0"
      :aria-valuemax="total"
      :aria-valuenow="completed"
      :aria-valuetext="`${completed} of ${total}`"
    >
      <span
        class="ticket-progress__fill"
        :style="{ width: completed / total * 100 + '%' }"
      />
    </span>
    <span
      v-else
      class="sr-only"
    >0 of 0 tickets complete</span>
    <span
      class="ticket-progress__count"
      aria-hidden="true"
      :title="`${completed} of ${total} tickets complete`"
    >{{ completed }}<wbr><span class="text-fg-muted">/{{ total }}</span></span>
  </span>
</template>

<style scoped>
.ticket-progress {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 5px 8px;
  min-width: 0;
  font-variant-numeric: tabular-nums;
}
.ticket-progress__track {
  flex: 1 0 40px;
  height: 6px;
  border-radius: var(--radius-full);
  background: var(--ticket-track, var(--chart-lite));
}
.ticket-progress__fill {
  display: block;
  height: 100%;
  max-width: 100%;
  border-radius: inherit;
  background: var(--ticket-fill, var(--chart-tickets));
}
.ticket-progress__count {
  min-width: min(5ch, 100%);
  overflow-wrap: anywhere;
  text-align: right;
}
</style>
