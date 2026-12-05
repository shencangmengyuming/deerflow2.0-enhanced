# OfferPilot Python Migration Verification

Date: 2026-12-05

This document separates evidence collected in this workspace from live checks
that were intentionally not claimed. It contains no credentials, provider
payloads, complete resume, interview answer, model output, or private knowledge.

## Verified in this environment

### Backend

- `cd backend && uv run pytest tests/offerpilot -q --tb=short`
  - Exit: 0
  - Result: 723 passed, 1385 existing deprecation warnings, 12.08 seconds.
- `cd backend && uv run ruff check app/offerpilot tests/offerpilot`
  - Exit: 1
  - Result: 16 existing findings in untouched legacy files:
    `infrastructure/agents/stub_agents.py`, `infrastructure/llm/client.py`,
    `infrastructure/llm/mock_client.py`, and
    `infrastructure/speech/xunfei_client.py`.
  - This acceptance command is not passing and is not reported as passing.

### Frontend and browser-test infrastructure

- `cd web && npm install --save-dev @playwright/test@1.59.1 --registry=https://registry.npmmirror.com`
  - Exit: 0; three packages added and `package-lock.json` updated by npm.
  - npm warned that local Node 22.22.3 does not satisfy the project's declared
    Node `>=24 <25` engine. The warning remains an environment limitation.
- `cd web && OFFERPILOT_E2E_ALLOW_LIVE=1 OFFERPILOT_USE_MOCK=false npm run test:e2e -- --list`
  - Exit: 0
  - Result: 3 Chromium tests in one file were discovered and compiled:
    chat output, resume diagnosis/layout, and short interview/reload/TTS/report.
- `cd web && npx playwright install chromium`
  - Exit: 0; the installed Chromium cache was accepted without download.
- `cd web && npx tsc --noEmit`
  - Exit: 0.
- `cd web && npm run build`
  - Exit: 0; Next.js 16.2.12 compiled, type-checked, generated 14 static pages,
    and listed all expected dynamic API routes.
  - The build emitted an existing stale Browserslist-data warning.

The Playwright tests do not intercept backend routes or provide fake model
responses. They use the existing visible labels and exercise the Next.js BFF.
Configuration loading now fails closed unless live calls are explicitly
authorized and `OFFERPILOT_USE_MOCK` is exactly `false`. The web server uses an
isolated port (3300 by default) and `reuseExistingServer: false`, so an unknown
already-running Next.js process cannot satisfy the run. The four-case Node
preflight self-test covers mock enabled, mock unknown, live authorization
missing, and the explicitly authorized/mock-disabled case.
The interview test selects the minimum UI-supported five questions, reloads
while the first question is active, verifies restoration, submits all answers,
and requests the report. The TTS check accepts only a successful backend audio
response or an observed browser speech-synthesis fallback.

### GPU soak harness

- `cd backend && bash -n scripts/offerpilot_gpu_soak.sh`
  - Exit: 0.
- `cd backend && bash scripts/offerpilot_gpu_soak.sh`
  - Exit: 1 before startup, as designed, with the message requiring explicit
    `OFFERPILOT_GPU_SOAK_ALLOW_LIVE=1` authorization.

The harness captures `nvidia-smi` before startup, starts one backend in a new
process group, waits for readiness, performs 10 chat calls, 5 resume diagnoses,
and 3 one-question interviews sequentially, and samples after initialization
and after each group. The production harness and seven-case offline self-test
share `offerpilot_gpu_analyze.py`: it subtracts baseline GPU PIDs, accepts only
new PIDs owned by the verifier backend process tree, fails on unowned PIDs or
any PID-set replacement/disappearance, and reports only owned-process count and
aggregate memory. A sequence is a monotonic leak only when every initialized
sample is non-decreasing, at least one step grows, and final-minus-initialized
memory exceeds the configurable 512 MiB tolerance. Cleanup targets only the
process group it started. Random non-sensitive run IDs prevent idempotency-key
collisions across repeated runs.

### Restart recovery harness

- `cd backend && bash -n scripts/offerpilot_restart_recovery.sh`
  - Exit: 0.
- `cd backend && bash scripts/offerpilot_restart_recovery.sh`
  - Exit: 1 before startup, as designed, requiring explicit live authorization.

When `OFFERPILOT_RESTART_RECOVERY_ALLOW_LIVE=1` is supplied, the harness binds
an isolated port (18081 by default), uses a mode-700 temporary directory and a
dedicated SQLite database, and starts the backend in its own process group. It
creates an interview, commits one answer, stops only that process group,
restarts with the same database, then requires 200 responses for snapshot,
review, and events and checks matching interview/question/turn/event state.
It prints only status/count evidence, never request or response bodies.

## Model and GPU configuration evidence

- Configured OfferPilot alias: `gpt-4`, from `backend/.env` key
  `OFFERPILOT_DEFAULT_MODEL`; no credential value was read or recorded.
- The lifecycle creates one `OfferPilotModelGateway`. Its alias cache creates at
  most one model instance per alias, and one semaphore covers all gateway calls.
- Measured live instance count: not collected. The live soak was not authorized,
  so this document does not convert the code-level single-instance invariant
  into a measured GPU-instance claim.
- `nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader,nounits`
  was available and returned no compute rows during the preflight check.
- GPU memory samples before startup, after initialization, after chat, after
  resume diagnosis, and after interviews: not collected because the live soak
  did not run.

## Not verified: live browser, restart, and GPU workflows

The following acceptance checks remain unverified and must not be interpreted
as passing:

1. `cd web && OFFERPILOT_E2E_ALLOW_LIVE=1 OFFERPILOT_USE_MOCK=false npm run
   test:e2e` was not run against model workflows. The explicit authorization
   was not provided. The harness now starts its own frontend and will reject an
   occupied isolated port rather than reuse an unknown service.
2. `OFFERPILOT_RESTART_RECOVERY_ALLOW_LIVE=1 bash
   scripts/offerpilot_restart_recovery.sh` was not run because live model calls
   were not authorized. No interview ID or recovery response is claimed.
3. `OFFERPILOT_GPU_SOAK_ALLOW_LIVE=1 bash scripts/offerpilot_gpu_soak.sh` was not
   run. Port 8081 was occupied, and the explicit live authorization flag was not
   provided. No GPU memory growth or backend GPU PID-count result is claimed.

To collect the missing evidence safely, authorize the configured local/paid
model calls explicitly and run the three commands above. The E2E and restart
harnesses use isolated default ports, while the GPU soak still refuses the
configured backend URL if it is occupied. Record only status codes, counts, and
aggregate memory measurements.

## Final review gate observations

- Production search found no `模拟回复`, fixed resume score 70, fixed match score
  75, or `crawler not fully implemented` string under `backend/app/offerpilot`.
- The old `infrastructure/llm/mock_client.py` still defines `MockModelClient`,
  and `infrastructure/llm/client.py` still has a conditional import/construction
  branch. The current lifespan composition uses `OfferPilotModelGateway`, but
  the final broad reviewer must decide whether the legacy wrapper remains a
  production-reachable acceptance failure. This task does not hide or mark it
  complete.
- Frontend production source was not modified. Task 12 changes only Playwright
  infrastructure and dependency metadata under `web`.
- Full Python-versus-Go fixture comparison for every public endpoint is not
  claimed by Task 12; prior task contract suites are evidence, and the final
  whole-workspace review must audit remaining endpoint coverage.
- Live service logs were not inspected because this task did not own the running
  services and did not issue private workflow requests. Log-leak acceptance
  therefore remains unverified in a real provider run.
