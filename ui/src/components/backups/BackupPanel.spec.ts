import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { configureBackups, createBackup, loadBackupStatus, type BackupStatus } from '@/lib/backups'
import { ApiError } from '@/lib/client'
import type { DesktopBackupResult } from '@/lib/desktop'
import BackupPanel from './BackupPanel.vue'
import LocalSetupView from '@/views/LocalSetupView.vue'

vi.mock('@/lib/backups', () => ({
  configureBackups: vi.fn(),
  createBackup: vi.fn(),
  loadBackupStatus: vi.fn(),
}))

const native = {
  status: vi.fn(),
  setupBackups: vi.fn<() => Promise<DesktopBackupResult>>(),
  openBackupFolder: vi.fn<() => Promise<DesktopBackupResult>>(),
  exportLatestBackup: vi.fn<() => Promise<DesktopBackupResult>>(),
  exportRecoveryKey: vi.fn<() => Promise<DesktopBackupResult>>(),
  restoreBackup: vi.fn<() => Promise<DesktopBackupResult>>(),
}

function fixture(patch: Partial<BackupStatus> = {}): BackupStatus {
  return {
    configured: false,
    ready: false,
    enabled: false,
    interval_hours: 24,
    keep_last: 30,
    destination: '/private/backups',
    targets: [],
    project_ids: [],
    recipient_fingerprint: null,
    last_attempt: null,
    last_success: null,
    last_error: null,
    ...patch,
  }
}

function configured(patch: Partial<BackupStatus> = {}): BackupStatus {
  return fixture({
    configured: true,
    ready: true,
    enabled: true,
    interval_hours: 6,
    keep_last: 11,
    destination: '/custom/backups',
    targets: [{ id: 'books', label: 'Books', path: '/custom/books', lock_file: null }],
    ...patch,
  })
}

function button(wrapper: VueWrapper, label: string) {
  const result = wrapper
    .findAll('button')
    .find((item) => item.text() === label || item.attributes('aria-label') === label)
  if (!result) throw new Error('Missing button: ' + label)
  return result
}

function mountPanel(options: { attachTo?: Element | string } = {}) {
  return mount(BackupPanel, { ...options, global: { stubs: { teleport: true } } })
}
async function chooseManage(wrapper: VueWrapper, label: string) {
  await button(wrapper, 'Manage').trigger('click')
  const item = wrapper.findAll('[role="menuitem"]').find(entry => entry.text() === label)
  if (!item) throw new Error('Missing Manage item: ' + label)
  await item.trigger('click')
  await flushPromises()
}
async function closePanel(wrapper: VueWrapper) {
  await button(wrapper, 'Close panel').trigger('click')
  await flushPromises()
}
function numberValues(wrapper: VueWrapper) {
  return wrapper
    .findAll('input[type="number"]')
    .map((input) => (input.element as HTMLInputElement).value)
}

function loseFocusToBody() {
  // jsdom does not drop focus when a focused button becomes disabled.
  const temporary = document.createElement('button')
  document.body.append(temporary)
  temporary.focus()
  temporary.remove()
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.mocked(loadBackupStatus).mockReset().mockResolvedValue(fixture())
  vi.mocked(configureBackups)
    .mockReset()
    .mockImplementation(async (patch) => ({ ...configured(), ...patch }))
  vi.mocked(createBackup).mockReset().mockResolvedValue()
  for (const action of Object.values(native)) {
    action
      .mockReset()
      .mockResolvedValue({ ok: true, status: 'completed', message: 'Action complete.' })
  }
  vi.stubGlobal('stackosDesktop', native)
})
afterEach(() => vi.unstubAllGlobals())

describe('local backup console', () => {
  it('retires a previous result and output path when the next native restore is cancelled', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(configured())
    native.restoreBackup
      .mockResolvedValueOnce({ ok: true, status: 'completed', message: 'Restored.', outputPath: '/old/restore' })
      .mockResolvedValueOnce({ ok: false, status: 'cancelled', message: 'Cancelled.' })
    const wrapper = mountPanel()
    await flushPromises()
    await button(wrapper, 'Restore backup').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('/old/restore')
    await button(wrapper, 'Restore backup').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="backup-feedback"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('/old/restore')
    expect(native.restoreBackup).toHaveBeenCalledTimes(2)
  })

  it('keeps a manual create pending through a real setup route round trip before status reflects it', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/setup', component: LocalSetupView }, { path: '/', component: { template: '<h1>Home</h1>' } }],
    })
    vi.mocked(loadBackupStatus).mockResolvedValue(configured())
    let finish!: () => void
    vi.mocked(createBackup).mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    await router.push('/setup')
    const wrapper = mount({ template: '<RouterView />' }, { global: { plugins: [router] } })
    await flushPromises()
    await button(wrapper, 'Back up now').trigger('click')
    await router.push('/')
    await flushPromises()
    expect(wrapper.text()).toContain('Home')
    await router.push('/setup')
    await flushPromises()
    const trigger = button(wrapper, 'Back up now')
    const blocked = trigger.attributes('disabled')
    await trigger.trigger('click')
    finish()
    await flushPromises()
    expect(createBackup).toHaveBeenCalledTimes(1)
    expect(blocked).toBeDefined()
    expect(button(wrapper, 'Back up now').attributes('disabled')).toBeUndefined()
    expect(loadBackupStatus).toHaveBeenCalledTimes(3)
  })

  it('guards a running attempt and offers explicit recovery only after a matching fresh read', async () => {
    const running = configured({ last_attempt: { started_at: new Date().toISOString(), status: 'running' } })
    vi.mocked(loadBackupStatus)
      .mockResolvedValueOnce(configured({ last_attempt: { started_at: '2026-12-14T10:00:00Z', status: 'running' } }))
      .mockResolvedValueOnce(running)
      .mockResolvedValueOnce(running)
      .mockResolvedValue(configured())
    const wrapper = mountPanel()
    await flushPromises()
    expect(wrapper.text()).toContain('In progress')
    await button(wrapper, 'Back up now').trigger('click')
    await flushPromises()
    expect(createBackup).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('Retry interrupted backup')
    await button(wrapper, 'Refresh backups').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('Retry interrupted backup')
    await button(wrapper, 'Refresh backups').trigger('click')
    await flushPromises()
    expect(button(wrapper, 'Back up now').attributes('disabled')).toBeDefined()
    await button(wrapper, 'Retry interrupted backup').trigger('click')
    await flushPromises()
    expect(createBackup).toHaveBeenCalledTimes(1)
    expect(button(wrapper, 'Back up now').attributes('disabled')).toBeUndefined()
  })

  it('marks a failed refresh as stale, retries in place and clears private facts after denial', async () => {
    const snapshot = configured({
      last_success: { path: '/custom/backups/receipt.sbak', created_at: '2026-10-13T10:00:00Z' },
    })
    vi.mocked(loadBackupStatus)
      .mockResolvedValueOnce(snapshot)
      .mockRejectedValueOnce(new ApiError('Offline', 503, null))
      .mockResolvedValueOnce(snapshot)
      .mockRejectedValueOnce(new ApiError('Forbidden', 403, null))
    const wrapper = mountPanel()
    expect(wrapper.get('[role="status"]').text()).toMatch(/Checking backup/)
    await flushPromises()
    const primary = button(wrapper, 'Back up now').element
    expect(wrapper.text()).toContain('receipt.sbak')
    await button(wrapper, 'Refresh backups').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('Last checked')
    expect(wrapper.text()).toContain('receipt.sbak')
    expect(button(wrapper, 'Export backup').attributes('disabled')).toBeDefined()
    expect(button(wrapper, 'Back up now').attributes('disabled')).toBeDefined()
    await button(wrapper, 'Retry').trigger('click')
    await flushPromises()
    expect(button(wrapper, 'Back up now').element).toBe(primary)
    expect(button(wrapper, 'Export backup').attributes('disabled')).toBeUndefined()
    await button(wrapper, 'Refresh backups').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toMatch(/receipt.sbak|custom\/backups|Books/)
    expect(wrapper.get('[role="alert"]').text()).toContain('access')
    expect(createBackup).not.toHaveBeenCalled()
    expect(native.exportLatestBackup).not.toHaveBeenCalled()
  })

  it('guards a dirty settings drawer through Escape, cancellation and discard', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(configured())
    const wrapper = mountPanel({ attachTo: document.body })
    await flushPromises()
    await chooseManage(wrapper, 'Backup settings')
    await wrapper.get('input[type="number"]').setValue('12')
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(wrapper.findAll('[role="dialog"]')).toHaveLength(2)
    await button(wrapper, 'Keep editing').trigger('click')
    expect(numberValues(wrapper)).toEqual(['12', '11'])
    await closePanel(wrapper)
    await button(wrapper, 'Discard changes').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    await chooseManage(wrapper, 'Backup settings')
    expect(numberValues(wrapper)).toEqual(['6', '11'])
    expect(configureBackups).not.toHaveBeenCalled()
  })

  it('keeps a pending save in its drawer and rejects concurrent dismissal and submit', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(configured())
    let finish!: (value: BackupStatus) => void
    vi.mocked(configureBackups).mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    const wrapper = mountPanel()
    await flushPromises()
    await chooseManage(wrapper, 'Backup settings')
    await wrapper.get('input[type="number"]').setValue('12')
    await wrapper.get('form').trigger('submit')
    await wrapper.get('form').trigger('submit')
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(configureBackups).toHaveBeenCalledTimes(1)
    expect(wrapper.get('[role="dialog"] [role="status"]').text()).toContain('Saving backup settings')
    finish(configured({ interval_hours: 12 }))
    await flushPromises()
    expect(wrapper.get('[role="dialog"]').text()).toContain('Backup settings saved.')
  })

  it('retains partial native setup guidance even if the following status check fails', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValueOnce(fixture()).mockRejectedValueOnce(new Error('Offline'))
    native.setupBackups.mockResolvedValueOnce({
      ok: false, status: 'partial', message: 'Keep the recovery key. The first backup did not finish.',
    })
    const wrapper = mountPanel()
    await flushPromises()
    await button(wrapper, 'Enable backups').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Keep the recovery key')
    expect(wrapper.text()).toContain('Offline')
    expect(button(wrapper, 'Enable backups').attributes('disabled')).toBeDefined()
  })

  it('opening an existing custom policy only reads status', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(configured())
    const wrapper = mountPanel()
    await flushPromises()
    await chooseManage(wrapper, 'Backup settings')
    expect(loadBackupStatus).toHaveBeenCalledTimes(1)
    expect(configureBackups).not.toHaveBeenCalled()
    expect(createBackup).not.toHaveBeenCalled()
    for (const action of Object.values(native)) expect(action).not.toHaveBeenCalled()
    expect(numberValues(wrapper)).toEqual(['6', '11'])
    expect(wrapper.text()).toContain('/custom/backups')
    expect(wrapper.text()).not.toContain('Enable backups')
    await closePanel(wrapper)
    await chooseManage(wrapper, 'Included data and history')
    expect(wrapper.text()).toContain('Books')
    expect(configureBackups).not.toHaveBeenCalled()
  })

  it('unchanged settings do not write an existing policy', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(configured())
    const wrapper = mountPanel()
    await flushPromises()
    await chooseManage(wrapper, 'Backup settings')
    expect(button(wrapper, 'Save backup settings').attributes('disabled')).toBeDefined()
    await wrapper.get('form').trigger('submit')
    expect(configureBackups).not.toHaveBeenCalled()
  })

  it('schedule-only edits do not resubmit enabled or other policy fields', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(configured({ interval_hours: 24 }))
    const wrapper = mountPanel()
    await flushPromises()
    await chooseManage(wrapper, 'Backup settings')
    await wrapper.get('input[type="number"]').setValue('6')
    await wrapper.get('form').trigger('submit')
    expect(configureBackups).toHaveBeenCalledWith({ interval_hours: 6 })
  })

  it('requires explicit save for enable/disable and preserves external coverage', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(configured())
    const wrapper = mountPanel()
    await flushPromises()
    await chooseManage(wrapper, 'Backup settings')
    await wrapper.get('input[type="checkbox"]').setValue(false)
    expect(configureBackups).not.toHaveBeenCalled()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(configureBackups).toHaveBeenCalledWith({ enabled: false })
    expect(wrapper.get('[aria-label="Backup status"] .ui-badge').text()).toBe('Paused')
    expect(wrapper.text()).toContain('Backup settings saved.')
    expect(numberValues(wrapper)).toEqual(['6', '11'])
    await wrapper.get('input[type="checkbox"]').setValue(true)
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(configureBackups).toHaveBeenLastCalledWith({ enabled: true })
  })

  it('sends only the disable when unchanged coverage has become unsafe', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(
      configured({
        ready: false,
        last_error: {
          code: 'unsafe_path',
          message: 'A backup path is unsafe.',
          next_action: 'Check backup configuration.',
        },
      }),
    )
    const wrapper = mountPanel()
    await flushPromises()
    expect(button(wrapper, 'Back up now').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('A backup path is unsafe.')
    await chooseManage(wrapper, 'Backup settings')
    await wrapper.get('input[type="checkbox"]').setValue(false)
    await wrapper.get('form').trigger('submit')
    expect(configureBackups).toHaveBeenCalledWith({ enabled: false })
  })

  it('saves simultaneous explicit changes and validates limits', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(configured())
    const wrapper = mountPanel()
    await flushPromises()
    await chooseManage(wrapper, 'Backup settings')
    const numbers = wrapper.findAll('input[type="number"]')
    await numbers[0].setValue('0')
    await wrapper.get('form').trigger('submit')
    expect(wrapper.get('[role="alert"]').text()).toContain('1–168 hours')
    expect(configureBackups).not.toHaveBeenCalled()
    await numbers[0].setValue('12')
    await numbers[1].setValue('7')
    await wrapper.get('input[type="checkbox"]').setValue(false)
    await wrapper.get('form').trigger('submit')
    expect(configureBackups).toHaveBeenCalledWith({
      enabled: false,
      interval_hours: 12,
      keep_last: 7,
    })
  })

  it('retains entered settings when saving fails', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(configured())
    vi.mocked(configureBackups).mockRejectedValue(new Error('Settings could not be saved.'))
    const wrapper = mountPanel()
    await flushPromises()
    await chooseManage(wrapper, 'Backup settings')
    await wrapper.get('input[type="number"]').setValue('12')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('Settings could not be saved.')
    expect(numberValues(wrapper)).toEqual(['12', '11'])
    expect(button(wrapper, 'Save backup settings').attributes('disabled')).toBeUndefined()
  })

  it('waits for status, then offers native setup and restore without key fields or commands', async () => {
    const wrapper = mountPanel()
    expect(wrapper.find('.ui-skeleton').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('Enable backups')
    await flushPromises()
    expect(button(wrapper, 'Enable backups').attributes('disabled')).toBeUndefined()
    expect(button(wrapper, 'Restore backup').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('textarea').exists()).toBe(false)
    expect(wrapper.find('input').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('stackos backups')
    expect(wrapper.text()).not.toContain('PUBLIC KEY')
    expect(configureBackups).not.toHaveBeenCalled()
    expect(native.setupBackups).not.toHaveBeenCalled()
  })

  it('withholds the Restore action until the first status read settles', async () => {
    let finish!: (value: BackupStatus) => void
    vi.mocked(loadBackupStatus).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    const wrapper = mountPanel()
    expect(wrapper.findAll('button').some((control) => control.text() === 'Restore backup')).toBe(
      false,
    )
    expect(wrapper.find('.ui-skeleton').exists()).toBe(true)
    finish(configured())
    await flushPromises()
    expect(button(wrapper, 'Restore backup').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('.ui-skeleton').exists()).toBe(false)
    expect(native.restoreBackup).not.toHaveBeenCalled()
  })

  it('preserves loaded content and button identity while refreshing', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValueOnce(configured())
    let finish!: (value: BackupStatus) => void
    vi.mocked(loadBackupStatus).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    const wrapper = mountPanel()
    await flushPromises()
    const backupButton = button(wrapper, 'Back up now').element
    const restoreButton = button(wrapper, 'Restore backup').element
    await button(wrapper, 'Refresh backups').trigger('click')
    expect(wrapper.find('.ui-skeleton').exists()).toBe(false)
    expect(button(wrapper, 'Back up now').element).toBe(backupButton)
    expect(button(wrapper, 'Restore backup').element).toBe(restoreButton)
    expect(button(wrapper, 'Back up now').attributes('disabled')).toBeDefined()
    expect(wrapper.get('.cadence p').text()).toBe('Every 6 hours')
    expect(wrapper.get('.cadence span').text()).toBe('Keep 11 scheduled backups')
    expect(wrapper.text()).toContain('/custom/backups')
    finish(configured())
    await flushPromises()
    expect(button(wrapper, 'Back up now').element).toBe(backupButton)
    expect(button(wrapper, 'Back up now').attributes('disabled')).toBeUndefined()
    expect(configureBackups).not.toHaveBeenCalled()
    expect(createBackup).not.toHaveBeenCalled()
  })

  it('runs native setup without renderer arguments or duplicate first backup', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValueOnce(fixture()).mockResolvedValue(configured())
    const wrapper = mountPanel()
    await flushPromises()
    await button(wrapper, 'Enable backups').trigger('click')
    await flushPromises()
    expect(native.setupBackups).toHaveBeenCalledTimes(1)
    expect(native.setupBackups).toHaveBeenCalledWith()
    expect(configureBackups).not.toHaveBeenCalled()
    expect(createBackup).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('Enable backups')
    expect(button(wrapper, 'Back up now').exists()).toBe(true)
    expect(wrapper.get('.cadence p').text()).toBe('Every 6 hours')
    expect(wrapper.get('.cadence span').text()).toBe('Keep 11 scheduled backups')
  })

  it('keeps a cancelled first-time setup quiet without reloading or changing policy', async () => {
    native.setupBackups.mockResolvedValue({ ok: false, status: 'cancelled', message: 'Cancelled.' })
    const wrapper = mountPanel()
    await flushPromises()
    await button(wrapper, 'Enable backups').trigger('click')
    await flushPromises()
    expect(loadBackupStatus).toHaveBeenCalledTimes(1)
    expect(configureBackups).not.toHaveBeenCalled()
    expect(createBackup).not.toHaveBeenCalled()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.find('[role="status"]').exists()).toBe(false)
    expect(button(wrapper, 'Enable backups').attributes('disabled')).toBeUndefined()
  })

  it('reloads partial setup and retries only ordinary backup creation', async () => {
    native.setupBackups.mockResolvedValue({
      ok: false,
      status: 'partial',
      message: 'Backups are set up, but the first backup failed.',
    })
    vi.mocked(loadBackupStatus).mockResolvedValueOnce(fixture()).mockResolvedValue(configured())
    const wrapper = mountPanel()
    await flushPromises()
    await button(wrapper, 'Enable backups').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="status"]').text()).toContain('first backup failed')
    expect(wrapper.text()).not.toContain('Enable backups')
    await button(wrapper, 'Back up now').trigger('click')
    await flushPromises()
    expect(createBackup).toHaveBeenCalledTimes(1)
    expect(createBackup).toHaveBeenCalledWith()
    expect(native.setupBackups).toHaveBeenCalledTimes(1)
    expect(configureBackups).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Encrypted backup created.')
  })

  it('reloads a failed setup so concurrent existing configuration stays authoritative', async () => {
    native.setupBackups.mockResolvedValue({
      ok: false,
      status: 'failed',
      message: 'Backups are already configured.',
      code: 'already_configured',
    })
    vi.mocked(loadBackupStatus).mockResolvedValueOnce(fixture()).mockResolvedValue(configured())
    const wrapper = mountPanel()
    await flushPromises()
    await button(wrapper, 'Enable backups').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('already configured')
    expect(wrapper.text()).not.toContain('Enable backups')
    expect(wrapper.get('.cadence p').text()).toBe('Every 6 hours')
    expect(wrapper.get('.cadence span').text()).toBe('Keep 11 scheduled backups')
    expect(configureBackups).not.toHaveBeenCalled()
  })

  it('prevents another setup when status cannot be refreshed after partial success', async () => {
    native.setupBackups.mockResolvedValue({
      ok: false,
      status: 'partial',
      message: 'First backup failed.',
    })
    vi.mocked(loadBackupStatus)
      .mockResolvedValueOnce(fixture())
      .mockRejectedValue(new Error('Status unavailable.'))
    const wrapper = mountPanel()
    await flushPromises()
    await button(wrapper, 'Enable backups').trigger('click')
    await flushPromises()
    expect(button(wrapper, 'Enable backups').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[role="alert"]').text()).toContain('Status unavailable.')
    expect(native.setupBackups).toHaveBeenCalledTimes(1)
  })

  it('disables concurrent work while native dialogs are open', async () => {
    let finish!: (value: DesktopBackupResult) => void
    native.setupBackups.mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    const wrapper = mountPanel()
    await flushPromises()
    await button(wrapper, 'Enable backups').trigger('click')
    expect(wrapper.get('[role="status"]').text()).toContain('desktop window')
    for (const item of wrapper.findAll('button')) expect(item.attributes('disabled')).toBeDefined()
    await button(wrapper, 'Enable backups').trigger('click')
    expect(native.setupBackups).toHaveBeenCalledTimes(1)
    finish({ ok: false, status: 'cancelled', message: 'Cancelled.' })
    await flushPromises()
    expect(button(wrapper, 'Restore backup').attributes('disabled')).toBeUndefined()
  })

  it.each([
    ['Open backup folder', 'openBackupFolder'],
    ['Export backup', 'exportLatestBackup'],
    ['Export key', 'exportRecoveryKey'],
    ['Restore backup', 'restoreBackup'],
  ] as const)('invokes %s with no file, key or command arguments', async (label, action) => {
    vi.mocked(loadBackupStatus).mockResolvedValue(
      configured({
        last_success: { path: '/custom/backups/latest.sbak', created_at: '2026-10-13T10:00:00Z' },
      }),
    )
    native[action].mockResolvedValue({
      ok: true,
      status: 'completed',
      message: 'Saved.',
      outputPath: '/chosen/output',
    })
    const wrapper = mountPanel()
    await flushPromises()
    if (label === 'Open backup folder') await chooseManage(wrapper, label)
    else await button(wrapper, label).trigger('click')
    await flushPromises()
    expect(native[action]).toHaveBeenCalledTimes(1)
    expect(native[action]).toHaveBeenCalledWith()
    expect(wrapper.get('[role="status"]').text()).toContain('/chosen/output')
    expect(configureBackups).not.toHaveBeenCalled()
    expect(loadBackupStatus).toHaveBeenCalledTimes(1)
  })

  it('keeps native recovery out of a dirty drawer and preserves the policy on cancellation', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(configured())
    native.restoreBackup.mockResolvedValue({
      ok: false,
      status: 'cancelled',
      message: 'Cancelled.',
    })
    const wrapper = mountPanel()
    await flushPromises()
    await chooseManage(wrapper, 'Backup settings')
    await wrapper.get('input[type="number"]').setValue('12')
    await closePanel(wrapper)
    await button(wrapper, 'Restore backup').trigger('click')
    await flushPromises()
    expect(native.restoreBackup).not.toHaveBeenCalled()
    expect(numberValues(wrapper)).toEqual(['12', '11'])
    await button(wrapper, 'Discard changes').trigger('click')
    await flushPromises()
    await button(wrapper, 'Restore backup').trigger('click')
    await flushPromises()
    expect(native.restoreBackup).toHaveBeenCalledTimes(1)
    await chooseManage(wrapper, 'Backup settings')
    expect(numberValues(wrapper)).toEqual(['6', '11'])
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(loadBackupStatus).toHaveBeenCalledTimes(1)
    expect(configureBackups).not.toHaveBeenCalled()
  })

  it('does not offer export of an absent successful archive', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(configured())
    const wrapper = mountPanel()
    await flushPromises()
    expect(button(wrapper, 'Export backup').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('No successful backup yet')
  })

  it('displays native failure without exposing rejected bridge details', async () => {
    native.restoreBackup.mockRejectedValue(
      new Error('Private diagnostic must stay in native process.'),
    )
    const wrapper = mountPanel()
    await flushPromises()
    await button(wrapper, 'Restore backup').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('The desktop action did not finish.')
    expect(wrapper.text()).not.toContain('Private diagnostic')
  })

  it('keeps safe backup and settings controls available in a browser', async () => {
    vi.stubGlobal('stackosDesktop', undefined)
    vi.mocked(loadBackupStatus).mockResolvedValue(configured({ enabled: false }))
    const wrapper = mountPanel()
    await flushPromises()
    expect(wrapper.text()).toContain('Open the StackOS desktop app')
    expect(button(wrapper, 'Restore backup').attributes('disabled')).toBeDefined()
    expect(button(wrapper, 'Export key').attributes('disabled')).toBeDefined()
    expect(button(wrapper, 'Back up now').attributes('disabled')).toBeUndefined()
    await button(wrapper, 'Back up now').trigger('click')
    await flushPromises()
    expect(createBackup).toHaveBeenCalledTimes(1)
    expect(createBackup).toHaveBeenCalledWith()
    expect(native.setupBackups).not.toHaveBeenCalled()
  })

  it('explains updates for a desktop bridge missing the new methods', async () => {
    vi.stubGlobal('stackosDesktop', { status: native.status })
    const wrapper = mountPanel()
    await flushPromises()
    expect(wrapper.text()).toContain('Update the StackOS desktop app')
    expect(button(wrapper, 'Enable backups').attributes('disabled')).toBeDefined()
    expect(button(wrapper, 'Restore backup').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })

  it('shows status errors and allows recovery without a configured installation', async () => {
    vi.mocked(loadBackupStatus).mockRejectedValueOnce(new Error('Local console unavailable'))
    const wrapper = mountPanel()
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('Local console unavailable')
    expect(wrapper.find('.ui-skeleton').exists()).toBe(false)
    expect(wrapper.get('[aria-label="Backup status"]').text()).not.toContain(
      'Checking backup status',
    )
    expect(wrapper.get('[aria-label="Backup status"]').text()).toContain(
      'Backup status unavailable',
    )
    expect(wrapper.text()).not.toContain('Enable backups')
    expect(button(wrapper, 'Restore backup').attributes('disabled')).toBeUndefined()
    await button(wrapper, 'Refresh backups').trigger('click')
    await flushPromises()
    expect(button(wrapper, 'Enable backups').exists()).toBe(true)
  })

  it('shows completed recovery after a status error while retaining unavailable status', async () => {
    vi.mocked(loadBackupStatus).mockRejectedValueOnce(new Error('Earlier status read failed.'))
    native.restoreBackup.mockResolvedValue({
      ok: true,
      status: 'completed',
      message: 'Recovered successfully.',
      outputPath: '/chosen/recovered',
    })
    const wrapper = mountPanel()
    await flushPromises()
    await button(wrapper, 'Restore backup').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="status"]').text()).toContain('Recovered successfully.')
    expect(wrapper.get('[role="status"]').text()).toContain('/chosen/recovered')
    expect(wrapper.get('h2').text()).toBe('Backup status unavailable')
    expect(wrapper.text()).toContain('Current backup status is unavailable.')
    expect(wrapper.text()).not.toContain('Earlier status read failed.')
    expect(loadBackupStatus).toHaveBeenCalledTimes(1)
    expect(configureBackups).not.toHaveBeenCalled()
  })

  it('retains a status error when recovery is cancelled', async () => {
    vi.mocked(loadBackupStatus).mockRejectedValueOnce(new Error('Earlier status read failed.'))
    native.restoreBackup.mockResolvedValue({
      ok: false,
      status: 'cancelled',
      message: 'Cancelled.',
    })
    const wrapper = mountPanel()
    await flushPromises()
    await button(wrapper, 'Restore backup').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('Earlier status read failed.')
    expect(wrapper.find('[role="status"]').exists()).toBe(false)
    expect(loadBackupStatus).toHaveBeenCalledTimes(1)
  })

  it('preserves the primary button and restores focus when setup becomes configured', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValueOnce(fixture()).mockResolvedValue(configured())
    const wrapper = mountPanel({ attachTo: document.body })
    await flushPromises()
    const trigger = button(wrapper, 'Enable backups')
    const element = trigger.element as HTMLButtonElement
    element.focus()
    await trigger.trigger('click')
    await flushPromises()
    expect(button(wrapper, 'Back up now').element).toBe(element)
    expect(document.activeElement).toBe(element)
    expect(element.disabled).toBe(false)
  })

  it('does not steal focus when setup becomes configured while another control is selected', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValueOnce(fixture()).mockResolvedValue(configured())
    let finish!: (value: DesktopBackupResult) => void
    native.setupBackups.mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    const wrapper = mountPanel({ attachTo: document.body })
    await flushPromises()
    const trigger = button(wrapper, 'Enable backups')
    ;(trigger.element as HTMLButtonElement).focus()
    await trigger.trigger('click')
    const other = document.createElement('button')
    document.body.append(other)
    other.focus()
    finish({ ok: true, status: 'completed', message: 'Backups enabled.' })
    await flushPromises()
    expect(document.activeElement).toBe(other)
    expect(button(wrapper, 'Back up now').exists()).toBe(true)
    other.remove()
  })

  it.each(['completed', 'partial'] as const)(
    'keeps selected-image controls and their nodes through setup %s',
    async (resultStatus) => {
      vi.mocked(loadBackupStatus).mockResolvedValueOnce(fixture()).mockResolvedValue(configured())
      let finish!: (value: DesktopBackupResult) => void
      native.setupBackups.mockImplementation(
        () =>
          new Promise((resolve) => {
            finish = resolve
          }),
      )
      const wrapper = mountPanel()
      await flushPromises()
      const primary = button(wrapper, 'Enable backups').element
      const retained = ['Restore backup', 'Refresh backups'].map(
        label => ({ label, element: button(wrapper, label).element }),
      )
      const assertLayout = () => {
        const header = wrapper.get('.ui-page-header').element
        expect(header.contains(primary)).toBe(true)
        for (const item of retained) {
          expect(header.contains(item.element)).toBe(true)
          expect(button(wrapper, item.label).element).toBe(item.element)
        }
        expect(wrapper.find('.ui-card').exists()).toBe(false)
        expect(wrapper.find('details').exists()).toBe(false)
      }
      assertLayout()
      expect(wrapper.get('[aria-label="Backup status"]').text()).toContain('Save your recovery key separately')
      expect(wrapper.find('[aria-label="Recovery files"]').exists()).toBe(false)
      await button(wrapper, 'Enable backups').trigger('click')
      assertLayout()
      expect(wrapper.find('[aria-label="Recovery files"]').exists()).toBe(false)
      finish({ ok: resultStatus === 'completed', status: resultStatus, message: 'Setup result.' })
      await flushPromises()
      expect(button(wrapper, 'Back up now').element).toBe(primary)
      assertLayout()
      const files = wrapper.get('section[aria-label="Recovery files"]')
      expect(files.element.contains(button(wrapper, 'Export backup').element)).toBe(true)
      expect(files.element.contains(button(wrapper, 'Export key').element)).toBe(true)
      expect(wrapper.get('[aria-label="Backup status"]').element.contains(button(wrapper, 'Manage').element)).toBe(true)
      const feedback = wrapper.get('[data-test="backup-feedback"]').element
      expect(feedback.compareDocumentPosition(primary) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy()
    },
  )

  it('shows the current cadence and keeps the header ahead of action feedback', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(configured())
    const wrapper = mountPanel()
    await flushPromises()
    expect(wrapper.get('h1').text()).toBe('Backups')
    const status = wrapper.get('section[aria-label="Backup status"]')
    expect(status.get('h2').text()).toBe('Automatic backups')
    expect(status.get('.ui-badge').text()).toBe('On')
    expect(status.get('.cadence p').text()).toBe('Every 6 hours')
    expect(status.get('.cadence span').text()).toBe('Keep 11 scheduled backups')
    const buttons = wrapper.get('.ui-page-header').findAll('button')
    await button(wrapper, 'Back up now').trigger('click')
    await flushPromises()
    const feedback = wrapper.get('[data-test="backup-feedback"]').element
    for (const control of buttons) {
      expect(feedback.compareDocumentPosition(control.element) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy()
    }
  })
  it.each([
    ['ArrowDown', 'Backup settings'],
    ['End', 'Included data and history'],
  ])('opens %s menu selection by keyboard and returns focus on Escape', async (key, title) => {
    vi.mocked(loadBackupStatus).mockResolvedValue(configured())
    const wrapper = mountPanel({ attachTo: document.body })
    await flushPromises()
    const manageButton = button(wrapper, 'Manage')
    ;(manageButton.element as HTMLButtonElement).focus()
    await manageButton.trigger('click')
    expect(manageButton.attributes('aria-expanded')).toBe('true')
    const anchor = wrapper.get<HTMLElement>('.ui-dropdown').element
    const menu = wrapper.get<HTMLElement>('[role="menu"]').element
    vi.spyOn(anchor, 'getBoundingClientRect').mockReturnValue(new DOMRect(380, 300, 100, 38))
    vi.spyOn(menu, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 180, 120))
    window.dispatchEvent(new Event('resize'))
    await flushPromises()
    expect(menu.style.position).toBe('fixed')
    expect(parseFloat(menu.style.top) + 120 + 4).toBe(300)
    expect(parseFloat(menu.style.left) + 180).toBe(480)
    document.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }))
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    await flushPromises()
    expect(wrapper.get('[role="dialog"]').text()).toContain(title)
    expect(manageButton.attributes('aria-expanded')).toBe('false')
    expect(document.activeElement).toBe(button(wrapper, 'Close panel').element)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(document.activeElement).toBe(manageButton.element)
    expect(configureBackups).not.toHaveBeenCalled()
  })

  it.each([
    ['completed', 'panel'],
    ['failed', 'panel'],
    ['completed', 'body'],
    ['failed', 'body'],
  ] as const)(
    'keeps settings focus inside the panel after a save is %s with focus on %s',
    async (outcome, focus) => {
      vi.mocked(loadBackupStatus).mockResolvedValue(configured())
      let finish!: (value: BackupStatus) => void
      let fail!: (reason: Error) => void
      vi.mocked(configureBackups).mockImplementation(
        () =>
          new Promise((resolve, reject) => {
            finish = resolve
            fail = reject
          }),
      )
      const wrapper = mountPanel({ attachTo: document.body })
      await flushPromises()
      await chooseManage(wrapper, 'Backup settings')
      await wrapper.get('input[type="number"]').setValue('12')
      const saveButton = button(wrapper, 'Save backup settings').element as HTMLButtonElement
      saveButton.focus()
      expect(document.activeElement).toBe(saveButton)
      const original = wrapper.get('[role="dialog"]').element
      wrapper
        .get('form')
        .element.dispatchEvent(
          new SubmitEvent('submit', { bubbles: true, cancelable: true, submitter: saveButton }),
        )
      await flushPromises()
      expect(configureBackups).toHaveBeenCalledTimes(1)
      expect(saveButton.isConnected).toBe(true)
      expect(original).toBe(wrapper.get('[role="dialog"]').element)
      expect(wrapper.findAll('[role="dialog"]')).toHaveLength(1)
      expect(document.activeElement).toBe(original)
      if (focus === 'body') loseFocusToBody()
      if (outcome === 'completed') finish(configured({ interval_hours: 12 }))
      else fail(new Error('Could not save this schedule.'))
      await flushPromises()

      expect(wrapper.get('[role="dialog"]').element.contains(document.activeElement)).toBe(true)
      if (outcome === 'completed') {
        expect(saveButton.disabled).toBe(true)
        expect(document.activeElement).toBe(wrapper.get('input[type="checkbox"]').element)
        expect(wrapper.get('[role="dialog"]').text()).toContain('Backup settings saved.')
      } else {
        expect(document.activeElement).toBe(saveButton)
        expect(numberValues(wrapper)).toEqual(['12', '11'])
      }
    },
  )

  it('does not steal focus from another settings control after a successful save', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(configured())
    let finish!: (value: BackupStatus) => void
    vi.mocked(configureBackups).mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    const wrapper = mountPanel({ attachTo: document.body })
    await flushPromises()
    await chooseManage(wrapper, 'Backup settings')
    await wrapper.get('input[type="number"]').setValue('12')
    ;(button(wrapper, 'Save backup settings').element as HTMLButtonElement).focus()
    await wrapper.get('form').trigger('submit')
    const close = button(wrapper, 'Close panel').element as HTMLButtonElement
    close.focus()
    finish(configured({ interval_hours: 12 }))
    await flushPromises()
    expect(document.activeElement).toBe(close)
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
  })

  it('restores Manage focus when opening the backup folder finishes', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(configured())
    let finish!: (value: DesktopBackupResult) => void
    native.openBackupFolder.mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    const wrapper = mountPanel({ attachTo: document.body })
    await flushPromises()
    const manageButton = button(wrapper, 'Manage').element
    await chooseManage(wrapper, 'Open backup folder')
    loseFocusToBody()
    finish({ ok: true, status: 'completed', message: 'Folder opened.' })
    await flushPromises()
    expect(document.activeElement).toBe(manageButton)
    expect(native.openBackupFolder).toHaveBeenCalledWith()
  })

  it.each(['completed', 'cancelled', 'failed'] as const)(
    'restores the initiating control after native %s',
    async (resultStatus) => {
      let finish!: (value: DesktopBackupResult) => void
      native.restoreBackup.mockImplementation(
        () =>
          new Promise((resolve) => {
            finish = resolve
          }),
      )
      const wrapper = mountPanel({ attachTo: document.body })
      await flushPromises()
      const trigger = button(wrapper, 'Restore backup')
      const element = trigger.element as HTMLButtonElement
      element.focus()
      await trigger.trigger('click')
      // Browsers drop focus when the initiating native button becomes disabled.
      loseFocusToBody()
      expect(document.activeElement).toBe(document.body)
      finish({ ok: resultStatus === 'completed', status: resultStatus, message: 'Safe result.' })
      await flushPromises()
      expect(document.activeElement).toBe(element)
      expect(element.disabled).toBe(false)
    },
  )

  it('restores focus after backup creation and status reload', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(configured())
    let finish!: () => void
    vi.mocked(createBackup).mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    const wrapper = mountPanel({ attachTo: document.body })
    await flushPromises()
    const trigger = button(wrapper, 'Back up now')
    const element = trigger.element as HTMLButtonElement
    element.focus()
    await trigger.trigger('click')
    loseFocusToBody()
    finish()
    await flushPromises()
    expect(document.activeElement).toBe(element)
    expect(loadBackupStatus).toHaveBeenCalledTimes(2)
  })

  it('does not steal focus when the user selects another control during an action', async () => {
    let finish!: (value: DesktopBackupResult) => void
    native.restoreBackup.mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    const wrapper = mountPanel({ attachTo: document.body })
    await flushPromises()
    const trigger = button(wrapper, 'Restore backup')
    ;(trigger.element as HTMLButtonElement).focus()
    await trigger.trigger('click')
    const other = document.createElement('button')
    document.body.append(other)
    other.focus()
    finish({ ok: false, status: 'cancelled', message: 'Cancelled.' })
    await flushPromises()
    expect(document.activeElement).toBe(other)
    other.remove()
  })

  it('retains the previous successful archive when a new backup fails', async () => {
    vi.mocked(loadBackupStatus).mockResolvedValue(
      configured({
        last_success: { created_at: '2026-10-13T10:00:00Z', path: '/custom/backups/good.sbak' },
      }),
    )
    vi.mocked(createBackup).mockRejectedValue(new Error('Writer is busy.'))
    const wrapper = mountPanel()
    await flushPromises()
    await button(wrapper, 'Back up now').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('Writer is busy.')
    await chooseManage(wrapper, 'Included data and history')
    expect(wrapper.text()).toContain('good.sbak')
    expect(native.setupBackups).not.toHaveBeenCalled()
  })

  it('shows automatic project coverage and does not misreport failed inspection as absent files', async () => {
    vi.mocked(loadBackupStatus)
      .mockResolvedValueOnce(configured({ project_ids: [1, 2] }))
      .mockResolvedValue(configured({ project_ids: null }))
    const wrapper = mountPanel()
    await flushPromises()
    await chooseManage(wrapper, 'Included data and history')
    expect(wrapper.text()).toContain(
      'Project Finance records, invoices, receipts and reports are included automatically.',
    )
    expect(wrapper.text()).toContain('Covered project IDs: 1, 2.')
    await closePanel(wrapper)
    await button(wrapper, 'Refresh backups').trigger('click')
    await flushPromises()
    await chooseManage(wrapper, 'Included data and history')
    expect(wrapper.text()).toContain('Project coverage could not be verified.')
    expect(wrapper.text()).not.toContain('No managed project files are present yet.')
  })
})
