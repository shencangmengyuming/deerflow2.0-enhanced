import { defineConfig, devices } from '@playwright/test';
import { assertLiveOfferPilotE2E } from './scripts/offerpilot-e2e-preflight.mjs';

assertLiveOfferPilotE2E(process.env);

const frontendPort = process.env.OFFERPILOT_E2E_FRONTEND_PORT ?? '3300';
const frontendURL = `http://127.0.0.1:${frontendPort}`;

export default defineConfig({
  testDir: './e2e',
  timeout: 120_000,
  expect: { timeout: 30_000 },
  fullyParallel: false,
  workers: 1,
  reporter: 'list',
  use: {
    baseURL: frontendURL,
    trace: 'retain-on-failure',
  },
  webServer: {
    command: `npm run dev -- --hostname 127.0.0.1 --port ${frontendPort}`,
    url: frontendURL,
    timeout: 120_000,
    reuseExistingServer: false,
    env: {
      ...process.env,
      OFFERPILOT_USE_MOCK: 'false',
    },
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
});
