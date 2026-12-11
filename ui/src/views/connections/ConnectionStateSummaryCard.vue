<script setup lang="ts">
import { UiButton, UiSkeleton } from '@/components/ui'

import type { ConnectionSection, IngressEndpointStatusOut } from './types'

defineProps<{
  initialLoadComplete: boolean
  authLoaded: boolean
  isServerMode: boolean
  attentionCount: number
  connectedServiceCount: number
  computersLoaded: boolean
  computersError: string | null
  authorizedComputerCount: number
  profilesLoaded: boolean
  profilesLoading: boolean
  profilesCount: number
  surfacesLoaded: boolean
  surfacesLoading: boolean
  surfacesCount: number
  ingressStatus: IngressEndpointStatusOut | null
  ingressLoading: boolean
}>()

defineEmits<{
  (e: 'select-section', section: ConnectionSection): void
}>()
</script>

<template>
  <section
    v-if="initialLoadComplete && authLoaded"
    class="overflow-hidden rounded-lg border border-strong bg-bg-surface"
    aria-labelledby="connection-state-title"
  >
    <div class="grid gap-4 p-5 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center">
      <div>
        <p class="t-overline text-fg-subtle">
          Connection state
        </p>
        <h2
          id="connection-state-title"
          class="mt-1 text-xl font-semibold tracking-tight text-fg-strong"
        >
          {{
            attentionCount > 0
              ? `${attentionCount} ${attentionCount === 1 ? 'connection needs' : 'connections need'} attention`
              : `${connectedServiceCount} ${connectedServiceCount === 1 ? 'service connected' : 'services connected'}`
          }}
        </h2>
        <p class="mt-2 max-w-3xl text-sm leading-6 text-fg-muted">
          <template v-if="attentionCount > 0">
            Review these Accounts and their verification guidance before an agent depends on them.
            Other connected services remain available.
          </template>
          <template v-else-if="isServerMode">
            Secrets remain stored on the StackOS server. Connected agents and runtimes receive
            only safe credential references.
          </template>
          <template v-else>
            Secrets remain in the local daemon. Connected agents receive only safe credential
            references.
          </template>
        </p>
      </div>
      <div
        v-if="attentionCount > 0"
        class="flex flex-wrap gap-2 lg:justify-end"
      >
        <UiButton @click="$emit('select-section', 'services')">
          Review services
        </UiButton>
      </div>
    </div>
    <div
      v-if="isServerMode"
      class="grid border-t border-border-subtle bg-bg-surface-alt sm:grid-cols-2"
    >
      <button
        type="button"
        class="focus-ring-inset border-b border-border-subtle px-4 py-3 text-left transition hover:bg-bg-surface sm:border-b-0 sm:border-r"
        @click="$emit('select-section', 'services')"
      >
        <span class="block text-2xs font-medium uppercase tracking-wide text-fg-subtle">
          Services
        </span>
        <span class="mt-1 block text-sm font-semibold text-fg-strong">
          {{ connectedServiceCount }} connected
        </span>
      </button>
      <button
        type="button"
        class="focus-ring-inset px-4 py-3 text-left transition hover:bg-bg-surface"
        @click="$emit('select-section', 'computers')"
      >
        <span class="block text-2xs font-medium uppercase tracking-wide text-fg-subtle">
          Computers
        </span>
        <span class="mt-1 block text-sm font-semibold text-fg-strong">
          {{
            computersLoaded
              ? `${authorizedComputerCount} authorized`
              : computersError
                ? 'Unavailable'
                : 'Checking…'
          }}
        </span>
      </button>
    </div>
    <div
      v-else
      class="grid border-t border-border-subtle bg-bg-surface-alt sm:grid-cols-4"
    >
      <button
        type="button"
        class="focus-ring-inset border-b border-border-subtle px-4 py-3 text-left transition hover:bg-bg-surface sm:border-b-0 sm:border-r"
        @click="$emit('select-section', 'services')"
      >
        <span class="block text-2xs font-medium uppercase tracking-wide text-fg-subtle">
          Services
        </span>
        <span class="mt-1 block text-sm font-semibold text-fg-strong">
          {{ connectedServiceCount }} connected
        </span>
      </button>
      <button
        type="button"
        class="focus-ring-inset border-b border-border-subtle px-4 py-3 text-left transition hover:bg-bg-surface sm:border-b-0 sm:border-r"
        @click="$emit('select-section', 'bots')"
      >
        <span class="block text-2xs font-medium uppercase tracking-wide text-fg-subtle">
          Messaging identities
        </span>
        <span class="mt-1 block text-sm font-semibold text-fg-strong">
          {{
            profilesLoaded
              ? `${profilesCount} configured`
              : profilesLoading
                ? 'Checking…'
                : 'Unavailable'
          }}
        </span>
      </button>
      <button
        type="button"
        class="focus-ring-inset border-b border-border-subtle px-4 py-3 text-left transition hover:bg-bg-surface sm:border-b-0 sm:border-r"
        @click="$emit('select-section', 'channels')"
      >
        <span class="block text-2xs font-medium uppercase tracking-wide text-fg-subtle">
          Places
        </span>
        <span class="mt-1 block text-sm font-semibold text-fg-strong">
          {{
            surfacesLoaded
              ? `${surfacesCount} visible`
              : surfacesLoading
                ? 'Checking…'
                : 'Unavailable'
          }}
        </span>
      </button>
      <button
        type="button"
        class="focus-ring-inset px-4 py-3 text-left transition hover:bg-bg-surface"
        @click="$emit('select-section', 'connectivity')"
      >
        <span class="block text-2xs font-medium uppercase tracking-wide text-fg-subtle">
          Inbound messaging
        </span>
        <span
          class="mt-1 block text-sm font-semibold"
          :class="!ingressStatus ? 'text-fg-muted' : ingressStatus.ready ? 'text-success-fg' : 'text-warning-fg'"
        >
          {{
            ingressStatus
              ? ingressStatus.ready
                ? 'Reachable'
                : 'Needs setup'
              : ingressLoading
                ? 'Checking…'
                : 'Unavailable'
          }}
        </span>
      </button>
    </div>
  </section>

  <section
    v-else-if="!initialLoadComplete"
    class="grid gap-3 rounded-lg border border-strong bg-bg-surface p-5"
    aria-label="Loading connection state"
  >
    <UiSkeleton class="h-3 w-32" />
    <UiSkeleton class="h-7 w-72 max-w-full" />
    <UiSkeleton class="h-4 w-full max-w-2xl" />
  </section>
</template>
