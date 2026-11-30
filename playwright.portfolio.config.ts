import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: './scripts',
  testMatch: 'portfolio.spec.ts',
  globalSetup: './tests/start-preview.ts',
  use: { ...devices['Desktop Chrome'], channel: process.env.STOCKWISE_BROWSER_CHANNEL || undefined },
})

