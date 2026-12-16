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

  function mountGraph() {
    return mount(TrackerGraphPanel, {
      props: {
        flow: {
          nodes: [
            {
              id: 'ticket:one',
              type: 'tracker-ticket',
              position: { x: 0, y: 640 },
              data: { raw: { id: 42 } },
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
  }

  it('preserves the numeric identity and reads direction from the relation even with a singular count', async () => {
    const wrapper = mountGraph()
    const incoming = { id: 'incoming', source: 'ticket:two', target: 'ticket:one', data: { kind: 'dependency' } }
    const outgoing = { ...incoming, id: 'outgoing', source: 'ticket:one', target: 'ticket:three' }
    await wrapper.setProps({
      flow: { ...wrapper.props('flow'), edges: [incoming, outgoing] },
      selectionVisible: true, selectionLabel: 'Selected ticket',
      selectedTicket: { key: 'one', task_key: 'trial', title: 'Verify the change', status: 'in-progress', assignee: null, run_plan_id: null },
      selectionStats: ['1 dependency', '1 unblocked next'],
    })
    const selection = wrapper.get('.tracker-graph-selection')
    expect(selection.text()).toContain('#42')
    expect(selection.text()).toContain('one')
    expect(selection.get('.is-upstream').element.parentElement?.textContent).toContain('1 dependency')
    expect(selection.get('.is-downstream').element.parentElement?.textContent).toContain('1 unblocked next')
    await wrapper.setProps({
      flow: { ...wrapper.props('flow'), edges: [outgoing] },
      selectionStats: ['1 unblocked next'],
    })
    expect(selection.find('.is-upstream').exists()).toBe(false)
    expect(selection.find('.is-downstream').exists()).toBe(true)
    expect(flowMocks.setCenter).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('applies both filter identities and clears them together without opening the inspector', async () => {
    const wrapper = mountGraph()
    await wrapper.setProps({
      statusRows: [{ key: 'not-started', label: 'Not Started', count: 1 }],
      blockRows: [{ key: 'blocked', label: 'Blocked', count: 1 }],
    })
    const trigger = wrapper.get('[data-popover-trigger]')
    expect(trigger.text()).toBe('Filter tickets')
    await trigger.trigger('click')
    await flushPromises()
    const choices = wrapper.findAll('input[type="checkbox"]')
    expect(choices).toHaveLength(2)
    for (const choice of choices) await choice.setValue(true)
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('applyFilters')).toEqual([[['not-started'], ['blocked']]])
    await wrapper.setProps({ filtersActive: true, statusFilters: ['not-started'], blockFilters: ['blocked'] })
    expect(trigger.text()).toBe('2 filters')
    await wrapper.get('[aria-label="Clear graph filters"]').trigger('click')
    expect(wrapper.emitted('applyFilters')?.at(-1)).toEqual([[], []])
    expect(wrapper.emitted('openSelectedDetail')).toBeUndefined()
    wrapper.unmount()
  })

  it('keeps the primary graph bounded and zoomable', async () => {
    const wrapper = mountGraph()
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
    const title = 'Rehearse the proposed conversion and report measured differences'
    await wrapper.setProps({
      selectionVisible: true, selectionLabel: 'Selected ticket', currentNodeId: 'ticket:one',
      selectedTicket: { key: 'one', task_key: 'trial', title, status: 'not-started', assignee: 'Team A', run_plan_id: 7 },
      selectionStats: ['2 dependencies', '3 unblocked next'],
    })
    await flushPromises()
    expect(flowMocks.setCenter).not.toHaveBeenCalled()
    const selection = wrapper.get('.tracker-graph-selection')
    expect(selection.get('h2').text()).toBe(title)
    expect(selection.text()).toContain('Owner Team A')
    expect(selection.text()).toContain('Run 7')
    expect(selection.text()).toContain('2 dependencies')
    expect(selection.text()).toContain('3 unblocked next')
    const canvasClicks = wrapper.emitted('graphCanvasClick')?.length ?? 0
    await selection.get('h2').trigger('click')
    expect(wrapper.emitted('graphCanvasClick') ?? []).toHaveLength(canvasClicks)
    await selection.get('.tracker-graph-selection__actions button').trigger('click')
    expect(wrapper.emitted('openSelectedDetail')).toHaveLength(1)
    await wrapper.setProps({ selectionLabel: 'Selected relation', selectedEdgeLabel: 'blocks' })
    expect(selection.text()).toContain('Selected relation')
    expect(selection.text()).toContain('blocks')
    // Fit reads the live overlays when activated. Merely opening them must not move the camera.
    const fit = wrapper.getComponent({ name: 'GraphControls' }).props('fitViewOptions')
    const bounds = (selector: string, rect: DOMRect) =>
      vi.spyOn(wrapper.get(selector).element, 'getBoundingClientRect').mockReturnValue(rect)
    const frame = bounds('.tracker-flow-frame', new DOMRect(20, 120, 1160, 550))
    const inspector = bounds('.tracker-graph-selection', new DOMRect(716, 132, 452, 94))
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
    // A shallow canvas uses a side inspector. Keep room below the controls
    // without reserving the full height of the inspector above the graph.
    frame.mockReturnValue(new DOMRect(225, 290, 710, 304))
    inspector.mockReturnValue(new DOMRect(727, 298, 200, 253))
    controls.mockReturnValue(new DOMRect(235, 538, 124, 46))
    expect(fit.padding).toMatchObject({ top: 12, right: 220, bottom: 68 })
    minimap.mockReturnValue(new DOMRect(741, 451, 184, 108))
    expect(fit.padding.right).toBe(220)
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
    wrapper.unmount()
  })
})
