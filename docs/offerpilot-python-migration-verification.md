# OfferPilot Python Migration Verification

Date: 2026-12-06. Final unified fix wave plus authorized five-finding closure, baseline `9652fcf`.

This record supersedes the earlier task-12 verification. Detailed design changes,
file inventory, red/green evidence and deviations are in the
[final fix report](../.superpowers/sdd/2026-12-05-offerpilot-python-full-migration/final-fix-report.md).
The scoped re-review found three Important and two Minor residual issues; the
[closure fix report](../.superpowers/sdd/2026-12-05-offerpilot-python-full-migration/closure-fix-report.md)
records their exact red/green evidence. Closure implementation and offline checks
are ready for independent re-review; live acceptance remains UNVERIFIED.

## Fresh offline verification

Commands below run in `backend/` unless prefixed with `cd web`.

| Command | Exit | Result |
| --- | --- | --- |
| `OFFERPILOT_LIVE_SMOKE=0 DEERFLOW_LIVE_TESTS=0 uv run pytest tests/offerpilot -q --disable-warnings --tb=short` | 0 | 796 passed, 1447 deprecation warnings, 12.42 s |
| `OFFERPILOT_LIVE_SMOKE=0 DEERFLOW_LIVE_TESTS=0 uv run pytest -q -rs --disable-warnings --tb=short` | 0 | 1468 passed, 3 skipped, 1456 warnings, 31.10 s |
| `uv run pytest tests/offerpilot/test_final_security.py tests/offerpilot/test_final_speech.py tests/offerpilot/test_final_interview.py tests/offerpilot/test_final_crawler.py tests/offerpilot/test_interview_stream.py -q --disable-warnings --tb=short` | 0 | 98 passed, 140 warnings |
| `uv run pytest tests/offerpilot/test_final_crawler.py tests/offerpilot/test_final_speech.py tests/offerpilot/test_crawler_security.py tests/offerpilot/test_crawler_api.py tests/offerpilot/test_speech_contract.py -q --disable-warnings --tb=short` | 0 | 201 passed, 4 warnings |
| `uv run ruff check app/offerpilot tests/offerpilot` | 0 | All checks passed |
| `uv run ruff check .` | 0 | All checks passed, including legacy eval modules |
| Changed-file Ruff format checks, exact commands below | 0 | 38 tracked + 9 new Python files already formatted |
| `uv run pytest scripts/test_offerpilot_soak_verify.py scripts/test_offerpilot_gpu_analyze.py -q` | 0 | 22 passed |
| `bash -n scripts/offerpilot_gpu_soak.sh scripts/offerpilot_restart_recovery.sh` | 0 | Both scripts parse |
| `OFFERPILOT_GPU_SOAK_ALLOW_LIVE= bash scripts/offerpilot_gpu_soak.sh --preflight` | 0 | Isolated default port 18082 free; no service started |
| `OFFERPILOT_GPU_SOAK_ALLOW_LIVE= bash scripts/offerpilot_gpu_soak.sh` | 1, expected | Explicit live authorization required before startup |
| `OFFERPILOT_RESTART_RECOVERY_ALLOW_LIVE= bash scripts/offerpilot_restart_recovery.sh` | 1, expected | Explicit live authorization required before startup |
| `cd web && node --test scripts/offerpilot-e2e-preflight.test.mjs scripts/offerpilot-e2e-verify.test.mjs` | 0 | 19 passed, including synthetic offline Chromium DOM/codec checks |
| `cd web && npm run test:e2e -- --list` | 0 | 3 Chromium tests discovered, no live authorization or server startup |
| `cd web && npm run build` | 0 | Compiled, TypeScript checked, 14 pages generated |
| `git diff --check` from repository root | 0 | No whitespace errors |

Format checks from `backend/`:

```bash
git diff --relative --name-only --diff-filter=AM -z -- '*.py' | xargs -0 -r uv run ruff format --check
git ls-files --others --exclude-standard -z -- '*.py' | xargs -0 -r uv run ruff format --check
```

The three default skips are `tests/test_client_live.py` (requires explicit
`DEERFLOW_LIVE_TESTS=1`), `test_offerpilot_phase2a.py` (configured model smoke) and
`test_speech_service.py` (speech roundtrip), both requiring
`OFFERPILOT_LIVE_SMOKE=1`. Existing private config alone no longer enables them.
The root smoke scripts use synchronous pytest entrypoints, temporary storage
where applicable and assertions rather than private-result printing.

## What the acceptance tools now enforce

E2E configuration validates numeric isolated ports, rejects 3000/8081 and
requires an explicit `http://127.0.0.1:<port>` backend URL. It passes that URL to
the owned Next.js server's `BACKEND_URL`; server reuse is disabled. Discovery
does not start a server or authorize model calls. Each live test checks direct
and BFF health service/version/readiness markers. Trace, screenshot and video
capture are off, and test output is not retained.
Execution now uses a status-only reporter: no error text, titles, steps,
attachments or worker stdout/stderr are printed. JSON/NDJSON parse failures have
fixed messages; content-sensitive UI checks poll booleans. Retain this reporter
for private live runs (do not override `--reporter`). Offline sentinel tests
capture the entire child-process output and compare it against an intentionally
unsafe list-reporter control, including a real mismatched synthetic DOM question.

Chat requires nonempty assistant `text_delta`, a successful `done`, then final
`[DONE]`, with no error or post-terminal data. Resume checks the actual BFF
`/api/resume` response as well as visible UI completion. Interview waits for
terminal JSON/NDJSON actions, validates exactly five answer/progress transitions,
rejects early reports, verifies reload restoration and requires a final report.
TTS requires supported, internally consistent WAV encoding/alignment or complete
MPEG frames, followed by successful browser decoding with nonempty samples and
duration (or the existing observed browser-speech fallback), never just HTTP 200.
The exact five-byte MP3 and zero-format WAV review fixtures are rejected. Codec
tests use a generated PCM fixture and embedded LAME silence, with all page network
requests blocked and GPU disabled. Installed Chromium is required. These checks
neither start application servers nor prove speaker playback or live TTS quality.

Static crawl discovery preserves script/API/document roles and scans scripts
regardless of MIME; scripts cannot be published as JD. Discovered results require
structured job JSON or HTML body evidence. Normal and provider requests share
safe timeout normalization; both HTTPX and wall-clock timeouts return 408
`crawl_timeout`. MiMo requires 2xx before parsing; 3xx bodies cannot become ASR/TTS
successes. These changes retain the existing transport security and read limits.

GPU soak defaults to isolated port 18082, binds the process to that exact
loopback address/port, and uses a mode-700 temporary directory and dedicated
SQLite DB. Any occupied port fails before startup. Linux `/proc` checks prove
the listener belongs to the process tree started by the harness before health
or inference results are accepted. Chat SSE, diagnosis, interview start/answer
and report bodies must satisfy terminal contracts. Samples still use the shared
PID/memory analyzer, rejecting unowned GPUs, PID replacement/disappearance and
monotonic growth beyond tolerance. Cleanup addresses only its own process group
and temporary artifacts. No actual GPU sample was collected in this wave.

## Safety, scope and limitations

- No production mock/fabricated fallback entrypoints remain under
  `backend/app/offerpilot`; the old files and public knowledge list/search router
  were deleted. Ordinary knowledge DTOs use opaque references. The intentionally
  preserved authenticated answered-question review endpoint remains able to
  return its bounded reference body; it is not a public corpus API.
- `web/src` has no changes. The reference Go backend is unchanged; its parent
  repository has unrelated pre-existing files outside backend, left untouched.
  No private config, lockfile or dependency changes were made in this wave.
- No user-owned service was started, stopped, reused or restarted. No live E2E,
  GPU inference or crawler website request was performed. No successful live
  model/speech inference or paid request is evidenced.
- Deviation: during the first invalid-WAV regression, a missing WebSocket fake
  allowed an actual Xunfei connection attempt with literal dummy credentials
  `app`/`key`/`secret`. It failed immediately as provider-unavailable. A throwing
  connection fake was added before the red rerun; subsequent speech verification
  used explicit offline transports. We cannot truthfully claim zero external
  connection attempts. No successful/paid inference was observed.
- Node is 22.22.3, outside the declared >=24 <25 range. The build succeeds but
  emits the existing stale Browserslist-data warning. Backend deprecation
  warnings remain; they are not newly waived test failures.

## UNVERIFIED live gates

Real configured-provider protocol compatibility, live log-leak inspection,
browser E2E, live restart recovery, GPU PID/memory soak and inference latency
remain UNVERIFIED. Offline fixtures prove code contracts, not external service
availability or model quality. There was no authorization to run those workflows.

After explicit authorization and provisioning an isolated backend, E2E requires:

```bash
OFFERPILOT_E2E_ALLOW_LIVE=1 OFFERPILOT_USE_MOCK=false \
OFFERPILOT_E2E_BACKEND_URL=http://127.0.0.1:18081 npm run test:e2e
```

Run the restart and GPU scripts only with their respective explicit allow-live
variables. Keep ports isolated and capture only safe status/count/aggregate
memory evidence. The implementation is ready for the scoped re-review; these
live gates must not be relabeled as passed based on offline results.
