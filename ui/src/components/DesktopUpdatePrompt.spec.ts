import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

import DesktopUpdatePrompt from './DesktopUpdatePrompt.vue'
import UiDialog from './ui/UiDialog.vue'
import UiSidePanel from './ui/UiSidePanel.vue'

describe('DesktopUpdatePrompt', () => {
  afterEach(() => {
    Reflect.deleteProperty(window, 'stackosDesktop')
    window.localStorage.clear()
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  it('does not render or call desktop update APIs in a browser session', async () => {
    const wrapper = mount(DesktopUpdatePrompt)
    await flushPromises()

    expect(wrapper.find('button').exists()).toBe(false)
  })

  it('defers behind nested modal owners while polling, then resumes with current progress', async () => {
    vi.useFakeTimers()
    const progress = (percent: number) => ({
      enabled: true, status: 'downloading', updateInfo: { version: '1.1' }, progress: { percent },
    })
    const updateState = vi.fn().mockResolvedValueOnce(progress(42)).mockResolvedValue(progress(91.8))
    Object.defineProperty(window, 'stackosDesktop', {
      configurable: true,
      value: { status: vi.fn(), updateState },
    })
    const wrapper = mount(DesktopUpdatePrompt, { attachTo: document.body })
    await flushPromises()
    expect(wrapper.get('[role="progressbar"]').attributes('aria-valuenow')).toBe('42')
    const panel = mount(UiSidePanel, { props: { title: 'Help', modelValue: true } })
    const dialog = mount(UiDialog, { props: { title: 'Details', modelValue: true } })
    try {
      await flushPromises()
      expect(wrapper.find('button').exists()).toBe(false)
      expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
      await vi.advanceTimersByTimeAsync(1500)
      expect(updateState).toHaveBeenCalledTimes(2)
      await dialog.setProps({ modelValue: false })
      await flushPromises()
      expect(wrapper.find('button').exists()).toBe(false)
      await panel.setProps({ modelValue: false })
      await flushPromises()
      expect(wrapper.get('[role="progressbar"]').attributes('aria-valuenow')).toBe('92')
      expect(wrapper.find('[aria-label="Dismiss update prompt"]').exists()).toBe(true)
      expect(window.localStorage.getItem('stackos.desktopUpdates.dismissedVersion')).toBeNull()
    } finally {
      wrapper.unmount()
      dialog.unmount()
      panel.unmount()
    }
  })

  it('retains a denied download and a usable retry without duplicate commands', async () => {
    const available = { enabled: true, status: 'available', updateInfo: { version: '1.1' } }
    const downloadUpdate = vi.fn().mockResolvedValue({ ok: false, reason: 'Temporarily unavailable' })
    const checkForUpdates = vi.fn().mockResolvedValue({ ok: true, state: available })
    Object.defineProperty(window, 'stackosDesktop', {
      configurable: true,
      value: { status: vi.fn(), updateState: vi.fn().mockResolvedValue(available), downloadUpdate, checkForUpdates },
    })
    const wrapper = mount(DesktopUpdatePrompt)
    try {
      await flushPromises()
      const download = wrapper.get('button')
      expect(download.text()).toContain('Download update')
      await Promise.all([download.trigger('click'), download.trigger('click')])
      await flushPromises()
      expect(downloadUpdate).toHaveBeenCalledTimes(1)
      expect(wrapper.get('[role="alert"]').text()).toContain('Temporarily unavailable')
      expect(wrapper.get('button').text()).toContain('Check again')
      await wrapper.get('button').trigger('click')
      await flushPromises()
      expect(checkForUpdates).toHaveBeenCalledTimes(1)
      expect(wrapper.text()).toContain('Download update')
    } finally {
      wrapper.unmount()
    }
  })

  it('shows actual progress during the download command and retires a late progress read', async () => {
    vi.useFakeTimers()
    const state = { enabled: true, status: 'available', updateInfo: { version: '1.1' } }
    let finish!: (result: unknown) => void
    let late!: (result: unknown) => void
    const pending = new Promise(resolve => { finish = resolve })
    const progress = { ...state, status: 'downloading', progress: { percent: 24.4 } }
    const updateState = vi.fn()
      .mockResolvedValueOnce(state)
      .mockResolvedValueOnce(progress)
      .mockReturnValueOnce(new Promise(resolve => { late = resolve }))
    Object.defineProperty(window, 'stackosDesktop', {
      configurable: true,
      value: { status: vi.fn(), updateState, downloadUpdate: () => pending },
    })
    const wrapper = mount(DesktopUpdatePrompt)
    try {
      await flushPromises()
      await wrapper.get('button').trigger('click')
      await vi.advanceTimersByTimeAsync(1500)
      expect(wrapper.get('[role="progressbar"]').attributes('aria-valuenow')).toBe('24')
      await vi.advanceTimersByTimeAsync(1500)
      finish({ ok: true, state: { ...state, status: 'downloaded' } })
      await flushPromises()
      late(progress)
      await flushPromises()
      expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
      expect(wrapper.text()).toContain('Update ready to install')
      wrapper.unmount()
      await vi.advanceTimersByTimeAsync(1500)
      expect(updateState).toHaveBeenCalledTimes(3)
    } finally {
      if (wrapper.exists()) wrapper.unmount()
    }
  })

  it('surfaces an available update and advances download/install from the prompt', async () => {
    const checkForUpdates = vi.fn(async () => ({
      ok: true,
      state: {
        enabled: true,
        status: 'available',
        updateInfo: { version: '1.0.1' },
      },
    }))
    const downloadUpdate = vi.fn(async () => ({
      ok: true,
      state: {
        enabled: true,
        status: 'downloaded',
        updateInfo: { version: '1.0.1' },
      },
    }))
    const installUpdate = vi.fn(async () => ({
      ok: true,
      state: {
        enabled: true,
        status: 'downloaded',
        updateInfo: { version: '1.0.1' },
      },
    }))

    Object.defineProperty(window, 'stackosDesktop', {
      configurable: true,
      value: {
        status: vi.fn(async () => ({})),
        updateState: vi.fn(async () => ({ enabled: true, status: 'idle' })),
        checkForUpdates,
        downloadUpdate,
        installUpdate,
      },
    })

    const wrapper = mount(DesktopUpdatePrompt)

    await vi.waitFor(() => expect(wrapper.text()).toContain('StackOS 1.0.1 is available'))
    await wrapper.get('button').trigger('click')
    await vi.waitFor(() => expect(downloadUpdate).toHaveBeenCalledTimes(1))
    await vi.waitFor(() => expect(wrapper.text()).toContain('Update ready to install'))

    await wrapper.get('button').trigger('click')
    await vi.waitFor(() => expect(installUpdate).toHaveBeenCalledTimes(1))
  })

  it('dismisses the current update version only', async () => {
    Object.defineProperty(window, 'stackosDesktop', {
      configurable: true,
      value: {
        status: vi.fn(async () => ({})),
        updateState: vi.fn(async () => ({ enabled: true, status: 'idle' })),
        checkForUpdates: vi.fn(async () => ({
          ok: true,
          state: {
            enabled: true,
            status: 'available',
            updateInfo: { version: '1.0.1' },
          },
        })),
        downloadUpdate: vi.fn(async () => ({ ok: true })),
        installUpdate: vi.fn(async () => ({ ok: true })),
      },
    })

    const wrapper = mount(DesktopUpdatePrompt)

    await vi.waitFor(() => expect(wrapper.text()).toContain('StackOS 1.0.1 is available'))
    await wrapper.get('button[aria-label="Dismiss update prompt"]').trigger('click')

    await vi.waitFor(() => expect(wrapper.find('button').exists()).toBe(false))
    expect(window.localStorage.getItem('stackos.desktopUpdates.dismissedVersion')).toBe('1.0.1')
  })

  it('shows a newer update after an older version was dismissed', async () => {
    window.localStorage.setItem('stackos.desktopUpdates.dismissedVersion', '1.0.1')
    Object.defineProperty(window, 'stackosDesktop', {
      configurable: true,
      value: {
        status: vi.fn(async () => ({})),
        updateState: vi.fn(async () => ({ enabled: true, status: 'idle' })),
        checkForUpdates: vi.fn(async () => ({
          ok: true,
          state: {
            enabled: true,
            status: 'available',
            updateInfo: { version: '1.0.2' },
          },
        })),
        downloadUpdate: vi.fn(async () => ({ ok: true })),
        installUpdate: vi.fn(async () => ({ ok: true })),
      },
    })

    const wrapper = mount(DesktopUpdatePrompt)

    await vi.waitFor(() => expect(wrapper.text()).toContain('StackOS 1.0.2 is available'))
  })

  it('does not surface background update feed failures', async () => {
    Object.defineProperty(window, 'stackosDesktop', {
      configurable: true,
      value: {
        status: vi.fn(async () => ({})),
        updateState: vi.fn(async () => ({
          enabled: true,
          status: 'error',
          lastError: 'net::ERR_CONNECTION_REFUSED',
        })),
        checkForUpdates: vi.fn(async () => ({ ok: false, reason: 'net::ERR_CONNECTION_REFUSED' })),
        downloadUpdate: vi.fn(async () => ({ ok: true })),
        installUpdate: vi.fn(async () => ({ ok: true })),
      },
    })

    const wrapper = mount(DesktopUpdatePrompt)

    await flushPromises()
    expect(wrapper.find('button').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('net::ERR_CONNECTION_REFUSED')
    expect(window.localStorage.getItem('stackos.desktopUpdates.dismissedVersion')).toBeNull()
  })

  it('installs from the official downloaded update state', async () => {
    const installUpdate = vi.fn(async () => ({ ok: true }))

    Object.defineProperty(window, 'stackosDesktop', {
      configurable: true,
      value: {
        status: vi.fn(async () => ({})),
        updateState: vi.fn(async () => ({
          enabled: true,
          status: 'downloaded',
          updateInfo: { version: '1.0.1' },
        })),
        checkForUpdates: vi.fn(async () => ({ ok: true })),
        downloadUpdate: vi.fn(async () => ({ ok: true })),
        installUpdate,
      },
    })

    const wrapper = mount(DesktopUpdatePrompt)

    await vi.waitFor(() => expect(wrapper.text()).toContain('Update ready to install'))
    await wrapper.get('button').trigger('click')
    await vi.waitFor(() => expect(installUpdate).toHaveBeenCalledTimes(1))
  })

  it('keeps the prompt visible and surfaces delayed install errors', async () => {
    vi.useFakeTimers()
    const updateState = vi
      .fn()
      .mockResolvedValueOnce({
        enabled: true,
        status: 'downloaded',
        updateInfo: { version: '1.0.1' },
      })
      .mockResolvedValue({
        enabled: true,
        status: 'error',
        updateInfo: { version: '1.0.1' },
        lastError: 'Code signature did not pass validation',
      })
    const installUpdate = vi.fn(async () => ({
      ok: true,
      state: {
        enabled: true,
        status: 'installing',
        updateInfo: { version: '1.0.1' },
      },
    }))

    Object.defineProperty(window, 'stackosDesktop', {
      configurable: true,
      value: {
        status: vi.fn(async () => ({})),
        updateState,
        checkForUpdates: vi.fn(async () => ({ ok: true })),
        downloadUpdate: vi.fn(async () => ({ ok: true })),
        installUpdate,
      },
    })

    const wrapper = mount(DesktopUpdatePrompt)

    await vi.waitFor(() => expect(wrapper.text()).toContain('Update ready to install'))
    await wrapper.get('button').trigger('click')
    await vi.waitFor(() => expect(wrapper.text()).toContain('Installing update'))

    await vi.advanceTimersByTimeAsync(1500)
    await vi.waitFor(() => expect(wrapper.text()).toContain('Update needs attention'))
    expect(wrapper.text()).toContain('Code signature did not pass validation')
  })
})
