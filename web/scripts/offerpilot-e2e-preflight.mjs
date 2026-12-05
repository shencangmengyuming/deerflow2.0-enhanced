export function assertLiveOfferPilotE2E(env) {
  if (env.OFFERPILOT_E2E_ALLOW_LIVE !== '1') {
    throw new Error(
      'OfferPilot E2E refused: set OFFERPILOT_E2E_ALLOW_LIVE=1 to authorize configured-model calls.',
    );
  }
  if (env.OFFERPILOT_USE_MOCK !== 'false') {
    throw new Error(
      'OfferPilot E2E refused: set OFFERPILOT_USE_MOCK=false explicitly; true or an unknown value could produce canned SSE output.',
    );
  }
}
