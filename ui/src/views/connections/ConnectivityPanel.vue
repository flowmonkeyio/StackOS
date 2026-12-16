<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  UiBadge,
  UiButton,
  UiCallout,
  UiCard,
  UiCountBadge,
  UiDescriptionList,
  UiEmptyState,
  UiMedallion,
  UiSectionHeader,
  UiLoadingState,
  UiConfirmDialog,
} from '@/components/ui'
import StatusBadge from '@/components/StatusBadge.vue'
import { copyTextToClipboard } from '@/lib/clipboard'

import { providerLabel, routeStatusLabel } from './formatters'
import { routeNeedsManualProviderUpdate } from './ingressResults'
import type { IngressEndpointRoute, IngressEndpointStatusOut, MessageTone } from './types'

const props = defineProps<{
  ingressStatus: IngressEndpointStatusOut | null
  loading: boolean
  syncing: boolean
  message: { tone: MessageTone; text: string } | null
}>()

const emit = defineEmits<{
  (e: 'refresh'): void
  (e: 'configure'): void
  (e: 'sync'): void
  (e: 'confirm-manual', route: IngressEndpointRoute): void
  (e: 'bots'): void
}>()

const driverLabel = (): string => {
  const driver = props.ingressStatus?.endpoint?.driver
  if (driver === 'local-tunnel') return 'Local tunnel'
  if (driver === 'public-url') return 'Public URL'
  return driver ?? 'Not configured'
}

const localTunnelIsStale = (): boolean =>
  props.ingressStatus?.endpoint?.driver === 'local-tunnel' &&
  props.ingressStatus?.endpoint_fresh === false

function routeKey(route: IngressEndpointRoute): string {
  return `${route.provider_key}:${route.profile_key}`
}

function routeUrl(route: IngressEndpointRoute): string | null {
  return route.next_action?.url ?? route.ingress_url ?? route.local_url ?? null
}

function routeActionUrl(route: IngressEndpointRoute): string | null {
  return route.next_action?.url ?? route.ingress_url ?? null
}

function manualRouteInstruction(route: IngressEndpointRoute): string {
  if (!routeActionUrl(route)) {
    return `Configure a public address before updating ${providerLabel(route.provider_key)} in the provider console.`
  }
  if (route.next_action?.instructions) return route.next_action.instructions
  if (route.provider_key === 'slack-bot') {
    return 'Slack cannot be updated automatically from here. Copy this webhook URL and paste it into the Slack app Event Subscriptions or Interactivity Request URL field.'
  }
  return `Copy this webhook URL and update ${providerLabel(route.provider_key)} in the provider console.`
}

const selected = ref<IngressEndpointRoute | null>(null)
const pending = computed(() => props.ingressStatus?.routes?.find(row =>
  selected.value && routeKey(row) === routeKey(selected.value)
    && row.ingress_url === selected.value.ingress_url && row.ingress_url
    && routeActionUrl(row) === row.ingress_url && routeNeedsManualProviderUpdate(row)))
const notice = ref('')
function confirmUpdate() {
  if (!pending.value || props.syncing || props.loading || localTunnelIsStale()) return
  emit('confirm-manual', pending.value)
  selected.value = null
}
async function copyRouteUrl(route: IngressEndpointRoute): Promise<void> {
  const url = routeActionUrl(route)
  if (!url || localTunnelIsStale()) return
  notice.value = await copyTextToClipboard(url)
    ? 'Webhook URL copied.' : 'Copy failed. Select the URL and copy it manually.'
}
</script>

<template>
  <section
    class="space-y-3"
    aria-label="Connectivity"
  >
    <UiSectionHeader
      title="Connectivity"
      description="Manage the public address for incoming webhooks. Telegram uses the Account session."
      as="h3"
    >
      <template #actions>
        <StatusBadge
          v-if="ingressStatus"
          domain="system"
          :status="ingressStatus?.ready ? 'ok' : 'degraded'"
          :label="ingressStatus?.ready ? 'Reachable' : 'Not reachable'"
        />
        <UiButton
          size="sm"
          variant="secondary"
          icon-left="settings"
          :disabled="!ingressStatus || loading || syncing"
          @click="$emit('configure')"
        >
          Set up
        </UiButton>
        <UiButton
          v-if="ingressStatus?.endpoint?.public_base_url"
          size="sm"
          variant="secondary"
          icon-left="bolt"
          :loading="syncing"
          :disabled="loading || localTunnelIsStale()"
          :title="
            localTunnelIsStale()
              ? 'Refresh the local tunnel before refreshing provider routes.'
              : undefined
          "
          @click="$emit('sync')"
        >
          Refresh routes
        </UiButton>
        <UiButton
          size="sm"
          variant="ghost"
          icon-left="refresh"
          :loading="loading"
          @click="$emit('refresh')"
        >
          {{ message && message.tone !== 'success' ? 'Retry' : 'Refresh' }}
        </UiButton>
      </template>
    </UiSectionHeader>

    <UiCallout
      v-if="message"
      :tone="message.tone"
    >
      {{ message.text }}
    </UiCallout>

    <UiCallout
      v-else-if="localTunnelIsStale()"
      tone="warning"
    >
      This local tunnel is stale. Choose <strong>Set up</strong> to refresh it before refreshing or
      confirming provider webhooks.
    </UiCallout>

    <UiCallout
      v-else-if="ingressStatus?.blocked_uses?.length"
      tone="warning"
    >
      <strong>Repair or disable the affected bot profile before refreshing provider routes.</strong>
      {{ ingressStatus.blocked_uses[0]?.repair_message }}
    </UiCallout>

    <UiCallout
      v-else-if="ingressStatus && !ingressStatus.ready"
      tone="info"
    >
      Inbound messaging isn’t reachable yet. Bots can still send replies, but they won’t receive new
      messages until a public address is set. Choose <strong>Set up</strong> to add one, then
      <strong>Refresh routes</strong> to get the required provider URLs.
    </UiCallout>

    <p
      v-if="notice"
      role="status"
    >
      {{ notice }}
    </p>
    <UiLoadingState
      v-if="loading && !ingressStatus"
      label="Loading connectivity"
      shape="detail"
    />

    <template v-else-if="ingressStatus">
      <UiCard
        section
        aria-label="Public endpoint"
      >
        <template #header>
          <div class="flex min-w-0 items-center gap-3">
            <UiMedallion
              icon="globe"
              shape="square"
              :tone="ingressStatus?.ready ? 'success' : 'warning'"
            />
            <h4 class="t-h3 text-fg-strong">
              Public endpoint
            </h4>
          </div>
        </template>
        <UiDescriptionList
          :items="[
            { label: 'Status', value: ingressStatus?.endpoint?.status ?? 'Not configured' },
            { label: 'Driver', value: driverLabel() },
            {
              label: 'Public address',
              value: ingressStatus?.endpoint?.public_base_url ?? 'None configured',
              mono: true,
            },
          ]"
        />
      </UiCard>

      <section
        class="space-y-3"
        aria-label="Bot routes"
      >
        <UiSectionHeader
          title="Bot routes"
          as="h4"
        >
          <template #actions>
            <UiCountBadge :value="ingressStatus?.routes?.length ?? 0" />
          </template>
        </UiSectionHeader>

        <UiEmptyState
          v-if="!ingressStatus?.routes?.length"
          size="sm"
          icon="globe"
          title="No routes yet"
          description="Each bot that listens for messages gets its own inbound route here once connectivity is set up."
          framed
        >
          <template #actions>
            <UiButton @click="$emit('bots')">
              Review bots
            </UiButton>
          </template>
        </UiEmptyState>

        <UiCard
          v-else
          section
          :padded="false"
          class="overflow-hidden"
          aria-label="Route list"
        >
          <ul class="divide-y divide-border-subtle">
            <li
              v-for="route in ingressStatus.routes"
              :key="routeKey(route)"
              class="px-4 py-3"
            >
              <div class="flex min-w-0 flex-wrap items-center justify-between gap-3">
                <div class="flex min-w-0 flex-wrap items-center gap-2">
                  <h5 class="min-w-0 truncate text-sm font-medium text-fg-strong">
                    {{ route.profile_key }}
                  </h5>
                  <UiBadge tone="accent">
                    {{ providerLabel(route.provider_key) }}
                  </UiBadge>
                  <UiBadge variant="outline">
                    {{ routeStatusLabel(route) }}
                  </UiBadge>
                </div>
                <div
                  v-if="routeNeedsManualProviderUpdate(route) && routeActionUrl(route)"
                  class="flex flex-wrap items-center gap-1.5"
                >
                  <UiButton
                    size="sm"
                    variant="secondary"
                    icon-left="copy"
                    :disabled="localTunnelIsStale()"
                    :aria-label="(route.next_action?.label ?? 'Copy webhook URL') + ' for ' + route.profile_key"
                    @click="copyRouteUrl(route)"
                  >
                    {{ route.next_action?.label ?? 'Copy webhook URL' }}
                  </UiButton>
                  <UiButton
                    v-if="route.provider_key === 'slack-bot'"
                    size="sm"
                    variant="primary"
                    :loading="syncing"
                    :disabled="loading || localTunnelIsStale() || !route.ingress_url || routeActionUrl(route) !== route.ingress_url"
                    :title="
                      localTunnelIsStale()
                        ? 'Refresh the local tunnel before confirming this Slack URL.'
                        : undefined
                    "
                    @click="selected = route"
                  >
                    I’ve updated Slack
                  </UiButton>
                </div>
              </div>
              <p class="mt-1 break-all font-mono text-2xs text-fg-subtle">
                {{ routeUrl(route) ?? '—' }}
              </p>
              <div
                v-if="routeNeedsManualProviderUpdate(route)"
                class="mt-3 rounded-md border border-subtle bg-bg-surface-alt p-3"
              >
                <p class="text-sm font-medium text-fg-strong">
                  {{ providerLabel(route.provider_key) }} requires manual webhook update.
                </p>
                <p class="mt-1 text-xs leading-5 text-fg-muted">
                  {{ manualRouteInstruction(route) }}
                </p>
              </div>
              <ul
                v-if="route.notes?.length"
                class="mt-2 list-disc space-y-1 pl-5 text-xs text-fg-muted"
              >
                <li
                  v-for="note in route.notes"
                  :key="note"
                >
                  {{ note }}
                </li>
              </ul>
            </li>
          </ul>
        </UiCard>
      </section>
    </template>
    <UiConfirmDialog
      :model-value="!!pending"
      title="Confirm Slack update"
      description="Confirm that you pasted the following webhook URL into Slack. StackOS will record the update for this route."
      confirm-label="Confirm update"
      cancel-label="Cancel"
      :loading="loading || syncing"
      @update:model-value="selected = null"
      @confirm="confirmUpdate"
    >
      <strong>{{ pending?.profile_key }}</strong>
      <p class="break-all font-mono text-[13px]">
        {{ pending?.ingress_url }}
      </p>
    </UiConfirmDialog>
  </section>
</template>
