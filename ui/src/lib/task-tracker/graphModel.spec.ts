// @vitest-environment node

import { describe, expect, it, vi } from 'vitest'
import dagre from '@dagrejs/dagre'
import { TaskDeliveryStateOutStatus } from '@/api'

import {
  buildTrackerFlowModel,
  createTrackerFlowProjector,
  TRACKER_TICKET_NODE_HEIGHT,
  TRACKER_TICKET_NODE_WIDTH,
} from './graphModel'
import type { TrackerSnapshot } from './types'
import { agentStatsFixture } from '@/views/home/agentStatsFixtures'

const snapshot: TrackerSnapshot = {
  tracker: {
    id: 1,
    project_id: 1,
    key: 'default',
    name: 'Tracker',
    description: '',
    rev: 3,
    created_at: '2026-05-24T00:00:00',
    updated_at: '2026-05-24T00:00:00',
  },
  lanes: [],
  priorities: [],
  tasks: [
    {
      id: 10,
      project_id: 1,
      tracker_id: 1,
      key: 'workflow-1',
      title: 'Workflow one',
      goal: 'Deliver the workflow',
      description: '',
      status: 'in-progress',
      priority_key: 'p1',
      lane_key: 'implementation',
      owner: 'codex',
      task_type: 'workflow',
      order_index: 0,
      source_kind: 'workflow',
      source_json: { run_plan_id: 1, template_key: 'demo' },
      definition_of_done_json: [],
      constraints_json: [],
      expected_outcomes_json: [],
      completion_evidence_json: null,
      context_json: null,
      metadata_json: null,
      created_by: 'codex',
      created_at: '2026-05-24T00:00:00',
      updated_at: '2026-05-24T00:00:00',
      started_at: null,
      completed_at: null,
    },
  ],
  tickets: [
    {
      id: 20,
      project_id: 1,
      tracker_id: 1,
      task_id: 10,
      task_key: 'workflow-1',
      parent_ticket_id: null,
      parent_ticket_key: null,
      run_plan_id: 1,
      run_plan_step_id: 1,
      run_id: 4,
      agent_request_id: null,
      key: 'prepare',
      title: 'Prepare',
      goal: '',
      status: 'complete',
      kind: 'ticket',
      assignee: 'codex',
      priority_key: 'p1',
      lane_key: 'done',
      order_index: 0,
      blocker_reason: null,
      outcome: 'done',
      effort: null,
      source_kind: 'workflow',
      source_json: null,
      definition_of_done_json: [],
      constraints_json: [],
      expected_changes_json: [],
      allowed_paths_json: [],
      completion_evidence_json: null,
      context_json: null,
      metadata_json: null,
      created_by: 'codex',
      claimed_at: null,
      created_at: '2026-05-24T00:00:00',
      updated_at: '2026-05-24T00:00:00',
      started_at: null,
      completed_at: null,
      dependency_keys: [],
      blocked_by: [],
      reference_count: 0,
      link_count: 1,
    },
    {
      id: 21,
      project_id: 1,
      tracker_id: 1,
      task_id: 10,
      task_key: 'workflow-1',
      parent_ticket_id: null,
      parent_ticket_key: null,
      run_plan_id: 1,
      run_plan_step_id: 2,
      run_id: 4,
      agent_request_id: null,
      key: 'deliver',
      title: 'Deliver',
      goal: '',
      status: 'not-started',
      kind: 'ticket',
      assignee: null,
      priority_key: 'p1',
      lane_key: 'implementation',
      order_index: 1,
      blocker_reason: null,
      outcome: null,
      effort: null,
      source_kind: 'workflow',
      source_json: null,
      definition_of_done_json: [],
      constraints_json: [],
      expected_changes_json: [],
      allowed_paths_json: [],
      completion_evidence_json: null,
      context_json: null,
      metadata_json: null,
      created_by: 'codex',
      claimed_at: null,
      created_at: '2026-05-24T00:00:00',
      updated_at: '2026-05-24T00:00:00',
      started_at: null,
      completed_at: null,
      dependency_keys: ['prepare'],
      blocked_by: [],
      reference_count: 0,
      link_count: 1,
    },
  ],
  dependencies: [
    {
      id: 100,
      ticket_key: 'deliver',
      depends_on_ticket_key: 'prepare',
      dependency_type: 'blocks',
      metadata_json: null,
    },
  ],
  links: [],
  graph: {
    nodes: [
      {
        id: 'task:workflow-1',
        type: 'task',
        parent_id: null,
        label: 'Workflow one',
        status: 'in-progress',
        lane_key: 'implementation',
        priority_key: 'p1',
        data: {},
      },
      {
        id: 'ticket:prepare',
        type: 'ticket',
        parent_id: 'task:workflow-1',
        label: 'Prepare',
        status: 'complete',
        lane_key: 'done',
        priority_key: 'p1',
        data: {},
      },
      {
        id: 'ticket:deliver',
        type: 'ticket',
        parent_id: 'task:workflow-1',
        label: 'Deliver',
        status: 'not-started',
        lane_key: 'implementation',
        priority_key: 'p1',
        data: {},
      },
    ],
    edges: [
      {
        id: 'contains:workflow-1:prepare',
        type: 'contains',
        source: 'task:workflow-1',
        target: 'ticket:prepare',
        label: null,
        data: {},
      },
      {
        id: 'contains:workflow-1:deliver',
        type: 'contains',
        source: 'task:workflow-1',
        target: 'ticket:deliver',
        label: null,
        data: {},
      },
      {
        id: 'dependency:prepare:deliver',
        type: 'dependency',
        source: 'ticket:prepare',
        target: 'ticket:deliver',
        label: 'blocks',
        data: { dependency_id: 100 },
      },
    ],
    warnings: [],
    layout_hints: { direction: 'LR' },
  },
}

describe('buildTrackerFlowModel', () => {
  it('keeps fixed ticket measurements when selection and live data replace the Vue Flow nodes', () => {
    const fixture = structuredClone(snapshot)
    const graph = fixture.graph!
    graph.nodes.push({ ...graph.nodes[1]!, id: 'ticket:other', parent_id: null })
    const project = createTrackerFlowProjector()
    const first = project(fixture)
    const focus = {
      spotlight: true,
      selectedNodeId: 'ticket:deliver',
      upstreamNodeIds: new Set(['ticket:prepare']),
      upstreamEdgeIds: new Set(['dependency:prepare:deliver']),
    }
    const selected = project(fixture, focus)
    fixture.tickets[0]!.agent_stats = agentStatsFixture().totals
    const relation = project(fixture, { ...focus, activeEdgeId: 'dependency:prepare:deliver' })
    for (const model of [first, selected, relation, project(fixture)]) {
      for (const node of model.nodes) {
        expect(node.measured).toEqual({ width: TRACKER_TICKET_NODE_WIDTH, height: TRACKER_TICKET_NODE_HEIGHT })
      }
    }
    for (const model of [selected, relation]) {
      expect(model.nodes.filter(node => String(node.class).includes('tracker-node-muted')).map(node => node.id))
        .toEqual(['ticket:other'])
    }
    expect(relation.nodes.find(node => node.id === 'ticket:prepare')?.data.agentStats).toBe(fixture.tickets[0]!.agent_stats)
    expect(project(fixture).nodes.some(node => String(node.class).includes('tracker-node-muted'))).toBe(false)
    const contained = project(fixture, { showContainment: true })
    expect(contained.nodes.find(node => node.type === 'task-group')?.measured).toBeUndefined()
    expect(contained.nodes.find(node => node.id === 'ticket:prepare')?.measured?.width).toBe(TRACKER_TICKET_NODE_WIDTH)
  })

  it('does zero layout work for repeated 300-node metric/selection updates', () => {
    const fixture = structuredClone(snapshot)
    const ticket = fixture.tickets[0]!, node = fixture.graph!.nodes.find(node => node.id === 'ticket:prepare')!
    fixture.tickets = Array.from({ length: 300 }, (_, i) => ({ ...ticket, id: i + 100, key: `large-${i}`, title: `Large ${i}` }))
    fixture.graph!.nodes = [fixture.graph!.nodes[0]!, ...fixture.tickets.map((ticket, i) => ({ ...node, id: `ticket:${ticket.key}`, label: ticket.title, data: { order_index: i } }))]
    fixture.graph!.edges = fixture.tickets.slice(1).map((ticket, i) => ({ id: `edge-${i}`, type: 'dependency', source: `ticket:large-${Math.floor(i / 2)}`, target: `ticket:${ticket.key}`, label: null, data: {} }))
    const layout = vi.spyOn(dagre, 'layout'), project = createTrackerFlowProjector()
    const first = project(fixture)
    expect(first.nodes).toHaveLength(300)
    expect(layout).toHaveBeenCalledTimes(1)
    layout.mockClear()
    for (let i = 0; i < 20; i++) {
      fixture.tickets[i]!.agent_stats = agentStatsFixture().totals
      const current = project(fixture, { selectedNodeId: `ticket:large-${i}`, recentNodeIds: new Set([`ticket:large-${i}`]) })
      expect(current.nodes.map(node => node.position)).toEqual(first.nodes.map(node => node.position))
    }
    project(fixture, { recentNodeIds: new Set() })
    expect(layout).not.toHaveBeenCalled()
    fixture.graph!.edges.pop()
    expect(project(fixture).edges).toHaveLength(298)
    expect(layout).toHaveBeenCalledTimes(1)
    layout.mockRestore()
  })
  it('retains layout under selection, telemetry and highlight expiry, invalidating real shape changes', () => {
    const layout = vi.spyOn(dagre, 'layout')
    const project = createTrackerFlowProjector()
    const fixture = structuredClone(snapshot)
    const first = project(fixture)
    expect(layout).toHaveBeenCalled()
    layout.mockClear()
    fixture.tickets[0]!.agent_stats = agentStatsFixture().totals
    const selected = project(fixture, { selected: { kind: 'ticket', key: 'prepare' }, recentNodeIds: new Set(['ticket:prepare']) })
    expect(selected.nodes.map(n => n.position)).toEqual(first.nodes.map(n => n.position))
    expect(selected.nodes.find(n => n.id === 'ticket:prepare')!.data!.agentStats).toBe(fixture.tickets[0]!.agent_stats)
    project(structuredClone(fixture), { recentNodeIds: new Set() })
    expect(layout).not.toHaveBeenCalled()
    fixture.graph!.edges = fixture.graph!.edges.filter(edge => edge.type !== 'dependency')
    project(fixture)
    expect(layout).toHaveBeenCalled()
    layout.mockClear()
    fixture.graph!.nodes.pop()
    project(fixture)
    expect(layout).toHaveBeenCalled()
    layout.mockRestore()
  })
  it('preserves each item work projection independently of parent lifecycle and agent call', () => {
    const source = structuredClone(snapshot)
    source.tasks[0]!.started_at = '2026-11-08T00:00:00Z'
    source.tickets[0]!.started_at = '2026-11-08T01:00:00Z'
    source.tickets[0]!.completed_at = '2026-11-08T03:22:00Z'
    source.tickets[0]!.status = 'complete'
    source.tickets[0]!.work_duration = { coverage: 'partial', total_seconds: 1200, observed_at: null, endpoint_at: null, recorded_intervals: 2, unavailable_intervals: 1, live: [] } as NonNullable<typeof source.tickets[number]['work_duration']>
    for (const showContainment of [false, true]) {
      const model = buildTrackerFlowModel(source, { showContainment })
      const node = model.nodes.find(node => node.data?.itemKey === source.tickets[0]!.key)!
      expect(node.data?.lifecycle).toMatchObject({ status: 'complete', started_at: '2026-11-08T01:00:00Z', completed_at: '2026-11-08T03:22:00Z' })
      expect(node.data?.lifecycle?.work_duration).toEqual(source.tickets[0]!.work_duration)
    }
  })
  it('resolves prerequisite keys to actual titles at the dependency projection owner', () => {
    const fixture = structuredClone(snapshot)
    fixture.tickets[1]!.blocked_by = [fixture.tickets[0]!.key]
    const data = buildTrackerFlowModel(fixture).nodes.find(node => node.id === 'ticket:deliver')!.data!
    expect(data.blockedBy).toEqual([fixture.tickets[0]!.title])
    fixture.tickets[1]!.blocked_by_titles = ['Actual prerequisite in another task']
    fixture.tickets = [fixture.tickets[1]!]
    expect(buildTrackerFlowModel(fixture).nodes.find(node => node.id === 'ticket:deliver')!.data!.blockedBy).toEqual(['Actual prerequisite in another task'])
  })
  it('propagates the persisted parent task method rather than inferring automation from receipts or workflow', () => {
    const fixture = structuredClone(snapshot)
    fixture.tickets[0]!.agent_stats = agentStatsFixture().totals
    const data = () => buildTrackerFlowModel(fixture).nodes.find(node => node.id === 'ticket:prepare')!.data!
    expect(data().taskAutomated).toBe(false)
    fixture.tasks[0]!.delivery = { status: TaskDeliveryStateOutStatus.complete, ticketKey: null, reason: null, stop_context: null }
    expect(data().taskAutomated).toBe(true)
    fixture.tasks = []
    expect(data().taskAutomated).toBe(false)
  })
  it('projects each ticket own metrics rather than a parent task total or graph data subtotal', () => {
    const fixture = structuredClone(snapshot)
    fixture.tasks[0]!.agent_stats = agentStatsFixture().totals
    const own = agentStatsFixture().totals
    own.reported_usage.total = 7
    fixture.tickets[0]!.agent_stats = own
    fixture.tickets[1]!.agent_stats = null
    const model = buildTrackerFlowModel(fixture)
    expect(model.nodes.find(node => node.id === 'ticket:prepare')!.data!.agentStats).toEqual(own)
    expect(model.nodes.find(node => node.id === 'ticket:deliver')!.data!.agentStats).toBeNull()
  })

  it('fits a six-ticket dependency tree in a compact width without overlapping nodes and preserves large graph spacing', () => {
    function modelFor(count: number, pairs: number[][]) {
      const nodes = Array.from({ length: count }, (_, index) => ({
        ...snapshot.graph!.nodes[1]!, id: `ticket:n${index}`, label: `Ticket ${index}`,
      }))
      return buildTrackerFlowModel({
        ...snapshot,
        graph: {
          ...snapshot.graph!, nodes: [snapshot.graph!.nodes[0]!, ...nodes],
          edges: pairs.map(([source, target]) => ({
            id: `dependency:${source}:${target}`, type: 'dependency',
            source: `ticket:n${source}`, target: `ticket:n${target}`, label: 'blocks', data: {},
          })),
        },
      })
    }
    const small = modelFor(6, [[0, 1], [1, 2], [1, 3], [2, 4], [3, 5]])
    const positions = small.nodes.map(node => node.position)
    const width = Math.max(...positions.map(point => point.x)) - Math.min(...positions.map(point => point.x)) + TRACKER_TICKET_NODE_WIDTH
    // Four ranks keep the prior 216px total spacing budget as the usage row grows.
    expect(width).toBeLessThan(4 * TRACKER_TICKET_NODE_WIDTH + 216)
    for (let first = 0; first < positions.length; first++) {
      for (let second = first + 1; second < positions.length; second++) {
        const a = positions[first]!
        const b = positions[second]!
        expect(Math.abs(a.x - b.x) >= TRACKER_TICKET_NODE_WIDTH || Math.abs(a.y - b.y) >= TRACKER_TICKET_NODE_HEIGHT).toBe(true)
      }
    }
    const large = modelFor(13, Array.from({ length: 12 }, (_, index) => [index, index + 1]))
    const xPositions = large.nodes.map(node => node.position.x).sort((a, b) => a - b)
    expect(xPositions[1]! - xPositions[0]!).toBe(TRACKER_TICKET_NODE_WIDTH + 132)
  })

  it('composes ticket nodes as a dependency tree by default', () => {
    const model = buildTrackerFlowModel(snapshot)

    expect(model.nodes.map((node) => node.id)).toEqual(['ticket:prepare', 'ticket:deliver'])
    expect(model.nodes.find((node) => node.id === 'ticket:prepare')?.parentId).toBeUndefined()
    expect(model.nodes.find((node) => node.id === 'ticket:deliver')?.position.x).toBeGreaterThan(
      model.nodes.find((node) => node.id === 'ticket:prepare')?.position.x ?? 0,
    )
    expect(model.nodes.find((node) => node.id === 'ticket:prepare')?.sourcePosition).toBe('right')
    expect(model.nodes.find((node) => node.id === 'ticket:prepare')?.targetPosition).toBe('left')
    expect(model.nodes.find((node) => node.id === 'ticket:prepare')?.data).toMatchObject({
      owner: 'codex',
      activeExecution: null,
      sourceKind: 'workflow',
    })
    expect(TRACKER_TICKET_NODE_WIDTH).toBe(328)
    expect(TRACKER_TICKET_NODE_HEIGHT).toBe(224)
    expect(model.edges).toEqual([
      expect.objectContaining({
        id: 'dependency:prepare:deliver',
        source: 'ticket:prepare',
        target: 'ticket:deliver',
        sourceHandle: 'out',
        targetHandle: 'in',
        type: 'default',
        markerEnd: expect.objectContaining({
          height: 7,
          width: 7,
        }),
        style: expect.objectContaining({
          strokeWidth: 1.2,
        }),
      }),
    ])
  })

  it('can compose tickets inside their task box for compact containment views', () => {
    const model = buildTrackerFlowModel(snapshot, { showContainment: true })

    expect(model.nodes.find((node) => node.id === 'ticket:prepare')?.parentId).toBe(
      'task:workflow-1',
    )
    expect(model.edges.map((edge) => edge.id)).toEqual(['dependency:prepare:deliver'])
  })

  it('marks the focused dependency relation for the graph renderer', () => {
    const model = buildTrackerFlowModel(snapshot, {
      activeEdgeId: 'dependency:prepare:deliver',
      selectedNodeId: 'ticket:deliver',
      upstreamEdgeIds: new Set(['dependency:prepare:deliver']),
      upstreamNodeIds: new Set(['ticket:prepare']),
      highlightedEdgeIds: new Set(['dependency:prepare:deliver']),
      highlightedNodeIds: new Set(['ticket:prepare', 'ticket:deliver']),
      spotlight: true,
    })

    expect(model.edges[0]?.class).toContain('tracker-edge-active')
    expect(model.edges[0]?.class).toContain('tracker-edge-highlighted')
    expect(model.edges[0]?.class).toContain('tracker-edge-upstream')
    expect(model.edges[0]?.style).toMatchObject({ stroke: 'var(--color-accent-primary)' })
    expect(model.edges[0]?.style).toMatchObject({ strokeWidth: 1.2 })
    expect(model.edges[0]?.markerEnd).toMatchObject({ height: 7, width: 7 })
    expect(model.nodes.find((node) => node.id === 'ticket:prepare')?.class).toContain(
      'tracker-node-upstream',
    )
    expect(model.nodes.find((node) => node.id === 'ticket:deliver')?.class).toContain(
      'tracker-node-selected',
    )
    expect(model.nodes.find((node) => node.id === 'ticket:deliver')?.zIndex).toBeGreaterThan(
      model.edges[0]?.zIndex ?? 0,
    )
  })

  it('marks immediate downstream dependency context separately', () => {
    const model = buildTrackerFlowModel(snapshot, {
      selectedNodeId: 'ticket:prepare',
      downstreamEdgeIds: new Set(['dependency:prepare:deliver']),
      downstreamNodeIds: new Set(['ticket:deliver']),
      highlightedEdgeIds: new Set(['dependency:prepare:deliver']),
      highlightedNodeIds: new Set(['ticket:prepare', 'ticket:deliver']),
      spotlight: true,
    })

    expect(model.edges[0]?.class).toContain('tracker-edge-downstream')
    expect(model.edges[0]?.style).toMatchObject({
      opacity: 1,
      stroke: 'var(--color-success-default)',
      strokeWidth: 1.2,
    })
    expect(model.edges[0]?.markerEnd).toMatchObject({ height: 7, width: 7 })
    expect(model.edges[0]?.zIndex).toBeGreaterThan(1)
    expect(model.nodes.find((node) => node.id === 'ticket:prepare')?.class).toContain(
      'tracker-node-selected',
    )
    expect(model.nodes.find((node) => node.id === 'ticket:deliver')?.class).toContain(
      'tracker-node-downstream',
    )
  })

  it('marks active and recently updated graph nodes for visual emphasis', () => {
    const model = buildTrackerFlowModel(snapshot, {
      activeNodeIds: new Set(['ticket:deliver']),
      recentNodeIds: new Set(['ticket:prepare']),
    })

    const activeNode = model.nodes.find((node) => node.id === 'ticket:deliver')
    const recentNode = model.nodes.find((node) => node.id === 'ticket:prepare')
    expect(activeNode?.class).toContain('tracker-node-active')
    expect(activeNode?.data?.active).toBe(false)
    expect(activeNode?.zIndex).toBe(30)
    expect(recentNode?.class).toContain('tracker-node-recent')
    expect(recentNode?.data?.recentlyUpdated).toBe(true)
  })

  it('preserves graph focus while stopped delivery cannot claim an active agent', () => {
    const stopped = structuredClone(snapshot)
    stopped.tasks[0]!.delivery = {
      status: TaskDeliveryStateOutStatus.stopped, ticketKey: 'deliver', reason: 'Browser access denied.', stop_context: null,
    }
    const model = buildTrackerFlowModel(stopped, {
      selectedNodeId: 'ticket:prepare', activeNodeIds: new Set(['ticket:prepare', 'ticket:deliver']),
    })
    const selected = model.nodes.find(node => node.id === 'ticket:prepare')!
    const current = model.nodes.find(node => node.id === 'ticket:deliver')!
    expect(selected.class).toContain('tracker-node-selected')
    expect(selected.data).toMatchObject({ active: false, deliveryStopped: false })
    expect(current.data).toMatchObject({ active: false, deliveryStopped: true, deliveryStopReason: 'Browser access denied.' })
    expect(stopped.tasks[0]!.status).toBe('in-progress')
    expect(current.data?.status).toBe('not-started')
  })
})
