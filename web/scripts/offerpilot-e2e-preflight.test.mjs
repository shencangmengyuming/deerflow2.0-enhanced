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
    assertLiveOfferPilotE2E({ OFFERPILOT_E2E_ALLOW_LIVE: '1', OFFERPILOT_USE_MOCK: 'false' }),
  );
});
