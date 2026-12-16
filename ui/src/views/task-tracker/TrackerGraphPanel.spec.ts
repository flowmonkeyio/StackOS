import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent } from 'vue'

import type { TrackerFlowModel } from '@/lib/task-tracker/graphModel'

const flowMocks = vi.hoisted(() => ({
  fitView: vi.fn(async () => undefined),
  setCenter: vi.fn(async () => undefined),
  setViewport: vi.fn(async () => undefined),
}))

vi.mock('@xyflow/vue', () => ({
  Background: { template: '<i />' },
  Controls: {
    name: 'GraphControls',
    props: { fitViewOptions: { type: Object, required: true } },
    template: '<i class="vue-flow__controls" />',
  },
  MiniMap: { template: '<i class="vue-flow__minimap" />' },
  VueFlow: defineComponent({
    name: 'VueFlow',
    inheritAttrs: false,
    props: {
      nodes: { type: Array, default: () => [] },
      minZoom: { type: Number, required: true },
      panOnScroll: Boolean,
      zoomOnScroll: { type: Boolean, default: true },
      zoomOnPinch: { type: Boolean, default: true },
      preventScrolling: { type: Boolean, default: true },
    },
    methods: flowMocks,
    template: '<div data-test="vue-flow"><div v-for="node in nodes" :key="node.id" class="vue-flow__node" tabindex="0" data-test="keyboard-node" @click="$emit(\'nodeClick\', { event: $event, node })">{{ node.id }}</div><slot /></div>',
  }),
}))

import TrackerGraphPanel from './TrackerGraphPanel.vue'

describe('TrackerGraphPanel interaction and sizing', () => {
  beforeEach(() => vi.clearAllMocks())

  it('keeps the primary graph bounded and zoomable', async () => {
    const wrapper = mount(TrackerGraphPanel, {
      props: {
        flow: {
          nodes: [
            {
              id: 'ticket:one',
              type: 'tracker-ticket',
              position: { x: 0, y: 640 },
              data: {},
            },
          ],
          edges: [],
          warnings: [],
        } as unknown as TrackerFlowModel,
        loading: false,
        flowId: 'tracker-flow-1',
        flowRenderKey: 'render-1',
        graphFitOnInit: false,
        focusNodeIds: [],
        primaryFocusNodeId: null,
        refocusKey: '',
        initialViewport: null,
        activeTaskTitle: 'Task graph',
        activeTaskAvailable: true,
        ticketStatLabel: '1 ticket',
        edgeStatLabel: '0 relations',
        statusRows: [],
        statusFilters: [],
        blockRows: [],
        blockFilters: [],
        filtersActive: false,
        selectionVisible: false,
        selectionLabel: '',
        selectedTicket: null,
        selectedEdgeLabel: null,
        selectionStats: [],
      },
    })

    const flow = wrapper.getComponent({ name: 'VueFlow' })
    expect(flow.props('panOnScroll')).toBe(true)
    // A 44-ticket graph can require < 0.08 even before adding Fit padding.
    expect(flow.props('minZoom')).toBeLessThan(0.07)
    expect(flow.props('zoomOnScroll')).toBe(true)
    expect(flow.props('zoomOnPinch')).toBe(true)
    expect(flow.props('preventScrolling')).toBe(true)
    expect(wrapper.get('.tracker-flow-frame').attributes('style')).toBeUndefined()

    await flow.get('[data-test="keyboard-node"]').trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('nodeClick')).toHaveLength(1)
    await flow.get('[data-test="keyboard-node"]').trigger('keydown', { key: ' ' })
    expect(wrapper.emitted('nodeClick')).toHaveLength(2)
    expect(wrapper.emitted('openSelectedDetail')).toBeUndefined()

    await wrapper.setProps({ graphFitOnInit: true, focusNodeIds: ['ticket:one'], primaryFocusNodeId: 'ticket:one', refocusKey: 'first-entry' })
    await flushPromises()
    expect(flowMocks.fitView).not.toHaveBeenCalled()
    flow.vm.$emit('nodes-initialized')
    await flushPromises()
    expect(flowMocks.fitView).toHaveBeenCalledWith(expect.objectContaining({ padding: '3.7%', minZoom: flow.props('minZoom') }))
    expect(flowMocks.setCenter).not.toHaveBeenCalled()
    await wrapper.setProps({ selectionVisible: true, selectionLabel: 'Selected ticket', currentNodeId: 'ticket:one' })
    await flushPromises()
    expect(flowMocks.setCenter).not.toHaveBeenCalled()
    // Fit reads the live overlays when activated. Merely opening them must not move the camera.
    const fit = wrapper.getComponent({ name: 'GraphControls' }).props('fitViewOptions')
    const bounds = (selector: string, rect: DOMRect) =>
      vi.spyOn(wrapper.get(selector).element, 'getBoundingClientRect').mockReturnValue(rect)
    bounds('.tracker-flow-frame', new DOMRect(20, 120, 1160, 550))
    bounds('.tracker-graph-selection', new DOMRect(716, 132, 452, 94))
    const controls = bounds('.vue-flow__controls', new DOMRect(32, 534, 46, 124))
    const minimap = bounds('.vue-flow__minimap', new DOMRect(968, 508, 200, 150))
    expect(fit.padding.top).toBeGreaterThan(106)
    expect(fit.padding.right).toBeGreaterThan(212)
    expect(fit.padding.left).toBeGreaterThan(58)
    controls.mockReturnValue(new DOMRect(30, 614, 124, 46))
    minimap.mockReturnValue(new DOMRect())
    expect(fit.padding.bottom).toBeGreaterThan(56)
    expect(fit.padding.right).toBeLessThan(30)
    expect(fit.padding.left).toBeLessThan(30)
    await wrapper.get('[title="Focus current ticket"]').trigger('click')
    expect(flowMocks.setCenter).toHaveBeenCalledWith(164, 752, expect.objectContaining({ zoom: 0.82 }))
    expect(flowMocks.fitView).toHaveBeenCalledTimes(1)

    flowMocks.fitView.mockClear()
    await wrapper.setProps({ refocusKey: '', initialViewport: { x: 12, y: 24, zoom: 1.2 } })
    flow.vm.$emit('nodes-initialized')
    await flushPromises()
    expect(flowMocks.fitView).not.toHaveBeenCalled()
    expect(flowMocks.setViewport).toHaveBeenCalledWith({ x: 12, y: 24, zoom: 1.2 }, { duration: 0 })

    flowMocks.fitView.mockClear()
    flowMocks.setCenter.mockClear()
    await wrapper.setProps({ flowRenderKey: 'render-2', refocusKey: 'replacement-graph', initialViewport: null })
    await flushPromises()
    expect(flowMocks.fitView).not.toHaveBeenCalled()
    wrapper.getComponent({ name: 'VueFlow' }).vm.$emit('nodes-initialized')
    await flushPromises()
    expect(flowMocks.fitView).toHaveBeenCalledWith(expect.objectContaining({ padding: '3.7%' }))
    flowMocks.fitView.mockClear()

    await wrapper.setProps({
      graphFitOnInit: false,
      refocusKey: 'large-graph-entry',
      flow: {
        nodes: Array.from({ length: 13 }, (_, index) => ({
          id: index === 0 ? 'ticket:one' : `ticket:${index}`, type: 'tracker-ticket',
          position: { x: index * 428, y: 0 }, data: {},
        })), edges: [], warnings: [],
      } as unknown as TrackerFlowModel,
    })
    wrapper.getComponent({ name: 'VueFlow' }).vm.$emit('nodes-initialized')
    await flushPromises()
    expect(flowMocks.fitView).not.toHaveBeenCalled()
    expect(flowMocks.setCenter).toHaveBeenCalled()

    flowMocks.setCenter.mockClear()
    await wrapper.setProps({ focusNodeIds: [], primaryFocusNodeId: null, refocusKey: 'completed-large-graph' })
    await flushPromises()
    expect(flowMocks.setCenter).toHaveBeenCalledWith(164, 112, expect.objectContaining({ zoom: 0.82 }))

    await wrapper.setProps({ loading: true })
    expect(wrapper.text()).toContain('Loading selected graph…')
    expect(wrapper.find('[data-test="vue-flow"]').exists()).toBe(false)
  })
})
