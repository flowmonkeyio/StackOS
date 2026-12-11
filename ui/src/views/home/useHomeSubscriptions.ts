import { defineStore } from 'pinia'
import { ref } from 'vue'

import type { components } from '@/api'
import { callOperation } from '@/lib/operations'

type DesiredAccount = components['schemas']['DesiredAccount']
type ApiSubscriptionsOut = components['schemas']['HostSubscriptionsOut']

export type HostSubscription = components['schemas']['HostSubscription']
type SubscriptionSnapshot = Omit<ApiSubscriptionsOut, 'selections'> & {
  selections?: ApiSubscriptionsOut['selections']
}

export interface HomeSubscriptions {
  loading: boolean
  failed: boolean
  checked_at: string | null
  readings: SubscriptionSnapshot['readings']
}

export const useHomeSubscriptions = defineStore('home-subscriptions', () => {
  const subscriptions = ref<HomeSubscriptions>({ loading: true, failed: false, checked_at: null, readings: {} })
  let inFlight: Promise<void> | undefined
  let generation = 0
  const identities = new Map<string, DesiredAccount>()

  function accountChanged(host: string, identity: DesiredAccount) {
    identities.set(host, identity)
    generation++
    inFlight = undefined
    subscriptions.value.readings = { ...subscriptions.value.readings, [host]: null }
    subscriptions.value.checked_at = null
    return load(true)
  }

  function load(force = false): Promise<void> {
    if (inFlight) return inFlight
    const last = subscriptions.value.checked_at
    if (!force && last && Date.now() - Date.parse(last) < 60_000) return Promise.resolve()
    subscriptions.value.loading = true
    const entered = generation
    inFlight = callOperation<SubscriptionSnapshot>('hostMcp.subscriptions', {})
      .then(({ checked_at, readings, selections }) => {
        if (entered !== generation) return
        if (!readings || !Number.isFinite(Date.parse(checked_at))) {
          throw new Error('Invalid subscription snapshot')
        }
        const fenced = { ...readings }
        for (const [host, identity] of identities) {
          const reading = fenced[host]
          const selected = selections?.[host]
          if (reading && (selected?.account_ref !== identity.account_ref || selected?.revision !== identity.revision)) fenced[host] = null
        }
        subscriptions.value = { loading: false, failed: false, checked_at, readings: fenced }
      })
      .catch(() => {
        if (entered !== generation) return
        subscriptions.value = { loading: false, failed: true, checked_at: null, readings: {} }
      })
      .finally(() => { if (entered === generation) inFlight = undefined })
    return inFlight
  }

  return { subscriptions, load, accountChanged }
})
