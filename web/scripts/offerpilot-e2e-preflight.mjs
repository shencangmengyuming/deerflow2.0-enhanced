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
  return resolveTargets(env);
}

function isolatedPort(value) {
  if (!/^[1-9][0-9]{3,4}$/.test(value) || Number(value) > 65535 || ['3000', '8081'].includes(value)) {
    throw new Error('OfferPilot E2E refused: use an isolated numeric port between 1024 and 65535 (not 3000/8081).');
  }
  if (Number(value) < 1024) throw new Error('Privileged ports are not allowed.');
  return value;
}

function resolveTargets(env) {
  const frontendPort = isolatedPort(env.OFFERPILOT_E2E_FRONTEND_PORT ?? '3300');
  const raw = env.OFFERPILOT_E2E_BACKEND_URL;
  const match = /^http:\/\/127\.0\.0\.1:([1-9][0-9]{3,4})$/.exec(raw ?? '');
  if (!match) throw new Error('OfferPilot E2E requires explicit OFFERPILOT_E2E_BACKEND_URL=http://127.0.0.1:<isolated-port>.');
  const backendPort = isolatedPort(match[1]);
  if (backendPort === frontendPort) throw new Error('Frontend and backend ports must differ.');
  return { frontendPort, frontendURL: `http://127.0.0.1:${frontendPort}`, backendURL: raw };
}

export function resolveE2ETargets(env, discovery = false) {
  if (!discovery) return assertLiveOfferPilotE2E(env);
  return resolveTargets({ ...env, OFFERPILOT_E2E_BACKEND_URL: env.OFFERPILOT_E2E_BACKEND_URL ?? 'http://127.0.0.1:18081' });
}
