<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { useUsageCanvas } from '@/composables/useUsageCanvas'
import { cancelUsagePaint, queueUsagePaint } from '@/lib/usageUpdates'

const props = defineProps<{ identity: string; remaining: number; hovered: boolean }>()
const canvas = ref<HTMLCanvasElement | null>(null)
const visible = useUsageCanvas(canvas, paint)
const tau = 2 * Math.PI
const duration = 1450
const interval = 1000 / 30
let frame: number | null = null
let wasHovered = false
let lastDrawing = ''

// Keep a model's wave and bubbles in the same places across refreshes and views.
function pattern(identity: string) {
  let seed = 2166136261
  for (const char of identity) seed = Math.imul(seed ^ char.charCodeAt(0), 16777619)
  return {
    phase: (seed & 255) * tau / 256,
    span: 0.85 + ((seed >>> 8) & 255) / 620,
    direction: seed & 65536 ? 1 : -1,
    offset: (seed >>> 17) / 32768,
  }
}

function stop() {
  if (frame !== null) cancelAnimationFrame(frame)
  frame = null
}

function paint() {
  const el = canvas.value
  if (!el || !visible.value) return
  const size = el.clientWidth
  if (!size) return
  const pixels = Math.round(size * Math.min(window.devicePixelRatio || 1, 2))
  const color = getComputedStyle(el).color
  const { remaining, identity, hovered } = props
  const start = hovered && !wasHovered
  wasHovered = hovered
  const signature = [identity, remaining, size, pixels, color].join('|')
  const reduced = start ? window.matchMedia?.('(prefers-reduced-motion: reduce)') : undefined
  const animate = start && !reduced?.matches
  if (lastDrawing === signature && !animate && (hovered || frame === null)) return
  const ctx = el.getContext('2d')
  if (!ctx) return
  stop()
  if (el.width !== pixels) el.width = pixels
  if (el.height !== pixels) el.height = pixels
  ctx.setTransform(pixels / size, 0, 0, pixels / size, 0, 0)
  lastDrawing = signature
  if (remaining <= 0) {
    ctx.clearRect(0, 0, size, size)
    return
  }

  const { phase, span, direction, offset } = pattern(identity)
  const depth = Math.min(size, Math.max(1.5, size * remaining / 100))
  const baseline = size - depth
  const crest = Math.min(size * 0.09, depth * 0.42)
  const still = Math.min(size * 0.063, depth * 0.31)
  // Geometry, color and backing store stay fixed throughout the hover.
  function draw(c: CanvasRenderingContext2D, t: number) {
    const pulse = Math.sin(Math.PI * t)
    const travel = direction * tau * 2 * t
    const amplitude = still * (1 + 0.65 * pulse)
    c.clearRect(0, 0, size, size)
    for (let layer = 0; layer < 2; layer++) {
      c.beginPath()
      c.moveTo(0, size)
      for (let i = 0; i <= 20; i++) {
        const x = i / 20
        const angle = tau * span * x + phase + travel + layer * 0.7
        const ripple = Math.sin(angle) + 0.18 * Math.sin(2 * angle + phase)
        const height = layer ? amplitude * 0.8 : Math.min(amplitude, baseline * 0.75)
        c.lineTo(size * x, baseline + layer * crest + height * ripple)
      }
      c.lineTo(size, size)
      c.closePath()
      if (!layer) {
        c.fillStyle = color
        c.fill()
        c.fillStyle = 'rgba(255,255,255,0.45)'
        c.fill()
        c.save()
        c.clip()
      } else {
        c.fillStyle = color
        c.fill()
      }
    }

    // Static pearls drift slightly, with a second short stream rising on hover.
    if (depth >= 5) {
      for (let i = 0; i < 6; i++) {
        const rising = i >= 3
        const progress = (t - (i - 3) * 0.115) / 0.72
        if (rising && (progress <= 0 || progress >= 1)) continue
        const height = rising ? progress : 0.16 + ((offset + i * 0.39) % 0.58)
        const x = size * (0.16 + 0.68 * ((i * 0.38197 + offset) % 1))
        const drift = pulse * Math.sin(travel + i) * size * 0.046
        const y = size - depth * height - (rising ? 0 : pulse * depth * 0.12)
        const radius = Math.min(depth * 0.09, size * (0.018 + 0.024 * ((i + 1) % 3) / 2))
        c.globalAlpha = rising ? Math.sin(progress * Math.PI) : 0.72
        c.beginPath()
        c.arc(x + drift, y, radius, 0, tau)
        c.fillStyle = 'rgba(255,255,255,0.36)'
        c.fill()
        c.strokeStyle = 'rgba(255,255,255,0.84)'
        c.lineWidth = 0.6
        c.stroke()
      }
    }
    c.restore()
  }

  draw(ctx, 0)
  if (!animate) return
  const began = performance.now()
  let painted = 0
  const tick = (now: number) => {
    frame = null
    if (!visible.value || document.hidden) return
    const elapsed = now - began
    if (elapsed >= duration || reduced?.matches || !props.hovered) {
      draw(ctx, 0)
      return
    }
    if (elapsed - painted >= interval - 0.5) {
      draw(ctx, elapsed / duration)
      painted = elapsed
    }
    frame = requestAnimationFrame(tick)
  }
  frame = requestAnimationFrame(tick)
}

watch(visible, shown => {
  if (shown) queueUsagePaint(paint)
  else {
    stop()
    lastDrawing = ''
    cancelUsagePaint(paint)
  }
})
onBeforeUnmount(() => {
  stop()
  cancelUsagePaint(paint)
})
</script>

<template>
  <canvas
    ref="canvas"
    aria-hidden="true"
  />
</template>

<style scoped>
canvas { position: absolute; inset: 0; width: 100%; height: 100%; }
</style>
