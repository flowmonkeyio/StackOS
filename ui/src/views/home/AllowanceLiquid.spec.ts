import { mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import AllowanceLiquid from './AllowanceLiquid.vue'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function setupMeter() {
  const motion = { matches: false, addEventListener() {}, removeEventListener() {} }
  vi.stubGlobal('matchMedia', () => motion)
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
  const width = vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(40)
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
  return { meter, frame, callbacks, ctx, motion, hidden, width }
}

it('draws once at rest, limits hover paints and cancels on exit, reduced motion or unmount', async () => {
  vi.stubGlobal('IntersectionObserver', undefined)
  const { meter, frame, callbacks, ctx, motion } = setupMeter()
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
    motion.matches = true
    await meter.setProps({ hovered: true })
    frame(0)
    expect(callbacks.size).toBe(0)
    motion.matches = false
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

it('paints once on reveal and cancels queued and moving frames when hidden', async () => {
  let observe!: (entries: { target: Element; isIntersecting: boolean }[]) => void
  const register = vi.fn(), release = vi.fn()
  vi.stubGlobal('IntersectionObserver', class {
    constructor(callback: typeof observe) { observe = callback }
    observe = register
    unobserve = release
    disconnect() {}
  })
  const { meter, frame, callbacks, ctx, hidden, width } = setupMeter()
  const target = meter.element
  const intersect = (isIntersecting: boolean) => observe([{ target, isIntersecting }])
  function hideDocument(value: boolean) {
    hidden.mockReturnValue(value)
    document.dispatchEvent(new Event('visibilitychange'))
  }
  try {
    expect(register).toHaveBeenCalledExactlyOnceWith(target)
    expect(callbacks.size).toBe(0)
    intersect(true)
    expect(callbacks.size).toBe(1)
    await meter.setProps({ remaining: 52 })
    frame(0)
    expect(width).toHaveBeenCalledOnce()
    expect(ctx.clearRect).toHaveBeenCalledOnce()
    expect(callbacks.size).toBe(0)

    await meter.setProps({ hovered: true })
    frame(0)
    ctx.arc.mockClear()
    frame(400)
    expect(ctx.arc.mock.calls.length).toBeGreaterThan(3) // rising bubbles
    expect(callbacks.size).toBe(1)
    hideDocument(true)
    expect(callbacks.size).toBe(0)
    ctx.clearRect.mockClear()
    hideDocument(false)
    frame(500)
    expect(ctx.clearRect).toHaveBeenCalledOnce()
    expect(callbacks.size).toBe(0) // same hover does not replay

    await meter.setProps({ hovered: false })
    expect(callbacks.size).toBe(1)
    intersect(false)
    expect(callbacks.size).toBe(0)
    await meter.setProps({ remaining: 0 })
    expect(callbacks.size).toBe(0)
    ctx.arc.mockClear()
    intersect(true)
    frame(600)
    expect(ctx.clearRect).toHaveBeenCalledTimes(2)
    expect(ctx.arc).not.toHaveBeenCalled()
    await meter.setProps({ remaining: 50, hovered: true })
    frame(700)
    expect(callbacks.size).toBe(1)
    intersect(false)
    expect(callbacks.size).toBe(0)
    intersect(true)
    expect(callbacks.size).toBe(1)
  } finally {
    meter.unmount()
  }
  expect(release).toHaveBeenCalledExactlyOnceWith(target)
  expect(callbacks.size).toBe(0)
})
