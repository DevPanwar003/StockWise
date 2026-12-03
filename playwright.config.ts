import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: './tests',
  // The preview server has one disposable workspace with one active dataset.
  workers: 1,
  globalSetup: './tests/start-preview.ts',
  use: {
    channel: process.env.STOCKWISE_BROWSER_CHANNEL || undefined,
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
})
