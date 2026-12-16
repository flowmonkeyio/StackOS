<script setup lang="ts">
import { trackerStatus } from '@/design/status'
import { type PortfolioProject, ticketStatuses, ticketWorkUrl } from './ticketOverview'

defineProps<{ facts: PortfolioProject; name: string; filter: string }>()
</script>

<template>
  <RouterLink
    class="count total focus-ring"
    :to="ticketWorkUrl(facts.id)"
    :aria-label="'Tickets ' + facts.ticket_count + ' · ' + name"
  >
    <span>Tickets</span> {{ facts.ticket_count }}
  </RouterLink>
  <template
    v-for="key in ticketStatuses"
    :key="key"
  >
    <RouterLink
      v-if="facts.ticket_counts[key]"
      class="count focus-ring"
      :class="{ live: key === 'in-progress' || filter === key }"
      :to="ticketWorkUrl(facts.id, key)"
      :aria-label="trackerStatus[key].label + ' ' + facts.ticket_counts[key] + ' · ' + name + ' tickets'"
    >
      <span>{{ trackerStatus[key].label }}</span> {{ facts.ticket_counts[key] }}
    </RouterLink>
    <span
      v-else
      class="zero"
    >
      <span aria-hidden="true">–</span><span class="sr-only">0 {{ trackerStatus[key].label }} tickets</span>
    </span>
  </template>
</template>

<style scoped>
.count { display: inline-flex; align-items: center; justify-content: center; gap: 5px; min-height: 34px; justify-self: center; padding: 5px 9px; font-size: 14px; font-weight: 480; border-radius: 24px; min-width: 34px; }
.total { font-weight: 620; }
.zero { text-align: center; color: var(--faint); font-size: 12px; }
.count span { display: none; }
@container (max-width: 1040px) {
  .count { font-size: 13px; background: var(--soft); padding-inline: 11px; font-weight: 590; }
  .count span { display: inline; font-weight: 445; font-size: 12px; }
  .zero { display: none; }
}
.count.live { color: var(--accent); background: var(--accent-bg); }
.count:hover { background: var(--active-ink); color: var(--nav-ink); }
</style>
