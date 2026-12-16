<script setup lang="ts">
import type { SchemaFinanceContentOut } from '@/api'
import MarkdownView from '@/components/MarkdownView.vue'
import { UiButton, UiCallout, UiEmptyState, UiLoadingState } from '@/components/ui'

defineProps<{
  period: string
  report: SchemaFinanceContentOut | null
  reportUrl: string
  reportText: string
  reportError: string
  reportLoading: boolean
  reportAllowed: boolean
  access: boolean
}>()
const emit = defineEmits<{ retry: []; records: [] }>()
</script>

<template>
  <section
    class="finance-reports"
    :aria-busy="reportLoading"
  >
    <header class="flex flex-wrap items-center justify-between gap-3">
      <h2 class="t-h2">
        Reports
      </h2>
      <span class="text-sm text-fg-muted tabular-nums">{{ period }}</span>
    </header>
    <UiEmptyState
      v-if="!access"
      title="Report access required"
      icon="lock"
      description="Ask the project owner for Finance export access."
    />
    <template v-else>
      <UiLoadingState
        v-if="reportLoading"
        label="Preparing private report…"
        shape="detail"
        :inline="!!reportUrl"
      />
      <UiCallout
        v-if="reportError"
        variant="danger"
        role="alert"
      >
        <p>{{ reportError }}</p>
        <p v-if="reportUrl">
          Showing the last report for this selection.
        </p>
        <UiButton
          size="sm"
          class="mt-2"
          :disabled="!reportAllowed || reportLoading"
          @click="emit('retry')"
        >
          Retry report
        </UiButton>
      </UiCallout>
      <article
        v-if="reportUrl"
        class="finance-report space-y-4"
      >
        <a
          :href="reportAllowed && !reportLoading && !reportError ? reportUrl : undefined"
          :aria-disabled="!reportAllowed || reportLoading || !!reportError"
          :download="report?.filename || 'finance-report'"
          class="focus-ring text-fg-link"
        >
          Download {{ report?.filename || 'private report' }}
        </a>
        <MarkdownView
          v-if="reportText && report?.content_type?.includes('markdown')"
          :source="reportText"
        />
        <p
          v-else
          role="status"
          class="text-fg-muted"
        >
          Your private report is ready to download.
        </p>
        <UiButton
          icon-right="arrow-right"
          @click="emit('records')"
        >
          Expenses &amp; income
        </UiButton>
      </article>
      <UiEmptyState
        v-else-if="!reportLoading && !reportError"
        icon="file-text"
        title="View the selected period"
        description="Choose View report to prepare a report using this period, basis and filters."
      />
    </template>
  </section>
</template>

<style scoped>
.finance-reports {
  border-radius: var(--radius);
  background: var(--panel);
  padding: var(--inset);
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  min-height: 320px;
  align-content: start;
  overflow-wrap: anywhere;
}
.finance-report {
  width: 100%;
  max-width: 880px;
  margin: 0 auto;
  padding: 12px 0 18px;
}
.finance-report a {
  display: inline-block;
  font-weight: 520;
  text-decoration: underline;
  text-underline-offset: 3px;
}
.finance-report a[aria-disabled='true'] {
  color: var(--muted);
}
.finance-report :deep(p) {
  max-width: 72ch;
  line-height: 1.65;
}
.finance-report :deep(table) {
  display: block;
  overflow-x: auto;
  font-variant-numeric: tabular-nums;
}
</style>
