# OfferPilot Python Full Migration Design

**Date:** 2026-12-05

**Status:** Approved

## Objective

Complete the Python migration of the original OfferPilot Go backend while keeping the existing Next.js frontend unchanged. The Python backend must use DeerFlow model configuration, preserve the Go HTTP/JSON/SSE/NDJSON contracts, fail explicitly when model services are unavailable, and remove all production-reachable mock behavior.

## Source Of Truth

- Functional and API reference: `/home/lsx/workplace/Interview-Projects/OfferPilot/backend`
- Target backend: `backend/app/offerpilot`
- Reused frontend: `web`
- Model configuration: DeerFlow `config.yaml` and `deerflow.models.factory.create_chat_model`
- Default model selector: `OFFERPILOT_DEFAULT_MODEL`, interpreted as a DeerFlow model alias

The Go backend is authoritative for status codes, JSON field names, legacy error shapes, SSE events, NDJSON envelopes, persistence behavior, and recovery semantics.

## Global Constraints

1. Do not modify frontend business behavior to compensate for an incompatible backend.
2. Do not silently fall back to mock or fabricated output.
3. Keep model state transitions, persistence, idempotency, and security decisions in deterministic code.
4. Use models only for bounded text generation and schema-validated structured output.
5. Do not expose credentials, provider payloads, private reasoning, complete resumes, or raw interview material in logs or traces.
6. Reuse correct existing Python domain and persistence code before introducing replacements.
7. Keep one shared model instance per DeerFlow model alias and apply bounded concurrency.

## Architecture

```text
DeerFlow config
  -> OfferPilotModelGateway
  -> ChatService
  -> ResumeDiagnostician
  -> ResumeMatcher
  -> Interview agents and deterministic InterviewService
  -> WebCrawler and SpeechService
  -> FastAPI compatibility routes
  -> Existing Next.js BFF and UI
```

FastAPI routes remain thin. They validate transport input, call application services, and map results or errors to the Go-compatible wire contract. Model construction, prompts, validation, retries, persistence, and policy decisions belong outside routers.

## 1. Model Gateway And Lifecycle

Create a single `OfferPilotModelGateway` abstraction with these capabilities:

```python
class OfferPilotModelGateway(Protocol):
    async def stream_chat(
        self,
        messages: list[BaseMessage],
        model_name: str | None = None,
    ) -> AsyncIterator[ModelDelta]: ...

    async def generate_text(
        self,
        messages: list[BaseMessage],
        model_name: str | None = None,
    ) -> ModelResult: ...

    async def generate_structured(
        self,
        messages: list[BaseMessage],
        schema: type[BaseModel],
        model_name: str | None = None,
    ) -> BaseModel: ...
```

Implementation requirements:

- Construct models through `deerflow.models.factory.create_chat_model()`.
- Validate requested aliases against DeerFlow configuration.
- Use asynchronous model streaming for chat.
- Use Pydantic schemas with `with_structured_output()` for structured calls.
- Use LangChain multimodal message parts for resume images.
- Reject images when the selected model does not declare vision support.
- Cache at most one model instance per alias.
- Guard model calls with a configurable semaphore.
- Never import or activate `MockModelClient` in production composition.

FastAPI lifespan must validate the default alias, resolve the model class, construct the default instance, and initialize required services. Invalid local configuration fails startup. Remote authentication, network, timeout, or rate-limit failures are mapped at request time to stable `503 model_unavailable` errors.

The lifecycle does not send a paid model request merely to start the service.

## 2. Chat And SSE

Move chat orchestration into `ChatService`:

1. Get or create the client session.
2. Store the user message.
3. Read the latest 40 user and assistant messages.
4. Prepend the Go-compatible OfferPilot system prompt.
5. Stream through the model gateway.
6. Persist the assistant message only after successful, non-empty completion.

The SSE sequence is:

```text
data: {"type":"session","sessionId":"..."}

data: {"type":"thinking_delta","content":"..."}

data: {"type":"text_delta","content":"..."}

data: {"type":"done","usage":{"inputTokens":123,"outputTokens":45}}

data: [DONE]
```

`thinking_delta` is emitted only when supplied by the provider. On failure, emit a sanitized `error` event followed by `[DONE]`. Do not persist partial assistant output. Client disconnection cancels the downstream model stream.

Validation and status codes must match Go for empty messages, oversized messages, session creation failures, and unavailable chat models.

## 3. Resume Diagnosis

Replace the fixed response in `auxiliary.py` with `ResumeDiagnostician`.

Input:

```json
{"content":"resume text","images":["data:image/png;base64,..."]}
```

Rules:

- Require non-empty text.
- Accept at most three bounded JPEG or PNG data URLs.
- Treat text as the only source for career facts, technologies, and metrics.
- Use images only for layout, hierarchy, density, spacing, pagination, and readability.
- Request a typed `ResumeDiagnosisResult` from the model.
- Run domain validation after Pydantic validation.
- If invalid, perform one repair call containing the previous result and exact validation reason.
- If the repaired result is invalid, return `503 resume_diagnosis_failed`.

The result must contain:

- `overallScore`, `summary`, `strengths`, and `risks`
- `diagnosis` with semantic sections, evidence, issues, suggestions, and rewrites
- `layout`
- `mode` as `multimodal` or `text_only`
- `agent`, `traceId`, and `traceIds`

Validation mirrors Go: score ranges, section count, unique section names, phrase counts, evidence requirements, rewrite length, and layout rules. The production response must never contain the current fixed score or legacy `sections/weaknesses` shape.

## 4. Interview State Machine

Preserve deterministic orchestration around four bounded model agents:

- `ProfileBuilder`
- `QuestionGenerator`
- `AnswerAssessor`
- `ReportGenerator`

The service flow is:

```text
start -> profile and evidence -> coverage plan -> first question -> questioning
answer -> assessment -> deterministic policy -> next question or completed
report -> aggregate persisted turns -> structured report -> completed
```

Deterministic policy must preserve Go behavior:

- Complete after configured question count.
- Ask prerequisite questions for factual errors or very low correctness.
- Reconcile project answers that contradict resume evidence.
- Follow up on weak ownership, metrics, trade-offs, principles, boundaries, or examples.
- Limit a root question to two follow-up levels.
- Raise difficulty after strong answers and lower it after weak answers.
- Clamp assessment dimensions to `1-5` and normalize missing collections.

SQLite persistence stores sessions, source anchors, questions, answers, assessments, decisions, reports, events, and command results. `clientAnswerId` is the idempotency key. Identical replay returns the committed result; reuse with different content returns `409 conflict`. Concurrent answers for one interview are serialized, and answer state plus command result is committed atomically.

Recovery endpoints remain:

- `GET /api/v1/interviews/{id}`
- `GET /api/v1/interviews/{id}/review`
- `GET /api/v1/interviews/{id}/events?after=0&limit=100`

## 5. Interview NDJSON

The request body must be read and validated before returning `StreamingResponse`. This fixes the observed Python stream hang caused by reading the body from inside the response generator.

Streaming and non-streaming routes reuse one validation, execution, and response-mapping path. NDJSON contains zero or more safe `trace` envelopes followed by exactly one `result` envelope:

```json
{"type":"trace","trace":{"id":"...","stage":"materials","label":"Prepare interview evidence","status":"running"}}
{"type":"result","status":200,"data":{"interviewId":"..."}}
```

Trace events may expose stage, status, duration, agent name, and a safe summary. They must not expose chain-of-thought, secrets, complete resumes, or full answers.

After a client disconnects, an already-started interview command continues within the server timeout and commits its idempotent result. The client can retry with the same command ID or recover through snapshot and event endpoints.

## 6. Knowledge Retrieval

Retain the Python BM25 `KnowledgeIndex` and add an `InterviewKnowledgeRetriever` adapter. It accepts interview context, returns a bounded set of entries, and converts them to stable knowledge evidence references used by questions, assessments, and reports.

The model consumes retrieved evidence but does not choose arbitrary files or invent knowledge entries. An empty or failed required index makes readiness fail rather than producing fabricated content.

## 7. Resume Matching

Replace the fixed score in `/api/match` with a structured `ResumeMatcher` result containing:

- score, level, summary, and focus
- matched and missing requirements
- actionable suggestions
- score breakdown
- requirement-to-resume evidence verdicts
- agent and trace identifiers

Require both JD and resume. Validate score consistency and evidence grounding. Allow one structured repair, then return `503 matching_failed` on failure.

## 8. Safe Web Crawler

Implement deterministic fetching first and bounded Agent exploration only for dynamic pages.

Security requirements:

- Allow only public HTTP and HTTPS URLs.
- Reject embedded credentials.
- Reject loopback, private, link-local, multicast, benchmark unless explicitly allowed for tests, and reserved IPv4/IPv6 ranges.
- Resolve and validate every redirect target.
- Disable inherited system proxies.
- Enforce TLS, timeouts, three redirects, and a default 2 MiB response limit.
- Treat fetched content as untrusted input.
- Apply the same URL checks to every Agent tool call.

Return the Go-compatible `text`, `title`, `source`, `provider`, `strategy`, `agent`, `tool`, and trace fields. Preserve Go error codes for invalid, blocked, oversized, empty, timed-out, and failed pages.

## 9. Speech

Retain Mimo and Xunfei behind one `SpeechService` protocol.

- `/api/transcribe` accepts raw audio with `Content-Type` and optional `X-File-Name`, limited to 25 MiB.
- `/api/tts` accepts `text`, optional `voice`, and optional `format`. The current Python `input` field is incompatible and must be removed.
- Missing speech configuration returns an explicit unavailable response.
- Preserve Go legacy speech error shapes because the frontend normalizes them separately.
- `/api/speech/providers` may remain as a Python extension, but availability must reflect real credentials.

## 10. API Errors, Security, And Observability

Introduce one `APIError` model and exception handlers so ordinary endpoints return:

```json
{"error":{"code":"validation_error","message":"...","retryable":false,"field":"content"}}
```

Do not allow FastAPI to wrap this in `detail`. Request models reject unknown fields. Body limits are applied before decoding. Unhandled exceptions return a sanitized `500 internal` response.

Middleware requirements:

- Generate and return request IDs.
- Use constant-time Bearer API key comparison when auth is required.
- Apply the configured CORS allowlist.
- Add security headers.
- Use structured logging instead of `print`.
- Log request ID, method, path, status, duration, and stable error code.
- Never log private payloads or credentials.

Health endpoints derive state from the real dependency container:

- `live` means the process is running.
- `ready` requires the default model, database, knowledge index, and required agents.
- Optional speech status reflects actual provider configuration.
- Crawler, matcher, and resume diagnostician flags reflect instantiated services.

## 11. GPU And Concurrency Safety

- Create one shared model instance per alias for the application lifespan.
- Do not create models per Agent or request.
- Apply a configurable semaphore to model operations.
- Start with conservative concurrency and tune using measured GPU memory.
- Record GPU memory before model initialization, after initialization, and after repeated chat, resume, and interview calls.
- Repeated requests must not cause monotonically increasing GPU memory.
- Release model references during shutdown; do not call GPU cache cleanup inside ordinary requests.

## 12. Test Strategy

Port Go fixtures and contracts before implementation. Tests are layered:

1. Model gateway tests with injected fake chat models.
2. Agent schema, validation, repair, and failure tests.
3. Interview policy, idempotency, concurrency, persistence, recovery, and privacy tests.
4. HTTP contract tests for JSON, errors, SSE, NDJSON, limits, auth, CORS, and health.
5. Crawler SSRF, redirect, size, timeout, and extraction tests.
6. Frontend integration tests against the Python backend.
7. Browser tests for chat, resume diagnosis, JD import, complete interview, report, refresh recovery, ASR, and TTS.
8. GPU memory soak checks with the configured model.

No unit or contract test requires live paid model access. Live model smoke tests are separate, explicitly enabled integration tests.

## 13. Migration Sequence

1. Port the Go compatibility fixtures and make them fail against Python.
2. Implement the model gateway, dependency container, lifecycle, and health.
3. Implement chat and SSE.
4. Implement resume diagnosis and resume matching.
5. Complete interview agents, deterministic service, persistence, and recovery.
6. Fix NDJSON streaming and trace privacy.
7. Complete knowledge integration, crawler, speech, errors, auth, and limits.
8. Run backend, frontend, browser, restart-recovery, and GPU soak verification.

Each stage must produce independently testable behavior. Do not proceed by replacing every module at once.

## Acceptance Criteria

- The existing frontend works without Python-specific business changes.
- Go and Python contract fixtures match in status codes and wire shapes.
- No production path returns mock responses, fixed 70/75 scores, or canned profiles.
- Invalid model configuration fails startup or readiness explicitly.
- Runtime model failures return stable `503` errors.
- Resume diagnosis returns complete diagnosis, risks, layout, mode, and agent data.
- Interview start, answer, report, snapshot, review, and events work after restart.
- Answer retries are idempotent and do not duplicate model calls or persistence.
- Crawler SSRF and response-limit tests pass.
- Auth, body limits, error shapes, and trace privacy tests pass.
- Backend tests, frontend tests, and browser workflows pass.
- Only expected model instances occupy GPU memory, and repeated workflows do not produce unbounded growth.

## Out Of Scope

- Redesigning the frontend.
- Changing the Go wire contract for aesthetic reasons.
- Adding new model providers outside DeerFlow configuration.
- Replacing the existing knowledge corpus.
- Unrelated DeerFlow refactors.
