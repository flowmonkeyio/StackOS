import { computed, onBeforeUnmount, ref, shallowRef, type Ref } from 'vue'
import type { components } from '@/api'
import { callOperation } from '@/lib/operations'
import { ApiError, formatApiError } from '@/lib/client'
import { agentError, type AgentDefinition, type AgentSourceRef } from './useProjectAgents'

export type HarnessRole = 'delivery_agent' | 'review_agent' | 'main_agent'
export type RoleFields = Partial<components['schemas']['TaskDeliveryAgentOverride']>
type Defaults = Partial<components['schemas']['TaskDeliveryDefaults']>
type Tracker = components['schemas']['TrackerSummaryOut']
export type EffectiveRole = RoleFields & { native_settings?: Record<string, unknown>; setting_sources?: Record<string, string> }
type Receipt = { role_settings: { role: HarnessRole; effective: EffectiveRole; project_dir: string } }
const copy = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T
const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
const sameSource = (a: AgentSourceRef, b?: AgentSourceRef | null) =>
  b?.host_key === 'codex' && a.native_name === b.native_name && a.source_path === b.source_path
function roleError(cause: unknown) {
  const code = cause instanceof ApiError ? (cause.data as { code?: string } | null)?.code : null
  if (code === 'adoption_required') return 'Select a Codex project file for this role or choose another app.'
  return code === 'missing_agent_fields' || code === 'invalid_agent_settings' ? formatApiError(cause) : agentError(cause)
}
const changes = (before: RoleFields, after: RoleFields): RoleFields => Object.fromEntries(
  [...new Set([...Object.keys(before), ...Object.keys(after)])].flatMap(key => {
    const field = key as keyof RoleFields
    return same(before[field], after[field]) ? [] : [[key, after[field] ?? null]]
  }),
)

export function useRoleSettings(projectId: Ref<number>, projectDir: Ref<string>, folderReady?: Ref<boolean>) {
  const scope = ref({ project_id: projectId.value, project_dir: projectDir.value })
  const role = ref<HarnessRole>('delivery_agent')
  const defaults = ref<Defaults>({})
  const revision = ref<number | null>(null)
  const drafts = ref<Partial<Record<HarnessRole, RoleFields>>>({})
  const originals = ref<Partial<Record<HarnessRole, RoleFields>>>({})
  const effective = ref<Partial<Record<HarnessRole, EffectiveRole>>>({})
  const error = ref('')
  const effectiveError = ref('')
  const message = ref('')
  const loading = ref(false)
  const saving = ref(false)
  const checking = ref(false)
  const authorized = ref(false)
  let disposed = false
  let generation = 0
  let previewGeneration = 0
  const ownsScope = () => !disposed && scope.value.project_id === projectId.value && scope.value.project_dir === projectDir.value
  const scopeChanged = computed(() => !!scope.value.project_dir && !ownsScope())
  const ready = computed(() => folderReady?.value !== false && ownsScope() && authorized.value && revision.value !== null && !loading.value && !saving.value)
  const draft = computed<RoleFields>(() => drafts.value[role.value] ?? {})
  // After access is lost each draft is just the operator's patch, including
  // explicit nulls, never the previously authorized role snapshot.
  function editsFor(selected: HarnessRole) {
    const local = drafts.value[selected] ?? {}
    return revision.value === null ? local : changes(originals.value[selected] ?? {}, local)
  }
  const dirty = computed(() => Object.keys(drafts.value).some(key => Object.keys(editsFor(key as HarnessRole)).length > 0))
  const roleDirty = computed(() => Object.keys(editsFor(role.value)).length > 0)
  const inheritedHost = computed(() => defaults.value.host_key || (role.value === 'main_agent' ? effective.value.main_agent?.host_key : null) || 'codex')
  const hostKey = computed(() => draft.value.host_key || inheritedHost.value)
  const pendingImport = shallowRef<{ target: RoleFields; source: AgentSourceRef } | null>(null)
  const importing = computed(() => pendingImport.value?.target === draft.value)
  const canSave = computed(() => {
    if (!ready.value || !roleDirty.value || importing.value) return false
    if (role.value === 'main_agent') return true
    const { source_ref, name, instructions } = draft.value
    return hostKey.value === 'codex' ? !!source_ref && !instructions : !source_ref && !!name?.trim() && !!instructions?.trim()
  })
  const hostDrafts = new Map<string, RoleFields>()
  function saved(fields: Defaults, selected: HarnessRole): RoleFields {
    if (selected === 'main_agent') return copy(fields.main_agent ?? {})
    return copy({ ...fields[selected], ...fields.agents?.[selected] })
  }
  function rejectAuthority() { authorized.value = false; effective.value = {}; pendingImport.value = null; checking.value = false; ++previewGeneration }
  function revokeReadback() {
    rejectAuthority()
    for (const selected of Object.keys(drafts.value) as HarnessRole[]) drafts.value[selected] = editsFor(selected)
    revision.value = null
    defaults.value = {}
    originals.value = {}
    message.value = ''
  }
  function denied(cause: unknown) {
    return cause instanceof ApiError && ([401, 403, 404].includes(cause.status) ||
      (cause.data as { code?: string } | undefined)?.code === 'missing_scope')
  }
  async function checkSaved() {
    if (!ready.value) return
    const selected = role.value, request = ++previewGeneration
    const basis = revision.value
    checking.value = true; effectiveError.value = ''
    delete effective.value[selected]
    try {
      const result = await callOperation<{ data: Receipt; project_id: number }>('tracker.configureDelivery', {
        ...scope.value, expected_revision: basis, role_patch: { role: selected, settings: {} }, preview: true,
      })
      if (!ownsScope() || request !== previewGeneration || basis !== revision.value) return
      if (result.project_id !== scope.value.project_id || result.data.role_settings.role !== selected || result.data.role_settings.project_dir !== scope.value.project_dir) throw new Error('Effective settings belong to another project or role.')
      effective.value[selected] = result.data.role_settings.effective
    } catch (cause) {
      if (ownsScope() && request === previewGeneration) {
        effectiveError.value = roleError(cause)
        if (denied(cause)) revokeReadback()
      }
    } finally { if (request === previewGeneration) checking.value = false }
  }
  async function readSettings(preview: boolean) {
    if (scopeChanged.value) revokeReadback()
    if (folderReady?.value === false || !projectDir.value) return
    // Mount with the project, then bind once its first folder lookup completes.
    // Retain that identity and drafts through later failed refreshes.
    if (!scope.value.project_dir && scope.value.project_id === projectId.value) scope.value = { project_id: projectId.value, project_dir: projectDir.value }
    if (!ownsScope() || loading.value || saving.value) return
    const request = ++generation
    loading.value = true; error.value = ''; message.value = ''; rejectAuthority()
    try {
      const result = await callOperation<{ tracker: Tracker }>('tracker.get', {
        project_id: scope.value.project_id, response_mode: 'raw', task_index_only: true, include_graph: false,
      })
      if (!ownsScope() || request !== generation) return
      if (result.tracker.project_id !== scope.value.project_id || !Number.isInteger(result.tracker.rev)) {
        revokeReadback()
        throw new Error('Settings readback belongs to another project.')
      }
      const next = (result.tracker.config_json?.delivery ?? {}) as Defaults
      for (const selected of ['delivery_agent', 'review_agent', 'main_agent'] as const) {
        // An explicit reload rebases only edited fields; late reads never erase a draft.
        const edits = editsFor(selected)
        const original = saved(next, selected)
        originals.value[selected] = original
        drafts.value[selected] = { ...copy(original), ...edits }
      }
      defaults.value = next; revision.value = result.tracker.rev; authorized.value = true
    } catch (cause) {
      if (ownsScope() && request === generation) {
        if (denied(cause)) revokeReadback()
        error.value = agentError(cause)
      }
    }
    finally {
      if (request === generation) {
        loading.value = false
        if (preview) void checkSaved()
      }
    }
  }
  function load() { return readSettings(true) }
  function loadSummary() {
    // Only the closed drawer can rebind. An open draft stays pinned to its original folder.
    if (scopeChanged.value) {
      ++generation
      rejectAuthority()
      scope.value = { project_id: projectId.value, project_dir: projectDir.value }
      defaults.value = {}
      originals.value = {}
      drafts.value = {}
      revision.value = null
      hostDrafts.clear()
      loading.value = false
      error.value = ''
    }
    return readSettings(false)
  }
  function discard() {
    ++previewGeneration
    pendingImport.value = null
    checking.value = false
    effectiveError.value = ''
    message.value = ''
    drafts.value = copy(originals.value)
    hostDrafts.clear()
  }
  function selectRole(next: HarnessRole) { if (saving.value) return; role.value = next; error.value = ''; message.value = ''; void checkSaved() }
  function set(field: keyof RoleFields, value: unknown) {
    if (importing.value && (field === 'name' || field === 'instructions')) pendingImport.value = null
    const next = drafts.value[role.value] ??= {}
    Object.assign(next, { [field]: value })
    if (field === 'source_ref' && value) {
      next.name = null
      next.instructions = null
    } else if ((field === 'name' || field === 'instructions') && hostKey.value !== 'codex') {
      next.source_ref = null
    }
    if (ready.value) error.value = ''
    message.value = ''
  }
  async function importSource(source: AgentSourceRef) {
    if (!ready.value || importing.value || role.value === 'main_agent' || hostKey.value === 'codex') return
    const selected = role.value
    const request = { target: draft.value, source }
    pendingImport.value = request
    const ownsDraft = () => ready.value && pendingImport.value === request && drafts.value[selected] === request.target
    error.value = ''; message.value = ''
    try {
      const result = await callOperation<AgentDefinition>('projectAgent.get', {
        ...scope.value, host_key: 'codex', source_ref: source,
      })
      if (!ownsDraft()) return
      const instructions = result.fields?.developer_instructions?.trim()
      if (result.project_id !== scope.value.project_id || result.project_dir !== scope.value.project_dir ||
          !sameSource(source, result.source_ref) || result.capabilities?.read === false || !instructions) {
        throw new Error('Source unavailable')
      }
      drafts.value[selected] = { ...request.target, name: source.native_name, instructions, source_ref: null }
    } catch (cause) {
      if (!ownsDraft()) return
      if (denied(cause)) {
        error.value = agentError(cause)
        revokeReadback()
      } else if (role.value === selected) {
        error.value = 'Could not import this file. Choose another file or enter the name and instructions manually.'
      }
    } finally {
      if (pendingImport.value === request) pendingImport.value = null
    }
  }
  async function changeHost(host: string) {
    if (!ready.value || (draft.value.host_key || '') === host) return
    const selected = role.value, target = host || inheritedHost.value
    const source = draft.value.source_ref ?? (importing.value && !draft.value.instructions ? pendingImport.value?.source : null)
    const current = effective.value[selected]
    message.value = ''; error.value = ''
    if (target === hostKey.value) {
      if (!host) set('host_key', null)
      return
    }
    hostDrafts.set(`${selected}:${hostKey.value}`, copy(editsFor(selected)))
    const cached = hostDrafts.get(`${selected}:${target}`)
    if (cached) {
      const restored = copy({ ...originals.value[selected], ...cached })
      if (!host) delete restored.host_key
      else if ((restored.host_key || inheritedHost.value) !== target) restored.host_key = host
      drafts.value[selected] = restored
      if (source && restored.instructions == null) await importSource(source)
      return
    }
    const next: RoleFields = {
      ...draft.value, host_key: host || null, model: null, model_reasoning_effort: null, provider: null, profile: null,
    }
    if (selected !== 'main_agent') {
      next.source_ref = null
      if (target !== 'codex' && source) {
        // Only the portable role text crosses apps. A preview belongs to the
        // saved selection, which may differ from the file now in the form.
        next.name = source.native_name
        next.instructions = current?.host_key === 'codex' && sameSource(source, current.source_ref)
          ? current.instructions?.trim() : null
      }
    }
    drafts.value[selected] = next
    if (source && !next.instructions) await importSource(source)
  }
  async function save() {
    if (!canSave.value) return
    const selected = role.value, request = ++generation
    const fields = copy(draft.value)
    if (selected !== 'main_agent' && hostKey.value !== 'codex') {
      fields.name = fields.name?.trim()
      fields.instructions = fields.instructions?.trim()
    }
    const patch = changes(originals.value[selected] ?? {}, fields)
    saving.value = true; error.value = ''; message.value = ''; ++previewGeneration; checking.value = false
    try {
      const result = await callOperation<{ data: Tracker & Receipt; project_id: number }>('tracker.configureDelivery', {
        ...scope.value, expected_revision: revision.value, role_patch: { role: selected, settings: patch },
      })
      if (!ownsScope() || request !== generation) return
      if (result.project_id !== scope.value.project_id || result.data.project_id !== scope.value.project_id || result.data.role_settings.role !== selected || result.data.role_settings.project_dir !== scope.value.project_dir || !Number.isInteger(result.data.rev)) throw new Error('Save readback is unavailable. Reload and reconcile your draft.')
      const next = result.data.config_json?.delivery as Defaults | undefined
      if (!next) throw new Error('Saved role settings are unavailable.')
      const readback = saved(next, selected)
      for (const key of Object.keys(patch) as (keyof RoleFields)[]) {
        if (!same(readback[key], fields[key])) throw new Error('Saved settings differ from your draft. Reload and reconcile before retrying.')
      }
      // Patches for the other apps were relative to the previous saved role.
      for (const [key, edits] of hostDrafts) {
        if (key.startsWith(`${selected}:`)) hostDrafts.set(key, changes(readback, { ...originals.value[selected], ...edits }))
      }
      defaults.value = next; revision.value = result.data.rev
      originals.value[selected] = copy(readback); drafts.value[selected] = copy(readback)
      effective.value[selected] = result.data.role_settings.effective
      effectiveError.value = ''
      message.value = 'Saved for fresh invocations. Active and resumed sessions keep their frozen settings.'
    } catch (cause) {
      if (ownsScope() && request === generation) {
        error.value = roleError(cause)
        if (denied(cause)) revokeReadback()
        else rejectAuthority()
      }
    } finally { if (request === generation) saving.value = false }
  }
  onBeforeUnmount(() => { disposed = true; ++generation; ++previewGeneration })
  return { role, defaults, originals, discard, loadSummary, draft, effective, effectiveError, dirty, roleDirty, ready, hostKey, inheritedHost, canSave, importing, importSource, scopeChanged, loading, saving, checking, error, message, load, selectRole, set, changeHost, save }
}
