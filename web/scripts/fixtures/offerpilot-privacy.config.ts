// Offline reporter fixture: no server; the browser uses only synthetic local DOM.
import base from '../../playwright.config';

export default { ...base, use: { ...base.use, launchOptions: { args: ['--disable-gpu'] } }, testDir: '.', testMatch: 'offerpilot-privacy.spec.ts', webServer: undefined, projects: [{ name: 'offline' }], retries: 0 };
