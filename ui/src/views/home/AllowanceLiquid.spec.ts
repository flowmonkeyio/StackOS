import { mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import AllowanceLiquid from './AllowanceLiquid.vue'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('draws once at rest, limits hover paints and cancels on exit, reduced motion or unmount', async () => {
  let reduced = false
  vi.stubGlobal('IntersectionObserver', undefined)
  vi.stubGlobal('matchMedia', () => ({ matches: reduced, addEventListener() {}, removeEventListener() {} }))
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(40)
  const ctx = {
    clearRect: vi.fn(), lineTo: vi.fn(), arc: vi.fn(), setTransform() {}, beginPath() {}, moveTo() {},
    closePath() {}, fill() {}, stroke() {}, save() {}, clip() {}, restore() {},
  }
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx as unknown as CanvasRenderingContext2D)
  const callbacks = new Map<number, FrameRequestCallback>()
  let id = 0
  vi.stubGlobal('requestAnimationFrame', (fn: FrameRequestCallback) => { callbacks.set(++id, fn); return id })
  vi.stubGlobal('cancelAnimationFrame', (key: number) => callbacks.delete(key))
  vi.spyOn(performance, 'now').mockReturnValue(0)
  function frame(ms: number) {
    const queued = [...callbacks.values()]
    callbacks.clear()
    queued.forEach(fn => fn(ms))
  }
  const meter = mount(AllowanceLiquid, { props: { identity: 'codex/weekly', remaining: 51, hovered: false } })
  try {
    frame(0)
    const firstWave = ctx.lineTo.mock.calls.slice()
    expect(ctx.arc).toHaveBeenCalledTimes(3)
    expect(callbacks.size).toBe(0)
    ctx.lineTo.mockClear()
    await meter.setProps({ identity: 'claude/all' })
    frame(0)
    expect(ctx.lineTo.mock.calls).not.toEqual(firstWave)
    await meter.setProps({ hovered: true })
    ctx.clearRect.mockClear()
    for (let ms = 0; ms < 2000; ms += 8) frame(ms)
    expect(ctx.clearRect.mock.calls.length).toBeGreaterThan(10)
    expect(ctx.clearRect.mock.calls.length).toBeLessThanOrEqual(46)
    expect(callbacks.size).toBe(0)
    await meter.setProps({ hovered: false })
    frame(0)
    reduced = true
    await meter.setProps({ hovered: true })
    frame(0)
    expect(callbacks.size).toBe(0)
    reduced = false
    for (const hovered of [false, true, false, true]) {
      await meter.setProps({ hovered })
      frame(0)
      expect(callbacks.size).toBe(hovered ? 1 : 0)
    }
  } finally {
    meter.unmount()
  }
  expect(callbacks.size).toBe(0)
})
