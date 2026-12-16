import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { SchemaDesiredAccount, SchemaHostSubscription, SchemaHostSubscriptionsOut } from '@/api'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'

export interface HomeSubscriptions {
  loading: boolean
  failed: boolean
  checked_at: string | null
  readings: SchemaHostSubscriptionsOut['readings']
  pendingWindows?: Record<string, number>
}

function matches(expected: SchemaDesiredAccount, current?: SchemaDesiredAccount) {
  return expected.account_ref === current?.account_ref && expected.revision === current.revision
}

export const useHomeSubscriptions = defineStore('home-subscriptions', () => {
  const subscriptions = ref<HomeSubscriptions>({ loading: true, failed: false, checked_at: null, readings: {} })
  let inFlight: Promise<void> | undefined
  let generation = 0
  let selections: SchemaHostSubscriptionsOut['selections'] = {}
  const identities = new Map<string, SchemaDesiredAccount>()
  const refused = new Set<string>()
  // The newer selection may arrive first. Keep its reading out of the public
  // state until inventory confirms the same account and revision.
  const awaitingInventory = new Map<string, SchemaHostSubscription>()

  function retire() {
    generation++
    inFlight = undefined
    selections = {}
    identities.clear()
    awaitingInventory.clear()
    refused.clear()
    subscriptions.value = { loading: false, failed: true, checked_at: null, readings: {} }
  }

  function invalidateHost(host: string) {
    generation++
    inFlight = undefined
    clearHost(host)
  }

  function clearHost(host: string) {
    delete selections[host]
    awaitingInventory.delete(host)
    const state = subscriptions.value
    state.pendingWindows ??= {}
    state.pendingWindows[host] ??= state.readings[host]?.meters.length ?? 0
    state.readings[host] = null
  }

  function refuseHost(host: string) {
    refused.add(host)
    identities.delete(host)
    clearHost(host)
  }

  // Account inventory and signed-in tool readings arrive independently.
  // A different selection (even a new revision of the same account) must
  // never borrow the last plan or budget. Siblings retain their own facts.
  function reconcile(host: string, identity: SchemaDesiredAccount) {
    const previous = identities.get(host)
    identities.set(host, identity)
    if (refused.delete(host)) {
      invalidateHost(host)
      return true
    }
    const observed = selections[host]
    const waiting = awaitingInventory.get(host)
    if (waiting && matches(identity, observed)) {
      subscriptions.value.readings[host] = waiting
      awaitingInventory.delete(host)
      delete subscriptions.value.pendingWindows?.[host]
      return false
    }
    const unverified = !observed && subscriptions.value.checked_at && subscriptions.value.readings[host]
    if (unverified || (observed ? !matches(identity, observed) : previous && !matches(identity, previous))) {
      invalidateHost(host)
      return true
    }
    return false
  }

  function accountChanged(host: string, identity: SchemaDesiredAccount) {
    identities.set(host, identity)
    refused.delete(host)
    invalidateHost(host)
    return load(true)
  }

  function load(force = false): Promise<void> {
    if (inFlight) return inFlight
    const last = subscriptions.value.checked_at
    if (!force && !subscriptions.value.failed && last && Date.now() - Date.parse(last) < 60_000) return Promise.resolve()
    subscriptions.value.loading = true
    const entered = generation
    inFlight = callOperation<SchemaHostSubscriptionsOut>('hostMcp.subscriptions', {})
      .then(snapshot => {
        if (entered !== generation) return
        const { checked_at, readings } = snapshot
        if (!readings || !Number.isFinite(Date.parse(checked_at))) {
          throw new Error('Invalid subscription snapshot')
        }
        const fenced = { ...readings }
        selections = { ...snapshot.selections }
        awaitingInventory.clear()
        for (const host of refused) {
          delete selections[host]
          fenced[host] = null
        }
        const pendingWindows: Record<string, number> = {}
        for (const [host, identity] of identities) {
          const selected = selections[host]
          const reading = fenced[host]
          if (matches(identity, selected)) continue
          if (reading && selected && selected.revision > identity.revision) {
            awaitingInventory.set(host, reading)
            pendingWindows[host] = subscriptions.value.readings[host]?.meters.length || reading.meters.length
          }
          fenced[host] = null
        }
        subscriptions.value = {
          loading: false, failed: false, checked_at, readings: fenced,
          ...(awaitingInventory.size && { pendingWindows }),
        }
      })
      .catch(cause => {
        if (entered !== generation) return
        if (cause instanceof ApiError && [401, 403, 404].includes(cause.status)) retire()
        else subscriptions.value.failed = true
      })
      .finally(() => {
        if (entered === generation) {
          inFlight = undefined
          subscriptions.value.loading = false
          if (!awaitingInventory.size) delete subscriptions.value.pendingWindows
        }
      })
    return inFlight
  }

  return { subscriptions, load, accountChanged, reconcile, refuseHost, retire }
})
