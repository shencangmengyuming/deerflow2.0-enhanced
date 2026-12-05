import { expect, test } from '@playwright/test';
import { interviewResult } from '../offerpilot-e2e-verify.mjs';

for (const contentType of ['application/json', 'application/x-ndjson']) {
  test(`malformed ${contentType}`, () => {
    interviewResult('PRIVATE_PROVIDER_SENTINEL invalid JSON', contentType);
  });
}

test('mismatched rendered question diagnostics', async ({ page }) => {
  await page.route('**/*', route => route.abort());
  await page.setContent('<p class="text-lg font-semibold">PRIVATE_RENDERED_QUESTION</p>');
  await expect(page.locator('p.text-lg.font-semibold')).toHaveText('PRIVATE_EXPECTED_QUESTION', { timeout: 1 });
});

test('worker output and unexpected exception diagnostics', () => {
  console.log('PRIVATE_WORKER_STDOUT');
  console.error('PRIVATE_WORKER_STDERR');
  throw new Error('PRIVATE_UNEXPECTED_ERROR');
});
