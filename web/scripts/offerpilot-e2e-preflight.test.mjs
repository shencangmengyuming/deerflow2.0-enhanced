import assert from 'node:assert/strict';
import test from 'node:test';

const modulePath = new URL('./offerpilot-e2e-preflight.mjs', import.meta.url);

test('rejects an explicitly enabled frontend mock', async () => {
  const { assertLiveOfferPilotE2E } = await import(modulePath);
  assert.throws(
    () => assertLiveOfferPilotE2E({ OFFERPILOT_E2E_ALLOW_LIVE: '1', OFFERPILOT_USE_MOCK: 'true' }),
    /OFFERPILOT_USE_MOCK=false/,
  );
});

test('rejects an unknown frontend mock setting', async () => {
  const { assertLiveOfferPilotE2E } = await import(modulePath);
  assert.throws(
    () => assertLiveOfferPilotE2E({ OFFERPILOT_E2E_ALLOW_LIVE: '1' }),
    /OFFERPILOT_USE_MOCK=false/,
  );
});

test('rejects live calls without explicit authorization', async () => {
  const { assertLiveOfferPilotE2E } = await import(modulePath);
  assert.throws(
    () => assertLiveOfferPilotE2E({ OFFERPILOT_USE_MOCK: 'false' }),
    /OFFERPILOT_E2E_ALLOW_LIVE=1/,
  );
});

test('allows only explicit live authorization with the mock disabled', async () => {
  const { assertLiveOfferPilotE2E } = await import(modulePath);
  assert.doesNotThrow(() =>
    assertLiveOfferPilotE2E({ OFFERPILOT_E2E_ALLOW_LIVE: '1', OFFERPILOT_USE_MOCK: 'false', OFFERPILOT_E2E_BACKEND_URL: 'http://127.0.0.1:18081' }),
  );
});

test('rejects unpinned, remote, shared or ambiguous targets and shell-like ports', async () => {
  const { assertLiveOfferPilotE2E } = await import(modulePath);
  const base = { OFFERPILOT_E2E_ALLOW_LIVE: '1', OFFERPILOT_USE_MOCK: 'false' };
  for (const url of [undefined, 'http://127.0.0.1:8081', 'http://localhost:18081', 'https://example.com:18081', 'http://127.0.0.1:18081/path', 'http://u:p@127.0.0.1:18081']) {
    assert.throws(() => assertLiveOfferPilotE2E({ ...base, OFFERPILOT_E2E_BACKEND_URL: url }));
  }
  for (const port of ['3000', '8081', 'abc', '3300;exit', '0', '65536', '18081']) {
    assert.throws(() => assertLiveOfferPilotE2E({ ...base, OFFERPILOT_E2E_BACKEND_URL: 'http://127.0.0.1:18081', OFFERPILOT_E2E_FRONTEND_PORT: port }));
  }
});

test('discovery without authorization is safe but normal execution is refused', async () => {
  const { resolveE2ETargets } = await import(modulePath);
  assert.equal(resolveE2ETargets({}, true).backendURL, 'http://127.0.0.1:18081');
  assert.throws(() => resolveE2ETargets({}, false));
});
