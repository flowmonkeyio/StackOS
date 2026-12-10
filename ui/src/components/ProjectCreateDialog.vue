<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { UiButton, UiCallout, UiDialog, UiFormField, UiInput } from '@/components/ui'
import { formatApiError } from '@/lib/client'
import { deriveProjectSlug, useProjectsStore, type Project } from '@/stores/projects'
import { useToastsStore } from '@/stores/toasts'

const emit = defineEmits<{
  close: []
  created: [project: Project]
}>()

const projects = useProjectsStore()
const toasts = useToastsStore()

const name = ref('')
const slug = ref('')
const slugEdited = ref(false)
const domain = ref('')
const locale = ref('en-US')
const niche = ref('')
const creating = ref(false)
const submitted = ref(false)
const failure = ref<string | null>(null)
const form = ref<HTMLFormElement | null>(null)

onMounted(async () => {
  await nextTick()
  form.value?.querySelector('input')?.focus()
})

function onNameChange(value: string | number | null): void {
  const next = String(value ?? '')
  name.value = next
  failure.value = null
  if (!slugEdited.value) {
    slug.value = deriveProjectSlug(next)
  }
}

function onSlugChange(value: string | number | null): void {
  slug.value = String(value ?? '')
  slugEdited.value = true
  failure.value = null
}

const nameError = computed(() => {
  if (!submitted.value && !name.value) return null
  const trimmed = name.value.trim()
  if (!trimmed) return 'Enter a project name.'
  if (Array.from(trimmed).length > 200) return 'Use 200 characters or fewer.'
  return null
})

const slugError = computed(() => {
  if (!submitted.value && !slug.value && !name.value) return null
  const trimmed = slug.value.trim().toLowerCase()
  if (!trimmed) return 'Enter a project slug.'
  if (trimmed.length > 80 || /\s/.test(trimmed)) {
    return 'Use a slug without spaces (80 characters or fewer).'
  }
  return null
})

const domainError = computed(() => {
  if (!submitted.value && !domain.value) return null
  const trimmed = domain.value.trim()
  if (!trimmed) return 'Enter a project domain.'
  if (trimmed.length > 255) return 'Use 255 characters or fewer.'
  return null
})

const localeError = computed(() => {
  const trimmed = locale.value.trim()
  if (trimmed.length > 16) return 'Use 16 characters or fewer.'
  return null
})

const canSubmit = computed(
  () =>
    !creating.value &&
    Boolean(name.value.trim()) &&
    Boolean(slug.value.trim()) &&
    Boolean(domain.value.trim()) &&
    !nameError.value &&
    !slugError.value &&
    !domainError.value &&
    !localeError.value,
)

function close(): void {
  if (!creating.value) emit('close')
}

async function submit(): Promise<void> {
  submitted.value = true
  failure.value = null
  if (!canSubmit.value) return
  creating.value = true
  try {
    const created = await projects.createServerProject({
      name: name.value,
      slug: slug.value,
      domain: domain.value,
      locale: locale.value.trim() || 'en-US',
      niche: niche.value.trim() || null,
    })
    toasts.success('Project created')
    emit('created', created)
    emit('close')
  } catch (err) {
    failure.value = formatApiError(err, 'Could not create project.')
  } finally {
    creating.value = false
  }
}
</script>

<template>
  <UiDialog
    :model-value="true"
    title="New project"
    description="Create a server-hosted project for this account."
    :static-backdrop="creating"
    :no-escape="creating"
    :hide-close="creating"
    @update:model-value="!$event && close()"
  >
    <form
      id="create-project-form"
      ref="form"
      class="space-y-4"
      novalidate
      @submit.prevent="submit"
    >
      <UiCallout
        v-if="failure"
        tone="danger"
        density="compact"
      >
        {{ failure }}
      </UiCallout>

      <UiFormField
        label="Project name"
        input-id="create-project-name"
        required
        :error="nameError"
      >
        <UiInput
          id="create-project-name"
          :model-value="name"
          placeholder="Acme Marketing"
          :disabled="creating"
          data-autofocus
          @update:model-value="onNameChange"
        />
      </UiFormField>

      <UiFormField
        label="Slug"
        input-id="create-project-slug"
        required
        help="Short identifier without spaces. Defaults from the project name."
        :error="slugError"
      >
        <UiInput
          id="create-project-slug"
          :model-value="slug"
          placeholder="acme-marketing"
          :disabled="creating"
          @update:model-value="onSlugChange"
        />
      </UiFormField>

      <UiFormField
        label="Domain"
        input-id="create-project-domain"
        required
        :error="domainError"
      >
        <UiInput
          id="create-project-domain"
          :model-value="domain"
          placeholder="example.com"
          :disabled="creating"
          @update:model-value="domain = String($event ?? ''); failure = null"
        />
      </UiFormField>

      <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <UiFormField
          label="Locale"
          input-id="create-project-locale"
          :error="localeError"
        >
          <UiInput
            id="create-project-locale"
            :model-value="locale"
            placeholder="en-US"
            :disabled="creating"
            @update:model-value="locale = String($event ?? ''); failure = null"
          />
        </UiFormField>

        <UiFormField
          label="Niche (optional)"
          input-id="create-project-niche"
        >
          <UiInput
            id="create-project-niche"
            :model-value="niche"
            placeholder="B2B SaaS"
            :disabled="creating"
            @update:model-value="niche = String($event ?? ''); failure = null"
          />
        </UiFormField>
      </div>
    </form>

    <template #footer>
      <UiButton
        variant="ghost"
        :disabled="creating"
        @click="close"
      >
        Cancel
      </UiButton>
      <UiButton
        type="submit"
        form="create-project-form"
        variant="primary"
        :disabled="!canSubmit"
        :loading="creating"
      >
        Create project
      </UiButton>
    </template>
  </UiDialog>
</template>
