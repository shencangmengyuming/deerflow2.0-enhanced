import { defineConfig, devices } from '@playwright/test';
import { resolveE2ETargets } from './scripts/offerpilot-e2e-preflight.mjs';

const discovery = process.argv.includes('--list');
const { frontendPort, frontendURL, backendURL } = resolveE2ETargets(process.env, discovery);

export default defineConfig({
  testDir: './e2e',
  timeout: 120_000,
  expect: { timeout: 30_000 },
  fullyParallel: false,
  workers: 1,
  reporter: discovery ? 'list' : [[require.resolve('./scripts/offerpilot-e2e-reporter.mjs')]],
  preserveOutput: 'never',
  use: {
    baseURL: frontendURL,
    trace: 'off',
    screenshot: 'off',
    video: 'off',
  },
  webServer: discovery ? undefined : {
    command: `npm run dev -- --hostname 127.0.0.1 --port ${frontendPort}`,
    url: frontendURL,
    timeout: 120_000,
    reuseExistingServer: false,
    env: {
      ...process.env,
      OFFERPILOT_USE_MOCK: 'false',
      BACKEND_URL: backendURL,
    },
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
});
