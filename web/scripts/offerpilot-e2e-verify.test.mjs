import assert from 'node:assert/strict';
import test from 'node:test';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { stripVTControlCharacters } from 'node:util';

const verifier = () => import('./offerpilot-e2e-verify.mjs');
const sse = (events) => events.map(event => `data: ${typeof event === 'string' ? event : JSON.stringify(event)}\n\n`).join('');

test('chat requires nonempty assistant text, done and final sentinel, with no errors', async () => {
  const { verifyChat } = await verifier();
  const text = { type: 'text_delta', content: 'Transactions provide consistency.' };
  const done = { type: 'done' };
  assert.equal(verifyChat(sse([text, done, '[DONE]'])), text.content);
  for (const events of [[text], [done, '[DONE]'], [text, '[DONE]'], [text, { type: 'error' }, done, '[DONE]'], [done, text, '[DONE]'], [text, done, '[DONE]', text]]) {
    assert.throws(() => verifyChat(sse(events)));
  }
  assert.throws(() => verifyChat('data: invalid\n\n'));
});

test('audio must be a nonempty structurally valid WAV or MP3', async () => {
  const { verifyAudio } = await verifier();
  const wav = Buffer.alloc(48);
  wav.write('RIFF'); wav.writeUInt32LE(40, 4); wav.write('WAVEfmt ', 8);
  wav.writeUInt32LE(16, 16); wav.writeUInt16LE(1, 20); wav.writeUInt16LE(1, 22);
  wav.writeUInt32LE(16000, 24); wav.writeUInt32LE(32000, 28); wav.writeUInt16LE(2, 32);
  wav.writeUInt16LE(16, 34); wav.write('data', 36); wav.writeUInt32LE(4, 40);
  assert.doesNotThrow(() => verifyAudio('audio/wav', wav));
  for (const [type, data] of [['text/html', wav], ['audio/wav', Buffer.from('RIFFempty')], ['audio/mpeg', Buffer.from('ID3')], ['audio/wav', Buffer.alloc(0)]]) {
    assert.throws(() => verifyAudio(type, data));
  }
});

test('interview accepts only matching round progress and terminal after exact count', async () => {
  const { verifyInterviewAnswer } = await verifier();
  const body = { state: 'questioning', reportReady: false, progress: { answered: 1, target: 5 }, feedback: { score: 70 }, nextQuestion: { id: 'q2', text: 'Explain atomicity' } };
  assert.doesNotThrow(() => verifyInterviewAnswer(body, 1, 5));
  assert.throws(() => verifyInterviewAnswer({ ...body, state: 'completed', reportReady: true }, 1, 5));
  assert.throws(() => verifyInterviewAnswer(body, 2, 5));
  assert.doesNotThrow(() => verifyInterviewAnswer({ ...body, state: 'completed', reportReady: true, progress: { answered: 5, target: 5 }, nextQuestion: null }, 5, 5));
});

test('backend must have pinned Python identity and all model readiness markers', async () => {
  const { verifyBackend } = await verifier();
  const ready = { service: 'offerpilot-python', version: '0.4.2', live: true, ready: true, modelConfigured: true };
  assert.doesNotThrow(() => verifyBackend(ready));
  for (const field of ['service', 'version', 'live', 'ready', 'modelConfigured']) {
    assert.throws(() => verifyBackend({ ...ready, [field]: null }));
  }
});

test('interview NDJSON requires exactly one successful last result envelope', async () => {
  const { interviewResult } = await verifier();
  const result = { type: 'result', status: 200, data: { state: 'completed' } };
  const trace = { type: 'trace', trace: { stage: 'planner' } };
  const body = frames => frames.map(value => JSON.stringify(value)).join('\n') + '\n';
  assert.equal(interviewResult(body([trace, result]), 'application/x-ndjson').state, 'completed');
  for (const frames of [[trace], [result, trace], [result, result], [{ ...result, status: 503 }], [{ ...result, data: { error: 'failure' } }]]) {
    assert.throws(() => interviewResult(body(frames), 'application/x-ndjson'));
  }
});

for (const contentType of ['application/json', 'application/x-ndjson']) {
  test(`malformed ${contentType} error output contains no private response fragment`, async () => {
    const { interviewResult } = await verifier();
    let diagnostic = '';
    try { interviewResult('PRIVATE_PROVIDER_SENTINEL invalid JSON', contentType); }
    catch (error) { diagnostic = String(error.stack); }
    assert.ok(diagnostic.includes('OfferPilot verification failed:'));
    assert.equal(diagnostic.includes('PRIVATE_'), false);
  });
}

test('the configured reporter emits no private assertion, parser or worker output', () => {
  const outputDir = mkdtempSync(join(tmpdir(), 'offerpilot-privacy-'));
  const run = (extra = []) => spawnSync(process.execPath, ['node_modules/@playwright/test/cli.js', 'test', '--config=scripts/fixtures/offerpilot-privacy.config.ts', `--output=${outputDir}`, ...extra], {
    cwd: new URL('..', import.meta.url), encoding: 'utf8', timeout: 30_000,
    env: { ...process.env, OFFERPILOT_E2E_ALLOW_LIVE: '1', OFFERPILOT_USE_MOCK: 'false', OFFERPILOT_E2E_BACKEND_URL: 'http://127.0.0.1:18081' },
  });
  try {
    const result = run();
    assert.equal(result.status, 1, 'synthetic privacy fixtures must fail, without launching a server');
    const output = result.stdout + result.stderr;
    assert.equal(output.includes('PRIVATE_'), false, 'entire emitted output must be private-content-free');
    assert.equal((output.match(/OfferPilot check \d+: failed/g) ?? []).length, 4, 'all four intended failure paths must execute');
    assert.match(output, /failed/);
    // Characterize the same synthetic matcher with the unsafe reporter, capturing
    // everything in memory. This proves the fixture actually generates the private
    // expected/received diagnostics, rather than failing on unrelated plumbing.
    const raw = run(['--reporter=list']);
    assert.equal(raw.status, 1);
    const diagnostic = stripVTControlCharacters(raw.stdout + raw.stderr);
    for (const sentinel of ['PRIVATE_EXPECTED_QUESTION', 'PRIVATE_RENDERED_QUESTION', 'PRIVATE_WORKER_STDOUT', 'PRIVATE_WORKER_STDERR', 'PRIVATE_UNEXPECTED_ERROR']) {
      assert.equal(diagnostic.includes(sentinel), true, 'fixture must exercise intended diagnostic');
    }
    assert.equal(/Expected:.*PRIVATE_EXPECTED_QUESTION/.test(diagnostic), true);
    assert.equal(/Received:.*PRIVATE_RENDERED_QUESTION/.test(diagnostic), true);
  } finally { rmSync(outputDir, { recursive: true, force: true }); }
});

test('acceptance requires actual browser audio decoding with content-free failures', async () => {
  const { chromium } = await import('@playwright/test');
  const checks = await verifier();
  const browser = await chromium.launch({ headless: true, args: ['--disable-gpu'] });
  try {
    const page = await browser.newPage();
    await page.route('**/*', route => route.abort());
    await checks.verifyPlayableAudio(page, 'audio/wav', pcmWave());
    // FFmpeg/LAME-generated 0.1-second mono silence, embedded as bytes so the
    // regression has no encoder executable or network dependency.
    const mp3 = Buffer.from('SUQzBAAAAAAAI1RTU0UAAAAPAAADTGF2ZjU4Ljc2LjEwMAAAAAAAAAAAAAAA//NIxAAAAANIAAAAAExBTUVVVVVMQU1FMy4xMDBVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVV//NIxHwAAANIAAAAAFVVVVVVVVVMQU1FMy4xMDBVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVV//NIxHwAAANIAAAAAFVVVVVVVVVMQU1FMy4xMDBVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVV//NIxHwAAANIAAAAAFVVVVVVVVVMQU1FMy4xMDBVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVV//NIxHwAAANIAAAAAFVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVV', 'base64');
    await checks.verifyPlayableAudio(page, 'audio/mpeg', mp3);
    const corruptFrame = Buffer.alloc(417, 255); corruptFrame.set([255, 251, 144, 0]);
    await assert.rejects(checks.verifyPlayableAudio(page, 'audio/mpeg', corruptFrame), /audio decoding failed/);
    await assert.rejects(checks.verifyPlayableAudio(page, 'audio/mpeg', Buffer.from([255, 251, 144, 0, 0])), /MP3/);
    const unusable = Buffer.alloc(32); unusable.write('PRIVATE_AUDIO_SENTINEL');
    await assert.rejects(checks.verifyPlayableAudio(page, 'audio/wav', unusable), error => !String(error.stack).includes('PRIVATE_'));
  } finally { await browser.close(); }
});

function pcmWave() {
  const wav = Buffer.alloc(48);
  wav.write('RIFF'); wav.writeUInt32LE(40, 4); wav.write('WAVEfmt ', 8);
  wav.writeUInt32LE(16, 16); wav.writeUInt16LE(1, 20); wav.writeUInt16LE(1, 22);
  wav.writeUInt32LE(16000, 24); wav.writeUInt32LE(32000, 28); wav.writeUInt16LE(2, 32);
  wav.writeUInt16LE(16, 34); wav.write('data', 36); wav.writeUInt32LE(4, 40);
  return wav;
}

test('WAV rejects the exact all-zero format review fixture', async () => {
  const { verifyAudio } = await verifier();
  const wav = pcmWave();
  wav.writeUInt16LE(0, 20); wav.writeUInt32LE(0, 28); wav.writeUInt16LE(0, 32); wav.writeUInt16LE(0, 34);
  assert.throws(() => verifyAudio('audio/wav', wav), /WAV/);
});

test('WAV requires consistent supported encoding, alignment, rates and chunks', async () => {
  const { verifyAudio } = await verifier();
  assert.doesNotThrow(() => verifyAudio('audio/wav', pcmWave()));
  for (const [offset, value] of [[20, 7], [22, 0], [24, 0], [28, 1], [32, 1], [34, 0], [34, 12], [40, 3]]) {
    const wav = pcmWave(); wav.writeUInt16LE(value, offset);
    assert.throws(() => verifyAudio('audio/wav', wav), /WAV/);
  }
  const trailing = Buffer.concat([pcmWave(), Buffer.from([0])]); trailing.writeUInt32LE(41, 4);
  assert.throws(() => verifyAudio('audio/wav', trailing), /WAV/);
});

test('MP3 rejects the exact truncated five-byte review fixture', async () => {
  const { verifyAudio } = await verifier();
  assert.throws(() => verifyAudio('audio/mpeg', Buffer.from([255, 251, 144, 0, 0])), /MP3/);
});

test('MP3 requires complete frames with valid version, layer, bitrate and sample rate', async () => {
  const { verifyAudio } = await verifier();
  const frame = Buffer.alloc(417); frame.set([255, 251, 144, 0]); // MPEG1 layer III, 128kbps, 44100Hz
  assert.doesNotThrow(() => verifyAudio('audio/mpeg', frame));
  assert.doesNotThrow(() => verifyAudio('audio/mpeg', Buffer.concat([frame, frame])));
  const tagged = Buffer.concat([Buffer.from([73, 68, 51, 4, 0, 0, 0, 0, 0, 0]), frame]);
  assert.doesNotThrow(() => verifyAudio('audio/mpeg', tagged));
  for (const [offset, value] of [[1, 235], [1, 249], [2, 0], [2, 240], [2, 156], [3, 2]]) {
    const invalid = Buffer.from(frame); invalid[offset] = value;
    assert.throws(() => verifyAudio('audio/mpeg', invalid), /MP3/);
  }
  for (const invalid of [frame.subarray(0, 416), Buffer.concat([frame, frame.subarray(0, 10)]), Buffer.concat([frame, Buffer.from([0])])]) {
    assert.throws(() => verifyAudio('audio/mpeg', invalid), /MP3/);
  }
});
