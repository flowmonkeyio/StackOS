<script setup lang="ts">
import { UiButton } from '@/components/ui'

defineProps<{ error: string | null; loading: boolean; grouping?: boolean; retained?: boolean; invalid?: boolean }>()
defineEmits<{ retry: [] }>()
</script>

<template>
  <div
    v-if="error"
    role="alert"
    class="usage-status text-warning-fg"
  >
    <span>{{ error }}<span v-if="retained"> Previously loaded Agent activity is shown.</span></span>
    <UiButton
      v-if="!invalid"
      size="sm"
      :aria-disabled="loading || undefined"
      @click="!loading && $emit('retry')"
    >
      {{ loading ? 'Retrying…' : 'Retry' }}
    </UiButton>
  </div>
  <span
    v-else-if="loading"
    role="status"
    class="text-xs text-fg-muted"
  >{{ !retained ? 'Loading usage…' : grouping ? 'Updating grouping…' : 'Updating usage…' }}</span>
</template>

<style scoped>
.usage-status { display: flex; align-items: center; gap: 8px; line-height: 1.4; font-size: 12px; }
.usage-status > span { overflow-wrap: anywhere; }
.usage-status > button { flex: none; min-width: 6.5em; }
</style>
