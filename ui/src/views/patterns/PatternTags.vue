<script setup lang="ts">
import { computed, ref } from 'vue'
import { UiButton, UiDialog, UiIcon, UiInput } from '@/components/ui'

const props = defineProps<{
  current: string[]
  options: string[]
  title?: string
  fromDetail: boolean
}>()
const emit = defineEmits<{ close: []; apply: [tags: string[]] }>()
const term = ref('')
const chosen = ref([...props.current])
const search = computed(() => term.value.trim())
const results = computed(() => {
  const available = props.title ? props.options : [...new Set([...props.options, ...chosen.value])]
  return available.filter(tag => tag.toLocaleLowerCase().includes(search.value.toLocaleLowerCase()))
    .sort((a, b) => a.localeCompare(b))
})
function toggle(tag: string) {
  if (chosen.value.includes(tag)) chosen.value = chosen.value.filter(value => value !== tag)
  else if (chosen.value.length < 50) chosen.value.push(tag)
}
</script>

<template>
  <UiDialog
    :model-value="true"
    :title="title ? `${options.length} tags` : 'Filter by tags'"
    :description="title ?? 'Suggestions come from this page. Enter an exact tag to search the full catalog.'"
    @update:model-value="emit('close')"
  >
    <div class="grid min-w-0 gap-3">
      <UiInput
        v-model="term"
        type="search"
        placeholder="Search tags"
        aria-label="Search tags"
        data-autofocus
        :maxlength="100"
      />
      <div class="flex flex-wrap items-center justify-between gap-1">
        <span
          role="status"
          class="text-xs text-fg-muted"
        >{{ chosen.length ? `Matching any of ${chosen.length} selected` : 'Match any selected tag' }}</span>
        <UiButton
          size="sm"
          variant="ghost"
          :disabled="!chosen.length"
          @click="chosen = []"
        >
          Clear tags
        </UiButton>
      </div>
      <div
        class="choices"
        role="group"
        aria-label="Available tags"
      >
        <button
          v-for="tag in results"
          :key="tag"
          class="focus-ring"
          type="button"
          :aria-pressed="chosen.includes(tag)"
          :disabled="chosen.length >= 50 && !chosen.includes(tag)"
          @click="toggle(tag)"
        >
          <UiIcon
            v-if="chosen.includes(tag)"
            name="check"
            class="size-4"
          />
          {{ tag }}
        </button>
        <button
          v-if="!title && search && !results.includes(search)"
          class="focus-ring"
          type="button"
          :disabled="chosen.length >= 50"
          @click="toggle(search)"
        >
          Use “{{ search }}”
        </button>
        <span
          v-if="title && !results.length"
          role="status"
          class="text-sm text-fg-muted"
        >No matching tags.</span>
      </div>
      <span
        v-if="chosen.length >= 50"
        role="status"
      >Choose up to 50 tags.</span>
    </div>
    <template #footer>
      <UiButton
        variant="ghost"
        @click="emit('close')"
      >
        Cancel
      </UiButton>
      <UiButton
        variant="primary"
        @click="emit('apply', chosen)"
      >
        {{ fromDetail ? 'Browse patterns' : 'Apply filters' }}
      </UiButton>
    </template>
  </UiDialog>
</template>

<style scoped>
.choices { display: flex; flex-wrap: wrap; gap: 7px; }
.choices button { display: flex; align-items: center; gap: 5px; min-height: 34px; max-width: 100%; border-radius: 18px; padding: 6px 12px; background: var(--soft); text-align: left; font-size: 13px; font-weight: 480; overflow-wrap: anywhere; }
.choices button:hover { background: var(--hover); }
.choices button[aria-pressed=true] { color: var(--nav-ink); background: var(--active-ink); }
.choices button:disabled { opacity: .55; cursor: default; }
@media (max-width: 700px) {
  .choices button { min-height: 39px; }
}
</style>
