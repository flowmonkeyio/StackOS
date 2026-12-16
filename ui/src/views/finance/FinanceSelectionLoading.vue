<script setup lang="ts">
import { UiLoadingState, UiSkeleton } from '@/components/ui'

defineProps<{ section: string; initial?: boolean }>()
</script>

<template>
  <section
    class="finance-loading min-h-[440px] space-y-4"
    :aria-label="initial ? 'Loading Finance' : 'Loading this selection'"
    aria-busy="true"
    data-test="finance-pending"
  >
    <template v-if="initial">
      <UiSkeleton
        width="min(100%, 335px)"
        height="46px"
      />
      <UiSkeleton
        width="min(100%, 460px)"
        height="40px"
      />
    </template>
    <div
      v-if="section === 'overview'"
      class="finance-loading__summary"
    >
      <UiLoadingState
        class="finance-loading__surface"
        :label="initial ? 'Loading Finance…' : 'Loading this selection…'"
      >
        <div class="grid grid-cols-2 gap-3">
          <UiSkeleton
            v-for="n in 4"
            :key="n"
            shape="block"
            height="132px"
          />
        </div>
      </UiLoadingState>
      <div class="finance-loading__surface space-y-4 p-[var(--inset)]">
        <UiSkeleton
          width="42%"
          height="20px"
        />
        <UiSkeleton
          shape="block"
          height="276px"
        />
      </div>
    </div>
    <UiLoadingState
      v-else
      class="finance-loading__surface"
      size="lg"
      :shape="section === 'reports' ? 'detail' : 'rows'"
      label="Loading this selection…"
    />
  </section>
</template>
<style scoped>
.finance-loading {
  container-type: inline-size;
}
.finance-loading__summary {
  display: grid;
  gap: 18px;
}
.finance-loading__surface {
  background: var(--panel);
  border-radius: var(--radius);
}
@container (min-width: 866px) {
  .finance-loading__summary {
    grid-template-columns: minmax(376px, 0.84fr) minmax(0, 1.16fr);
  }
}
</style>
