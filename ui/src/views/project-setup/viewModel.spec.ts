import { expect, it } from 'vitest'
import type { SchemaSetupWorkflowOut } from '@/api'
import { SetupSourceKind } from '@/api'
import { setupFixture, updateFixture } from './setupFixtures'
import { reviewLaunch, setupActivationGaps, setupRows, setupWorkflowPath, setupWorkflowReady, setupWorkflowStatus } from './viewModel'

const workflow = (patch: Partial<SchemaSetupWorkflowOut> = {}) => ({
  status: 'current', latest_status: 'success', requested_scope: 'ready_to_use',
  activation_status: 'verified', missing_activation_claims: [], ...patch,
} as SchemaSetupWorkflowOut)

it('uses current activation coverage and preserves source or report failures', () => {
  expect(setupWorkflowReady(workflow())).toBe(true)
  expect(setupWorkflowStatus(workflow())).toBe('ready')
  expect(setupWorkflowStatus(workflow({ latest_status: 'failed' }))).toBe('failed')
  expect(setupWorkflowStatus(workflow({ status: 'source_unavailable' as SchemaSetupWorkflowOut['status'], latest_status: 'failed' }))).toBe('source_unavailable')
  expect(setupWorkflowStatus(workflow({ missing_activation_claims: ['native_consumption'] }))).toBe('activation_pending')
})

it('labels historical preparation and blocked verification without inferring readiness', () => {
  expect(setupWorkflowStatus(workflow({ requested_scope: undefined, activation_status: undefined }))).toBe('prepared')
  expect(setupWorkflowStatus(workflow({ activation_status: 'blocked' as SchemaSetupWorkflowOut['activation_status'] }))).toBe('activation_blocked')
})

it('renders actionable gaps without exposing unknown machine keys', () => {
  expect(setupActivationGaps(workflow({ missing_activation_claims: ['saved_defaults', 'native_consumption', 'internal_future_claim', 'another_unknown'] }))).toEqual([
    'Save and verify the project’s agent settings.', 'Verify that the agent loaded the saved setup.', 'Verify the remaining workflow setup.',
  ])
})

it('distinguishes same-named rows and attaches the current source only to the exact project and result', () => {
  const plugin = updateFixture('plugin.topic', 'Topic')
  const project = updateFixture('user.topic', 'Topic')
  project.available_sources![0]!.origin = 'project:420'
  const rows = setupRows(setupFixture({ project_id: 11, workflows: [plugin, project] }), 'unknown')
  expect(rows.map(row => row.label)).toEqual(['Topic (plugin.topic)', 'Topic (user.topic)'])
  expect(rows.map(row => row.path)).toEqual(['/projects/11/plugins/example/workflows/plugin.topic', '/projects/11/workflows/user.topic'])
  expect(setupWorkflowPath(11, 'one', 'unknown')).toBeNull()
  expect(setupWorkflowPath(11, 'two', 'plugin:../other')).toBeNull()
  expect(setupWorkflowPath(11, 'three', 'repo:')).toBe('/projects/11/workflows/three')
  expect(setupWorkflowPath(11, 'four', 'user:8')).toBe('/projects/11/workflows/four')
})

it('revalidates applied and available sources including same-version edits to role guidance', () => {
  const item = updateFixture('example.one', 'First')
  const state = setupFixture({ workflows: [item] })
  const role = { ...item.available_sources![0]!, key: 'one.role', ref: 'role:one', kind: SetupSourceKind.specialist }
  item.available_sources!.push(role)
  const reviewUpdates = (value: typeof state, key?: string) => reviewLaunch(value, 'update', key)
  const reviewed = reviewUpdates(state)
  expect(reviewed.valid).toBe(true)
  item.available_sources!.reverse()
  expect(reviewUpdates(state)).toEqual(reviewed)
  role.digest = 'e'.repeat(64)
  expect(reviewUpdates(state).identity).not.toBe(reviewed.identity)
  role.digest = 'b'.repeat(64)
  item.successful = { verification: { sources: [{ kind: 'template', key: item.workflow_key, version: '1.1' }] } }
  expect(reviewUpdates(state).identity).not.toBe(reviewed.identity)
  expect(reviewUpdates({ ...state, summary_only: true }).valid).toBe(false)
  expect(reviewUpdates({ ...state, workflows: [item, item] }).valid).toBe(false)
  expect(reviewUpdates(state, 'missing').valid).toBe(false)
})
