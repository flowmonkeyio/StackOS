import { defineConfig, devices } from '@playwright/test'

const RETRIES = Number(process.env.PW_RETRIES ?? 0)

export default defineConfig({
  testDir: './playwright/e2e',
  outputDir: './playwright/.pw-results',
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  forbidOnly: process.env.PW_FORBID_ONLY === '1',
  retries: Number.isFinite(RETRIES) ? RETRIES : 0,
  workers: 1,
  reporter: 'list',
  use: {
    // helpers.ts supplies an isolated origin per test. Traces include the UI
    // bootstrap response and request headers. Keep captures explicit and safe.
    trace: 'off',
    screenshot: 'off',
    video: 'off',
    serviceWorkers: 'block',
    viewport: { width: 1280, height: 800 },
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
})
