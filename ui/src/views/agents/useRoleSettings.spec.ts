import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { defineComponent, ref } from 'vue'
import { callOperation } from '@/lib/operations'
import { useRoleSettings, type HarnessRole, type RoleFields } from './useRoleSettings'

vi.mock('@/lib/operations', () => ({ callOperation: vi.fn() }))
let wrapper: VueWrapper | undefined
function setup() {
  const project = ref(1), directory = ref('/project-a')
  let settings!: ReturnType<typeof useRoleSettings>
  wrapper = mount(defineComponent({ setup() { settings = useRoleSettings(project, directory); return () => null } }))
  return { settings, project, directory }
}
const defaults = { host_key: 'claude-code', agents: { delivery_agent: { name: 'writer', instructions: 'Build', model: 'sonnet' }, review_agent: { name: 'reviewer', instructions: 'Review' } } }
const tracker = (project_id = 1, delivery = defaults, rev = 7) => ({ project_id, rev, config_json: { delivery } })
function reads() {
  vi.mocked(callOperation).mockImplementation(async (name, args) => name === 'tracker.get'
    ? { tracker: args.projection === 'ui' ? { ...tracker(), config_json: null } : tracker() }
    : { project_id: 1, data: { role_settings: { role: (args.role_patch as { role: string }).role, project_dir: '/project-a', effective: { name: 'writer', host_key: 'claude-code', model: 'sonnet' } } } })
}
afterEach(() => { wrapper?.unmount(); vi.resetAllMocks() })
const source = { host_key: 'codex', native_name: 'builder', source_path: '.codex/agents/builder.toml' } as const
const text = { name: source.native_name, instructions: 'Build.\nCheck the result.' }
const hosts = ['codex', 'claude-code', 'grok', 'antigravity']
const switches = hosts.flatMap(from => hosts.filter(to => from !== to).map(to => ({ from, to })))

async function openRole(role: HarnessRole, saved: RoleFields, effective: RoleFields = saved) {
  const delivery = role === 'main_agent' ? { main_agent: saved } : { agents: { [role]: saved } }
  vi.mocked(callOperation).mockResolvedValueOnce({ tracker: { project_id: 1, rev: 7, config_json: { delivery } } })
    .mockResolvedValueOnce({ project_id: 1, data: { role_settings: { role, project_dir: '/project-a', effective } } })
  const ui = setup()
  ui.settings.selectRole(role)
  await ui.settings.load(); await flushPromises()
  return ui
}

describe.each(['delivery_agent', 'review_agent', 'main_agent'] as const)('%s app switches', role => {
  it.each(switches)('$from → $to carries role content, resets launch choices and restores the original draft', async ({ from, to }) => {
    const main = role === 'main_agent'
    const original = {
      host_key: from, model: 'original', model_reasoning_effort: 'high', provider: 'private', profile: 'profile',
      ...(!main && { execution_requirements: { filesystem_write: true }, ...(from === 'codex' ? { source_ref: source } : text) }),
    }
    const { settings } = await openRole(role, original, main ? original : { ...original, ...text })
    await settings.changeHost(to)
    expect(settings.hostKey.value).toBe(to)
    expect(settings.draft.value).toMatchObject({ model: null, model_reasoning_effort: null, provider: null, profile: null })
    if (main) {
      expect(settings.draft.value).not.toHaveProperty('source_ref')
      expect(settings.draft.value).not.toHaveProperty('instructions')
    } else {
      expect(settings.draft.value.execution_requirements).toEqual({ filesystem_write: true })
      if (to === 'codex') {
        expect(settings.canSave.value).toBe(false)
        await settings.save()
        settings.set('source_ref', source)
        expect(settings.draft.value.instructions).toBeFalsy()
      } else {
        expect(settings.draft.value).toMatchObject({ ...text, source_ref: null })
        settings.set('instructions', 'A separate edit')
      }
    }
    expect(settings.canSave.value).toBe(true)
    expect(callOperation).toHaveBeenCalledTimes(2)
    await settings.changeHost(from)
    expect(settings.draft.value).toEqual(original)
    expect(settings.roleDirty.value).toBe(false)
    await settings.changeHost(to)
    if (!main && to !== 'codex') expect(settings.draft.value.instructions).toBe('A separate edit')
    expect(settings.canSave.value).toBe(true)
  })
})

describe('specialist role text', () => {
  it('allows launch edits while reading and retries an unfinished copy when returning to the app', async () => {
    const { settings } = await openRole('delivery_agent', { source_ref: source })
    const file = { project_id: 1, project_dir: '/project-a', source_ref: source, fields: { developer_instructions: text.instructions } }
    let resolve!: (value: unknown) => void
    vi.mocked(callOperation).mockReturnValueOnce(new Promise(done => { resolve = done }))
    const previous = settings.changeHost('grok')
    settings.set('model', 'grok-4.7')
    expect(settings.importing.value).toBe(true)
    await settings.changeHost('codex')
    resolve(file)
    await previous
    expect(settings.draft.value.source_ref).toEqual(source)
    vi.mocked(callOperation).mockResolvedValueOnce(file)
    const current = settings.changeHost('grok')
    expect(settings.importing.value).toBe(true)
    expect(settings.canSave.value).toBe(false)
    settings.set('model', 'grok-4.6')
    await current
    expect(settings.draft.value).toMatchObject({ ...text, model: 'grok-4.6' })
    expect(settings.canSave.value).toBe(true)
  })
  it('leaves a manually edited role intact after a failed explicit import', async () => {
    const { settings } = await openRole('review_agent', { host_key: 'grok', ...text })
    settings.set('instructions', 'Draft review')
    vi.mocked(callOperation).mockRejectedValueOnce(new Error('Private file error'))
    await settings.importSource(source)
    expect(settings.error.value).toContain('Could not import')
    expect(settings.error.value).not.toContain('Private file error')
    expect(settings.draft.value.instructions).toBe('Draft review')
    expect(settings.canSave.value).toBe(true)
  })
  it('reads the newly selected source instead of copying from the saved preview', async () => {
    const saved = { host_key: 'codex', source_ref: source }
    const { settings } = await openRole('review_agent', saved, { ...saved, ...text })
    const changed = { ...source, native_name: 'reviewer', source_path: '.codex/agents/reviewer.toml' }
    settings.set('source_ref', changed)
    vi.mocked(callOperation).mockResolvedValueOnce({
      project_id: 1, project_dir: '/project-a', source_ref: changed, fields: { developer_instructions: 'Review this.\n' },
    })
    await settings.changeHost('antigravity')
    expect(callOperation).toHaveBeenLastCalledWith('projectAgent.get', {
      project_id: 1, project_dir: '/project-a', host_key: 'codex', source_ref: changed,
    })
    expect(settings.draft.value).toMatchObject({ name: 'reviewer', instructions: 'Review this.' })
    expect(settings.canSave.value).toBe(true)
  })
  it.each(['foreign project', 'foreign folder', 'wrong file', 'unreadable', 'late', 'manual edit'] as const)('ignores a %s source read', async kind => {
    const { settings } = await openRole('delivery_agent', { source_ref: source })
    let resolve!: (value: unknown) => void
    vi.mocked(callOperation).mockReturnValueOnce(new Promise(done => { resolve = done }))
    const pending = settings.changeHost('grok')
    if (kind === 'late') await settings.changeHost('codex')
    if (kind === 'manual edit') settings.set('instructions', 'My own draft')
    resolve({
      project_id: kind === 'foreign project' ? 2 : 1, project_dir: kind === 'foreign folder' ? '/elsewhere' : '/project-a',
      source_ref: kind === 'wrong file' ? { ...source, source_path: 'other' } : source,
      capabilities: { read: kind !== 'unreadable' }, fields: { developer_instructions: 'Do not copy' },
    })
    await pending
    expect(settings.draft.value.instructions).not.toBe('Do not copy')
    if (kind === 'manual edit') expect(settings.draft.value.instructions).toBe('My own draft')
    else expect(settings.canSave.value).toBe(false)
  })
  it('blocks host-only and whitespace-only saves even on form submission', async () => {
    const { settings } = await openRole('delivery_agent', {})
    await settings.changeHost('claude-code')
    await settings.save()
    settings.set('name', 'Agent')
    settings.set('instructions', ' \n ')
    await settings.save()
    settings.set('instructions', 'Build')
    settings.set('name', ' ')
    await settings.save()
    expect(callOperation).toHaveBeenCalledTimes(2)
  })
})

describe('role defaults ownership', () => {
  it('retains each role and host draft, merges only edits and checks durable readback', async () => {
    reads()
    const { settings } = setup()
    await settings.load(); await flushPromises()
    expect(settings.draft.value.model).toBe('sonnet')
    settings.set('instructions', 'Unsaved build')
    settings.changeHost('grok'); settings.set('model', 'grok-4.7')
    settings.changeHost('claude-code')
    expect(settings.draft.value.instructions).toBe('Unsaved build')
    settings.selectRole('review_agent'); settings.set('instructions', 'Unsaved review')
    settings.selectRole('delivery_agent'); await flushPromises()
    expect(settings.draft.value.instructions).toBe('Unsaved build')
    const saved = { ...defaults, agents: { ...defaults.agents, delivery_agent: { ...defaults.agents.delivery_agent, instructions: 'Unsaved build' } } }
    vi.mocked(callOperation).mockResolvedValueOnce({ project_id: 1, data: { ...tracker(1, saved, 8), role_settings: { role: 'delivery_agent', project_dir: '/project-a', effective: { host_key: 'claude-code' } } } })
    await settings.save()
    expect(callOperation).toHaveBeenLastCalledWith('tracker.configureDelivery', {
      project_id: 1, project_dir: '/project-a', expected_revision: 7,
      role_patch: { role: 'delivery_agent', settings: { instructions: 'Unsaved build' } },
    })
    expect(settings.roleDirty.value).toBe(false)
    expect(settings.dirty.value).toBe(true) // The review draft survives the delivery save.
    expect(settings.message.value).toContain('Saved for fresh invocations')
  })
  it('retains a rejected save and requires an explicit reload before another write', async () => {
    reads(); const { settings } = setup(); await settings.load(); await flushPromises()
    settings.set('model', 'new-model')
    vi.mocked(callOperation).mockRejectedValueOnce(new Error('Stale revision'))
    await settings.save()
    expect(settings.draft.value.model).toBe('new-model')
    expect(settings.ready.value).toBe(false)
    expect(settings.message.value).toBe('')
    await settings.load(); await flushPromises()
    expect(settings.draft.value.model).toBe('new-model')
    expect(settings.ready.value).toBe(true)
  })
  it('restores the selected app after the inherited project app changes on reload', async () => {
    reads(); const { settings } = setup(); await settings.load(); await flushPromises()
    settings.set('instructions', 'Claude draft')
    settings.changeHost('grok')
    vi.mocked(callOperation).mockResolvedValueOnce({ tracker: tracker(1, { ...defaults, host_key: 'grok' }, 8) })
    await settings.load(); await flushPromises()
    settings.changeHost('claude-code')
    expect(settings.draft.value.host_key).toBe('claude-code')
    expect(settings.draft.value.instructions).toBe('Claude draft')
    settings.changeHost('')
    expect(settings.draft.value.host_key).toBeUndefined()
    expect(settings.defaults.value.host_key).toBe('grok')
  })
  it.each(['load', 'save'] as const)('discards an old project %s response and keeps its current scope unauthorized', async operation => {
    reads(); const { settings, project, directory } = setup()
    if (operation === 'save') { await settings.load(); await flushPromises(); settings.set('model', 'new-model') }
    let resolve!: (value: unknown) => void
    vi.mocked(callOperation).mockReturnValueOnce(new Promise(done => { resolve = done }))
    const pending = operation === 'save' ? settings.save() : settings.load()
    project.value = 2; directory.value = '/project-b'
    resolve(operation === 'save' ? { project_id: 1, data: tracker() } : { tracker: tracker() })
    await pending; await flushPromises()
    expect(settings.ready.value).toBe(false)
    expect(settings.message.value).toBe('')
    expect(settings.defaults.value).toEqual(operation === 'save' ? defaults : {})
  })
  it('ignores late effective-role reads and rejects foreign successful readback', async () => {
    reads(); const { settings } = setup(); await settings.load(); await flushPromises()
    let resolve!: (value: unknown) => void
    vi.mocked(callOperation).mockReturnValueOnce(new Promise(done => { resolve = done }))
    settings.selectRole('review_agent')
    settings.selectRole('main_agent'); await flushPromises()
    resolve({ project_id: 1, data: { role_settings: { role: 'review_agent', project_dir: '/project-a', effective: { model: 'old-review' } } } })
    await flushPromises()
    expect(settings.effective.value.review_agent).toBeUndefined()
    settings.set('model', 'main-model')
    vi.mocked(callOperation).mockResolvedValueOnce({ project_id: 2, data: tracker(2) })
    await settings.save()
    expect(settings.message.value).toBe('')
    expect(settings.draft.value.model).toBe('main-model')
    expect(settings.ready.value).toBe(false)
  })
})
