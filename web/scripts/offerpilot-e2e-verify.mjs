// Acceptance checks never echo private response bodies. Only the playback
// check uses the caller's browser, without network access or audio output.
function requireValue(condition, message) {
  if (!condition) throw new Error(`OfferPilot verification failed: ${message}`);
}

export function parseResponseJSON(text) {
  try { return JSON.parse(text); }
  catch { throw new Error('OfferPilot verification failed: malformed response JSON'); }
}

export function verifyBackend(body) {
  requireValue(body?.service === 'offerpilot-python' && body.version === '0.4.2' && body.live === true && body.ready === true && body.modelConfigured === true, 'backend identity/readiness mismatch');
}

export function verifyChat(body) {
  const frames = body.replaceAll('\r\n', '\n').trim().split('\n\n');
  let text = '', done = false, sentinel = false;
  for (const frame of frames) {
    requireValue(!sentinel, 'data after final sentinel');
    const data = frame.split('\n').filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n');
    requireValue(Boolean(data), 'missing SSE data');
    if (data === '[DONE]') {
      requireValue(done, 'missing done event'); sentinel = true; continue;
    }
    let event;
    try { event = JSON.parse(data); } catch { throw new Error('OfferPilot verification failed: malformed SSE JSON'); }
    requireValue(!done && event.type !== 'error', 'error or data after done');
    if (event.type === 'text_delta') {
      requireValue(typeof event.content === 'string', 'invalid text'); text += event.content;
    } else if (event.type === 'done') done = true;
    else requireValue(['session', 'thinking_delta'].includes(event.type), 'unknown SSE event');
  }
  requireValue(done && sentinel && text.trim() && !text.includes('模拟回复'), 'incomplete or simulated assistant response');
  return text;
}

export function verifyAudio(contentType, value) {
  const data = Buffer.from(value);
  if (/^audio\/(wav|x-wav)(;|$)/i.test(contentType)) {
    requireValue(data.length >= 44 && data.toString('ascii', 0, 4) === 'RIFF' && data.toString('ascii', 8, 12) === 'WAVE' && data.readUInt32LE(4) + 8 === data.length, 'invalid WAV container');
    let format = false, samples = false, alignment = 0, offset = 12;
    while (offset + 8 <= data.length) {
      const kind = data.toString('ascii', offset, offset + 4), size = data.readUInt32LE(offset + 4);
      requireValue(offset + 8 + size <= data.length, 'truncated WAV chunk');
      if (kind === 'fmt ') {
        requireValue(!format && !samples && size >= 16, 'invalid WAV format chunk');
        const encoding = data.readUInt16LE(offset + 8), channels = data.readUInt16LE(offset + 10);
        const rate = data.readUInt32LE(offset + 12), byteRate = data.readUInt32LE(offset + 16);
        alignment = data.readUInt16LE(offset + 20);
        const bits = data.readUInt16LE(offset + 22);
        requireValue((encoding === 1 && [8, 16, 24, 32].includes(bits)) || (encoding === 3 && [32, 64].includes(bits)), 'unsupported WAV encoding');
        requireValue(channels > 0 && rate > 0 && alignment === channels * bits / 8 && byteRate === rate * alignment, 'inconsistent WAV format');
        format = true;
      }
      if (kind === 'data') {
        requireValue(format && !samples && size > 0 && size % alignment === 0, 'invalid WAV sample alignment');
        samples = true;
      }
      offset += 8 + size + (size % 2);
    }
    requireValue(format && samples && offset === data.length, 'missing or invalid WAV chunks');
    return;
  }
  requireValue(/^audio\/(mpeg|mp3)(;|$)/i.test(contentType), 'non-audio content type');
  let offset = 0;
  if (data.toString('ascii', 0, 3) === 'ID3') {
    requireValue(data.length >= 10, 'truncated ID3');
    requireValue([2, 3, 4].includes(data[3]) && data[4] !== 255, 'invalid ID3 version');
    requireValue([...data.subarray(6, 10)].every(value => value < 128), 'invalid ID3 size');
    offset = 10 + ((data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]) + (data[3] === 4 && (data[5] & 16) ? 10 : 0);
  }
  let frames = 0;
  while (offset < data.length) {
    if (frames > 0 && data.length - offset === 128 && data.toString('ascii', offset, offset + 3) === 'TAG') { offset += 128; break; }
    requireValue(offset + 4 <= data.length && data[offset] === 255 && (data[offset + 1] & 224) === 224, 'invalid MP3 frame');
    const version = (data[offset + 1] >> 3) & 3, layer = (data[offset + 1] >> 1) & 3;
    const bitrateIndex = data[offset + 2] >> 4, sampleIndex = (data[offset + 2] >> 2) & 3, padding = (data[offset + 2] >> 1) & 1;
    requireValue(version !== 1 && layer !== 0 && bitrateIndex > 0 && bitrateIndex < 15 && sampleIndex < 3 && (data[offset + 3] & 3) !== 2, 'invalid MP3 header');
    const rates = version === 3
      ? { 3: [32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448], 2: [32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384], 1: [32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320] }
      : { 3: [32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256], 2: [8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160], 1: [8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160] };
    const bitrate = rates[layer][bitrateIndex - 1] * 1000;
    const sampleRate = [44100, 48000, 32000][sampleIndex] / (version === 3 ? 1 : version === 2 ? 2 : 4);
    const frameLength = layer === 3 ? (Math.floor(12 * bitrate / sampleRate) + padding) * 4 : Math.floor((layer === 1 && version !== 3 ? 72 : 144) * bitrate / sampleRate) + padding;
    requireValue(frameLength >= 4 && offset + frameLength <= data.length, 'truncated MP3 frame');
    offset += frameLength;
    frames += 1;
  }
  requireValue(frames > 0 && offset === data.length, 'missing MP3 frames');
}

export function interviewResult(text, contentType) {
  if (!contentType.includes('ndjson')) {
    const body = parseResponseJSON(text); requireValue(body && typeof body === 'object' && !body.error, 'interview error'); return body;
  }
  const frames = text.trim().split('\n').map(line => parseResponseJSON(line));
  const results = frames.filter(frame => frame?.type === 'result');
  requireValue(results.length === 1 && frames.at(-1) === results[0] && results[0].status === 200 && !results[0].data?.error, 'missing or failed terminal interview result');
  return results[0].data;
}

export async function verifyPlayableAudio(page, contentType, value) {
  verifyAudio(contentType, value);
  let playable = false;
  try {
    playable = await page.evaluate(async bytes => {
      let context;
      let timer;
      try {
        context = new AudioContext();
        const decoded = await Promise.race([
          context.decodeAudioData(Uint8Array.from(bytes).buffer),
          new Promise((_, reject) => { timer = setTimeout(() => reject(new Error()), 10_000); }),
        ]);
        return decoded.length > 0 && decoded.numberOfChannels > 0 && Number.isFinite(decoded.duration) && decoded.duration > 0;
      } catch { return false; }
      finally { clearTimeout(timer); if (context) await context.close(); }
    }, [...Buffer.from(value)]);
  } catch { /* Browser/codec errors may contain private data; expose only status. */ }
  requireValue(playable === true, 'audio decoding failed');
}

export function verifyInterviewAnswer(body, answered, total) {
  requireValue(!body?.error && body?.progress?.answered === answered && body.progress.target === total && Number.isFinite(body.feedback?.score), 'interview progress/feedback mismatch');
  if (answered === total) requireValue(body.state === 'completed' && body.reportReady === true && !body.nextQuestion, 'interview did not complete at the requested count');
  else requireValue(body.state === 'questioning' && body.reportReady === false && body.nextQuestion?.id && body.nextQuestion.text?.trim(), 'premature completion or missing next question');
}
