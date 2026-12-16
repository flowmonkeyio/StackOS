/**
 * StackOS Console Design System — TypeScript token mirror.
 *
 * Source of truth for values is `colors_and_type.css` (CSS custom properties)
 * plus `tailwind.config.js` (utility aliases). This module mirrors them for
 * documentation and any future programmatic use (charts, canvas, exports).
 * Update all three together.
 */

/* ------------------------------------------------------------------ */
/* Color                                                               */
/* ------------------------------------------------------------------ */

export const lightTheme = {
  bg: {
    app: '#f6f6f6',
    surface: '#fff',
    surfaceAlt: '#f6f6f6',
    sunken: '#eeeeec',
    inverse: '#202019',
    providerLogo: '#f8f7f2',
    providerInverse: '#090b10',
    overlay: 'rgb(12 16 21 / 44%)',
  },
  fg: {
    default: '#20211b',
    strong: '#20211b',
    muted: '#5f605a',
    subtle: '#6b6c66',
    disabled: '#6b6c66',
    inverse: '#fff',
    link: '#25251f',
    onAccent: '#fff',
  },
  border: {
    default: '#dcdcd8',
    strong: '#6b6c66',
    subtle: '#ececea',
    focus: '#b4411c',
    inverse: '#5f605a',
  },
  accent: {
    primary: '#202019',
    hover: 'color-mix(in srgb, #202019 90%, #fff)',
    active: '#25251f',
    subtle: '#fff0e9',
    fg: '#bd4416',
  },
  success: {
    default: '#11754d',
    subtle: '#e8faef',
    fg: '#11754d',
    border: 'color-mix(in srgb, #11754d 26%, #e8faef)',
  },
  warning: {
    default: '#955006',
    subtle: '#fff3db',
    fg: '#955006',
    border: 'color-mix(in srgb, #955006 26%, #fff3db)',
  },
  danger: {
    default: '#bc3240',
    subtle: '#fff0f0',
    fg: '#bc3240',
    border: 'color-mix(in srgb, #bc3240 26%, #fff0f0)',
  },
  info: {
    default: '#355ca5',
    subtle: '#edf3ff',
    fg: '#355ca5',
    border: 'color-mix(in srgb, #355ca5 26%, #edf3ff)',
  },
  neutral: {
    default: '#5f605a',
    subtle: '#eeeeec',
    fg: '#5f605a',
    border: '#dcdcd8',
  },
  chart: {
    work: '#8974c1',
  },
  sidebar: {
    bg: '#fff',
    bgElevated: '#f6f6f6',
    bgHover: '#eeeeec',
    bgActive: '#eeeeec',
    fg: '#20211b',
    fgStrong: '#20211b',
    fgMuted: '#5f605a',
    border: '#ececea',
    accent: '#bd4416',
    ring: '#b4411c',
  },
} as const

export const darkTheme = {
  bg: {
    app: '#121310',
    surface: '#1e1f1c',
    surfaceAlt: '#282a26',
    sunken: '#33352f',
    inverse: '#f4f3ed',
    providerLogo: '#f8f7f2',
    providerInverse: '#090b10',
    overlay: 'rgb(12 16 21 / 44%)',
  },
  fg: {
    default: '#f7f7f0',
    strong: '#f7f7f0',
    muted: '#b9bab2',
    subtle: '#a3a69c',
    disabled: '#a3a69c',
    inverse: '#1f201a',
    link: '#f1f1e8',
    onAccent: '#1f201a',
  },
  border: {
    default: '#484a42',
    strong: '#a3a69c',
    subtle: '#32342e',
    focus: '#ff9467',
    inverse: '#b9bab2',
  },
  accent: {
    primary: '#f4f3ed',
    hover: 'color-mix(in srgb, #f4f3ed 90%, #1f201a)',
    active: '#f1f1e8',
    subtle: '#3e2a20',
    fg: '#ff9568',
  },
  success: {
    default: '#75dfab',
    subtle: '#14392b',
    fg: '#75dfab',
    border: 'color-mix(in srgb, #75dfab 26%, #14392b)',
  },
  warning: {
    default: '#ffc270',
    subtle: '#422f1a',
    fg: '#ffc270',
    border: 'color-mix(in srgb, #ffc270 26%, #422f1a)',
  },
  danger: {
    default: '#ff96a3',
    subtle: '#44282a',
    fg: '#ff96a3',
    border: 'color-mix(in srgb, #ff96a3 26%, #44282a)',
  },
  info: {
    default: '#93bffe',
    subtle: '#213451',
    fg: '#93bffe',
    border: 'color-mix(in srgb, #93bffe 26%, #213451)',
  },
  neutral: {
    default: '#b9bab2',
    subtle: '#33352f',
    fg: '#b9bab2',
    border: '#484a42',
  },
  chart: {
    work: '#bba8f7',
  },
  sidebar: {
    bg: '#1e1f1c',
    bgElevated: '#282a26',
    bgHover: '#33352f',
    bgActive: '#33352f',
    fg: '#f7f7f0',
    fgStrong: '#f7f7f0',
    fgMuted: '#b9bab2',
    border: '#32342e',
    accent: '#ff9568',
    ring: '#ff9467',
  },
} as const

/* ------------------------------------------------------------------ */
/* Foundation                                                          */
/* ------------------------------------------------------------------ */

export const spacing = {
  px: '1px',
  0.5: '2px',
  1: '4px',
  1.5: '6px',
  2: '8px',
  3: '12px',
  4: '16px',
  5: '20px',
  6: '24px',
  8: '32px',
  10: '40px',
  12: '48px',
  16: '64px',
} as const

export const radius = {
  none: '0px',
  xs: '5px',
  sm: '10px',
  md: '16px',
  lg: '20px',
  xl: '21px',
  full: '9999px',
} as const

export const typography = {
  fontSans:
    '"Inter Variable", "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif',
  fontMono:
    '"JetBrains Mono Variable", "JetBrains Mono", "SF Mono", Menlo, Consolas, "Liberation Mono", monospace',
  scale: {
    '2xs': { size: '11px', lineHeight: '16px' },
    xs: { size: '12px', lineHeight: '18px' },
    sm: { size: '13px', lineHeight: '20px' },
    base: { size: '14px', lineHeight: '1.48' },
    lg: { size: '16px', lineHeight: '24px' },
    xl: { size: '19px', lineHeight: '28px' },
    '2xl': { size: '24px', lineHeight: '32px' },
    '3xl': { size: '30px', lineHeight: '38px' },
  },
  weight: { regular: 425, medium: 500, semibold: 570, bold: 700 },
  tracking: { tight: '-0.025em', wide: '0.05em' },
} as const

export const motion = {
  duration: { fast: '120ms', base: '200ms', slow: '240ms', livePulse: '2600ms' },
  easing: {
    standard: 'cubic-bezier(.18, .76, .22, 1)',
    enter: 'cubic-bezier(0, 0, 0.2, 1)',
    exit: 'cubic-bezier(0.4, 0, 1, 1)',
  },
} as const

export const layout = {
  contentMax: '1280px',
  contentNarrow: '720px',
  contentWide: '1480px',
  sidebar: '248px',
  panel: '360px',
  header: '56px',
  rowSm: '32px',
  rowMd: '36px',
  rowLg: '44px',
  gutter: '24px',
  gutterSm: '16px',
} as const

export const zIndex = {
  sticky: 100,
  dropdown: 1000,
  overlay: 1100,
  modal: 1200,
  popover: 1300,
  tooltip: 1400,
  toast: 1500,
} as const
