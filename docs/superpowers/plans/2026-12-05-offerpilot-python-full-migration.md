# OfferPilot Python Full Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the incomplete OfferPilot Python backend with a production implementation that uses DeerFlow-configured models and matches the original Go backend contracts without frontend business changes.

**Architecture:** A single application-lifespan model gateway creates and caches DeerFlow chat models. Thin FastAPI routes call typed chat, resume, matching, interview, crawler, and speech services; deterministic application code owns validation, policy, persistence, idempotency, and error mapping.

**Tech Stack:** Python 3.12+, FastAPI, Pydantic, LangChain 1.x, DeerFlow harness, SQLite, httpx, pytest, Next.js 16, Playwright Test.

**Spec:** `docs/superpowers/specs/2026-12-05-offerpilot-python-full-migration-design.md`

## Global Constraints

- DeerFlow `config.yaml` is the only LLM provider configuration source.
- `OFFERPILOT_DEFAULT_MODEL` names a DeerFlow model alias.
- Production code must never silently select `MockModelClient` or fabricate output.
- The Go backend is authoritative for status codes, JSON fields, SSE events, NDJSON envelopes, persistence, and recovery behavior.
- Frontend business code remains unchanged; test-only frontend files and scripts may be added.
- One shared model instance is allowed per alias, with bounded concurrent operations.
- Model, resume, answer, audio, and credential content must not appear in logs or traces.
- The current checkout has no `.git` directory. Do not initialize Git without user instruction. Run each commit step only after a repository root is provided; otherwise record the task diff and continue.

---

## File Structure

Create focused packages under `backend/app/offerpilot`:

```text
api/errors.py                         Stable API error model and handlers
api/dependencies.py                   Typed dependency accessors
model_gateway/gateway.py              DeerFlow model creation and invocation
model_gateway/messages.py             Text, thinking, usage, and image normalization
model_gateway/errors.py               Model error taxonomy
chat/service.py                       Session-aware chat streaming
chat/schemas.py                       Chat requests and stream events
resume_diagnosis/agent.py             Resume diagnosis orchestration
resume_diagnosis/schemas.py           Public and internal Pydantic schemas
resume_diagnosis/validation.py        Go-compatible domain validation
job_match/agent.py                    JD/resume matching orchestration
job_match/schemas.py                  Matcher schemas
interview/agents.py                   Profile, question, assessment, report adapters
interview/tracing.py                  Safe execution trace events
crawler/security.py                   URL and resolved-address validation
crawler/fetcher.py                    Bounded HTTP fetcher
crawler/extractors.py                 HTML and embedded-job extraction
crawler/service.py                    Deterministic-first crawl orchestration
```

Keep the existing interview domain and persistence packages unless a test proves a required Go behavior is missing.

---

### Task 1: Compatibility Test Harness And API Errors

**Files:**
- Create: `backend/tests/offerpilot/__init__.py`
- Create: `backend/tests/offerpilot/conftest.py`
- Create: `backend/tests/offerpilot/test_error_contract.py`
- Create: `backend/app/offerpilot/api/errors.py`
- Modify: `backend/app/offerpilot/api/app.py`

**Interfaces:**
- Produces: `APIError(code, message, status_code, retryable, field=None)`
- Produces: `install_exception_handlers(app: FastAPI) -> None`
- Produces: `offerpilot_client` pytest fixture with injected application dependencies

- [ ] **Step 1: Write the failing error-contract tests**

```python
def test_api_error_is_not_wrapped_in_detail(offerpilot_client):
    response = offerpilot_client.post("/api/resume/diagnose", json={"content": ""})
    assert response.status_code == 400
    assert response.json() == {
        "error": {
            "code": "validation_error",
            "message": "resume content is required",
            "retryable": False,
            "field": "content",
        }
    }


def test_invalid_json_has_go_compatible_shape(offerpilot_client):
    response = offerpilot_client.post(
        "/api/match",
        content=b"{",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json() == {
        "error": {
            "code": "invalid_json",
            "message": "Invalid JSON",
            "retryable": False,
        }
    }
```

- [ ] **Step 2: Run the tests and verify the current `detail` wrapper failure**

Run: `cd backend && uv run pytest tests/offerpilot/test_error_contract.py -q`

Expected: FAIL because FastAPI currently returns `detail`-wrapped errors or route-specific shapes.

- [ ] **Step 3: Implement the stable error type and handlers**

```python
class APIError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status_code: int,
        retryable: bool,
        field: str | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retryable = retryable
        self.field = field

    def payload(self) -> dict[str, object]:
        error: dict[str, object] = {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.field:
            error["field"] = self.field
        return {"error": error}
```

Register handlers for `APIError`, request validation errors, invalid JSON, and unhandled exceptions. Ensure handlers return `Cache-Control: no-store`.

- [ ] **Step 4: Add strict request parsing helpers**

Create helpers that enforce body limits before JSON decoding and reject unknown fields through Pydantic `ConfigDict(extra="forbid")` request models.

- [ ] **Step 5: Run the focused contract tests**

Run: `cd backend && uv run pytest tests/offerpilot/test_error_contract.py -q`

Expected: PASS.

- [ ] **Step 6: Commit when a Git repository is available**

```bash
git add backend/app/offerpilot/api backend/tests/offerpilot
git commit -m "test(offerpilot): establish API error contracts"
```

---

### Task 2: DeerFlow Model Gateway

**Files:**
- Create: `backend/app/offerpilot/model_gateway/__init__.py`
- Create: `backend/app/offerpilot/model_gateway/errors.py`
- Create: `backend/app/offerpilot/model_gateway/messages.py`
- Create: `backend/app/offerpilot/model_gateway/gateway.py`
- Create: `backend/tests/offerpilot/test_model_gateway.py`
- Modify: `backend/app/offerpilot/config/settings.py`
- Delete after callers migrate: `backend/app/offerpilot/infrastructure/llm/client.py`
- Delete after callers migrate: `backend/app/offerpilot/infrastructure/llm/mock_client.py`

**Interfaces:**
- Produces: `ModelDelta(text: str = "", thinking: str = "")`
- Produces: `ModelUsage(input_tokens: int = 0, output_tokens: int = 0)`
- Produces: `OfferPilotModelGateway.stream_chat(...)`
- Produces: `OfferPilotModelGateway.generate_text(...)`
- Produces: `OfferPilotModelGateway.generate_structured(...)`
- Consumes: `deerflow.models.factory.create_chat_model(name)`

- [ ] **Step 1: Write gateway tests with a fake chat model**

```python
def test_gateway_caches_one_model_per_alias():
    created: list[str] = []

    def factory(name: str):
        created.append(name)
        return FakeChatModel([AIMessageChunk(content="ok")])

    gateway = OfferPilotModelGateway(factory=factory, default_model="primary", max_concurrent=1)
    asyncio.run(gateway.generate_text([HumanMessage(content="one")]))
    asyncio.run(gateway.generate_text([HumanMessage(content="two")]))
    assert created == ["primary"]


def test_gateway_rejects_unknown_alias():
    gateway = OfferPilotModelGateway(
        factory=lambda name: (_ for _ in ()).throw(ValueError(f"Model {name} not found in config")),
        default_model="missing",
        max_concurrent=1,
    )
    with pytest.raises(ModelNotFoundError):
        asyncio.run(gateway.initialize())
```

Also test structured output, image message normalization, thinking extraction, usage extraction, semaphore enforcement, and provider exception sanitization.

- [ ] **Step 2: Run the gateway tests and verify they fail**

Run: `cd backend && uv run pytest tests/offerpilot/test_model_gateway.py -q`

Expected: FAIL because the gateway package does not exist.

- [ ] **Step 3: Implement error and message types**

```python
@dataclass(frozen=True)
class ModelDelta:
    text: str = ""
    thinking: str = ""


@dataclass(frozen=True)
class ModelUsage:
    input_tokens: int = 0
    output_tokens: int = 0
```

Define `ModelNotFoundError`, `VisionNotSupportedError`, `ModelUnavailableError`, and `ModelOutputInvalidError` without embedding raw provider payloads.

- [ ] **Step 4: Implement model creation, caching, and concurrency**

Use an alias-keyed cache protected by an async lock. Call `create_chat_model(alias)` only once per alias. Wrap invocations with `asyncio.Semaphore(max_concurrent)`.

- [ ] **Step 5: Implement current LangChain invocation paths**

- `stream_chat`: iterate `model.astream(messages)` and normalize text, thinking, and usage metadata.
- `generate_text`: call `model.ainvoke(messages)` and reject empty content.
- `generate_structured`: call `model.with_structured_output(schema).ainvoke(messages)` and validate the returned Pydantic object.
- Multimodal input: send text and image content blocks; validate `supports_vision` from DeerFlow model configuration before invocation.

- [ ] **Step 6: Run gateway tests and model-factory regression tests**

Run: `cd backend && uv run pytest tests/offerpilot/test_model_gateway.py tests/test_model_factory.py tests/test_model_config.py -q`

Expected: PASS.

- [ ] **Step 7: Commit when available**

```bash
git add backend/app/offerpilot/model_gateway backend/app/offerpilot/config/settings.py backend/tests/offerpilot/test_model_gateway.py
git commit -m "feat(offerpilot): add DeerFlow model gateway"
```

---

### Task 3: Application Lifespan, Dependency Container, And Health

**Files:**
- Create: `backend/app/offerpilot/api/dependencies.py`
- Create: `backend/tests/offerpilot/test_lifecycle_health.py`
- Modify: `backend/app/offerpilot/api/app.py`
- Modify: `backend/app/offerpilot/api/routers/health.py`
- Modify: `backend/run_offerpilot.py`

**Interfaces:**
- Produces: `OfferPilotServices` immutable dependency container
- Produces: `get_services(request: Request) -> OfferPilotServices`
- Consumes: initialized model gateway, database, knowledge index, speech service, crawler, and agents

- [ ] **Step 1: Write failing health tests**

```python
def test_readiness_uses_real_component_state(unready_client):
    response = unready_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["ready"] is False


def test_health_does_not_claim_missing_agents(services_client):
    response = services_client.get("/health")
    body = response.json()
    assert body["modelConfigured"] is True
    assert body["resumeDiagnosticianConfigured"] is False
    assert body["matcherConfigured"] is False
```

- [ ] **Step 2: Run and observe the hard-coded health failure**

Run: `cd backend && uv run pytest tests/offerpilot/test_lifecycle_health.py -q`

Expected: FAIL because readiness and agent flags are hard-coded true.

- [ ] **Step 3: Define the dependency container**

Use a frozen dataclass whose optional fields represent truly optional capabilities. Store one instance at `app.state.offerpilot_services`.

- [ ] **Step 4: Build dependencies in FastAPI lifespan**

Initialize in this order: settings, database migrations, knowledge index, model gateway, chat service, interview agents/service, resume diagnostician, matcher, crawler, and speech. Configuration errors abort startup. Optional speech credentials leave speech unavailable without creating a stub.

- [ ] **Step 5: Replace hard-coded health responses**

`/health/live` always reports process liveness. `/health/ready` returns 503 until required components exist. `/health` derives every capability flag and knowledge count from `OfferPilotServices`.

- [ ] **Step 6: Run lifecycle and startup tests**

Run: `cd backend && uv run pytest tests/offerpilot/test_lifecycle_health.py -q`

Expected: PASS.

- [ ] **Step 7: Commit when available**

```bash
git add backend/app/offerpilot/api backend/run_offerpilot.py backend/tests/offerpilot/test_lifecycle_health.py
git commit -m "feat(offerpilot): make startup and health reflect real services"
```

---

### Task 4: Real Chat Service And SSE Contract

**Files:**
- Create: `backend/app/offerpilot/chat/__init__.py`
- Create: `backend/app/offerpilot/chat/schemas.py`
- Create: `backend/app/offerpilot/chat/service.py`
- Create: `backend/tests/offerpilot/test_chat_sse.py`
- Modify: `backend/app/offerpilot/api/routers/session.py`
- Modify: `backend/app/offerpilot/api/app.py`

**Interfaces:**
- Consumes: `OfferPilotModelGateway`, `SessionStore`, `ChatMemory`
- Produces: `ChatService.stream(ChatRequest) -> AsyncIterator[str]`
- Produces SSE events: `session`, `thinking_delta`, `text_delta`, `done` or `error`, then `[DONE]`

- [ ] **Step 1: Port the Go chat history and SSE tests**

```python
def test_chat_keeps_history_for_client_session(chat_client, recording_gateway):
    first = collect_sse(chat_client, "browser-session", "开始面试")
    second = collect_sse(chat_client, "browser-session", "这是我的 RAG 项目回答")
    assert first[0] == {"type": "session", "sessionId": "browser-session"}
    assert recording_gateway.calls[1][1:] == [
        ("user", "开始面试"),
        ("assistant", "请介绍一个你做过的 RAG 项目。"),
        ("user", "这是我的 RAG 项目回答"),
    ]
    assert second[-1] == "[DONE]"


def test_default_chat_never_returns_mock_text(chat_client):
    events = collect_sse(chat_client, "session-a", "诊断这段回答")
    rendered = "".join(event.get("content", "") for event in events if isinstance(event, dict))
    assert "这是一个模拟回复" not in rendered
```

- [ ] **Step 2: Run tests and verify the canned-response failure**

Run: `cd backend && uv run pytest tests/offerpilot/test_chat_sse.py -q`

Expected: FAIL because `session.py` emits the hard-coded mock string.

- [ ] **Step 3: Implement typed chat requests and SSE serialization**

Validate `message`, `sessionId`, and model alias. Serialize compact UTF-8 JSON with exactly two newlines after each SSE event.

- [ ] **Step 4: Implement `ChatService`**

Build the system-plus-history message list, stream normalized deltas, accumulate assistant text, and persist it only after successful completion. On gateway failure emit a sanitized `error` event and do not write assistant memory.

- [ ] **Step 5: Replace the route implementation**

Return `StreamingResponse(service.stream(request), media_type="text/event-stream")` with Go-compatible cache and connection headers. Remove all simulated character streaming.

- [ ] **Step 6: Run chat tests and verify live cancellation behavior with a fake blocked stream**

Run: `cd backend && uv run pytest tests/offerpilot/test_chat_sse.py -q`

Expected: PASS, including a test that closes the response and observes cancellation in the fake gateway.

- [ ] **Step 7: Commit when available**

```bash
git add backend/app/offerpilot/chat backend/app/offerpilot/api/routers/session.py backend/tests/offerpilot/test_chat_sse.py
git commit -m "feat(offerpilot): stream real chat responses"
```

---

### Task 5: Multimodal Resume Diagnostician

**Files:**
- Create: `backend/app/offerpilot/resume_diagnosis/__init__.py`
- Create: `backend/app/offerpilot/resume_diagnosis/schemas.py`
- Create: `backend/app/offerpilot/resume_diagnosis/validation.py`
- Create: `backend/app/offerpilot/resume_diagnosis/agent.py`
- Create: `backend/tests/offerpilot/test_resume_diagnosis.py`
- Modify: `backend/app/offerpilot/api/routers/auxiliary.py`
- Modify: `backend/app/offerpilot/api/app.py`

**Interfaces:**
- Produces: `ResumeDiagnosisRequest(content, images)`
- Produces: `ResumeDiagnosisResult` matching the Go JSON contract
- Consumes: `OfferPilotModelGateway.generate_structured`

- [ ] **Step 1: Port the Go result and validation tests**

```python
def test_text_only_diagnosis_contract(resume_client):
    response = resume_client.post(
        "/api/v1/resume/diagnose",
        json={"content": "完整简历内容" * 400, "images": []},
    )
    assert response.status_code == 200
    result = response.json()
    assert result["mode"] == "text_only"
    assert result["layout"]["score"] == 0
    assert 4 <= len(result["diagnosis"]) <= 9
    assert result["agent"] == "resume_diagnostician"


def test_invalid_first_result_is_repaired_once(fake_gateway, diagnostician):
    fake_gateway.structured_results = [invalid_resume_result(), valid_resume_result()]
    result = asyncio.run(diagnostician.diagnose(ResumeDiagnosisRequest(content="resume", images=[])))
    assert result.overallScore == 82
    assert fake_gateway.structured_call_count == 2
```

Also test image count, data URL type and size, long-resume minimum sections, duplicate sections, phrase counts, rewrite length, and second-invalid-result failure.

- [ ] **Step 2: Run tests and verify the fixed-score/schema mismatch**

Run: `cd backend && uv run pytest tests/offerpilot/test_resume_diagnosis.py -q`

Expected: FAIL because the route returns `sections`, `weaknesses`, and fixed score 70.

- [ ] **Step 3: Define exact Pydantic schemas and validators**

Use camelCase aliases for public JSON. Put cross-field rules in `validation.py` so repair reasons are deterministic and testable.

- [ ] **Step 4: Implement the diagnosis and one-repair flow**

The first prompt includes the Go system responsibilities. The repair prompt includes the previous parsed result and one exact validation message. Assign trace IDs per invocation and set `traceId` to the final invocation.

- [ ] **Step 5: Replace both resume routes**

Support `/api/resume/diagnose` and `/api/v1/resume/diagnose`. Map unavailable, vision, validation, and invalid-output errors to the approved status codes.

- [ ] **Step 6: Run resume tests and a frontend proxy contract request**

Run: `cd backend && uv run pytest tests/offerpilot/test_resume_diagnosis.py -q`

Run with services active: `curl --noproxy '*' -sS -X POST http://127.0.0.1:3000/api/resume -H 'Content-Type: application/json' --data '{"content":"Python engineer with measurable project results","images":[]}' | jq -e '.diagnosis and .layout and .risks'`

Expected: tests PASS and `jq` exits 0.

- [ ] **Step 7: Commit when available**

```bash
git add backend/app/offerpilot/resume_diagnosis backend/app/offerpilot/api/routers/auxiliary.py backend/tests/offerpilot/test_resume_diagnosis.py
git commit -m "feat(offerpilot): add multimodal resume diagnosis"
```

---

### Task 6: Knowledge Retriever And Resume Matcher

**Files:**
- Create: `backend/app/offerpilot/job_match/__init__.py`
- Create: `backend/app/offerpilot/job_match/schemas.py`
- Create: `backend/app/offerpilot/job_match/agent.py`
- Create: `backend/tests/offerpilot/test_job_match.py`
- Create: `backend/tests/offerpilot/test_interview_knowledge.py`
- Modify: `backend/app/offerpilot/infrastructure/knowledge/index.py`
- Modify: `backend/app/offerpilot/api/routers/auxiliary.py`

**Interfaces:**
- Produces: `InterviewKnowledgeRetriever.retrieve(query, limit=8)`
- Produces: `ResumeMatcher.match(MatchRequest) -> MatchResult`
- Consumes: BM25 `KnowledgeIndex` and model gateway

- [ ] **Step 1: Write deterministic retrieval tests**

```python
def test_retriever_returns_stable_evidence_ids(knowledge_index):
    retriever = InterviewKnowledgeRetriever(knowledge_index)
    first = retriever.retrieve("RAG 混合检索与 rerank", limit=3)
    second = retriever.retrieve("RAG 混合检索与 rerank", limit=3)
    assert [item.id for item in first] == [item.id for item in second]
    assert all(item.source == "knowledge" for item in first)
```

- [ ] **Step 2: Write matcher contract and repair tests**

```python
def test_match_endpoint_returns_evidence_breakdown(match_client):
    response = match_client.post("/api/match", json={"jd": "需要 Python 和 FastAPI", "resume": "使用 FastAPI 两年"})
    assert response.status_code == 200
    body = response.json()
    assert 0 <= body["score"] <= 100
    assert set(body["breakdown"]) == {"mustHave", "responsibilities", "evidenceQuality", "bonus"}
    assert body["evidence"][0]["requirement"]
    assert body["agent"] == "resume_matcher"
```

- [ ] **Step 3: Run tests and confirm the fixed matcher failure**

Run: `cd backend && uv run pytest tests/offerpilot/test_job_match.py tests/offerpilot/test_interview_knowledge.py -q`

Expected: FAIL because matching is hard-coded and no interview retriever adapter exists.

- [ ] **Step 4: Implement stable evidence conversion and matcher schemas**

Keep BM25 scoring in `KnowledgeIndex`. Convert entries into evidence objects without allowing the model to invent IDs. Define the Go matcher fields and score bounds with Pydantic.

- [ ] **Step 5: Implement matcher generation, validation, and one repair**

Require evidence for matched requirements, constrain verdict values, and reject total scores inconsistent with the breakdown tolerance defined in tests.

- [ ] **Step 6: Replace match routes and run tests**

Run: `cd backend && uv run pytest tests/offerpilot/test_job_match.py tests/offerpilot/test_interview_knowledge.py -q`

Expected: PASS and no response contains the fixed score 75.

- [ ] **Step 7: Commit when available**

```bash
git add backend/app/offerpilot/job_match backend/app/offerpilot/infrastructure/knowledge backend/app/offerpilot/api/routers/auxiliary.py backend/tests/offerpilot
git commit -m "feat(offerpilot): add grounded matching and interview retrieval"
```

---

### Task 7: Real Interview Model Adapters And Deterministic Policy

**Files:**
- Create: `backend/app/offerpilot/interview/__init__.py`
- Create: `backend/app/offerpilot/interview/agents.py`
- Create: `backend/app/offerpilot/interview/tracing.py`
- Create: `backend/tests/offerpilot/test_interview_agents.py`
- Create: `backend/tests/offerpilot/test_interview_policy.py`
- Modify: `backend/app/offerpilot/domain/interview/policy.py`
- Modify: `backend/app/offerpilot/domain/interview/service.py`
- Modify: `backend/app/offerpilot/api/app.py`
- Remove after migration: `backend/app/offerpilot/infrastructure/llm/deerflow_adapter.py`

**Interfaces:**
- Produces: model-backed implementations of existing profile, question, assessment, and report ports
- Produces: safe `ExecutionTrace` events
- Consumes: model gateway and knowledge retriever

- [ ] **Step 1: Port policy branch tests from Go**

```python
def test_factual_error_asks_prerequisite_before_advancing():
    decision = derive_policy(
        session_with_current_question(depth=0, area="knowledge"),
        assessment(correctness=1, factual_errors=["CAP 定义错误"]),
    )
    assert decision.action.value == "prerequisite"
    assert decision.difficulty.value == "easy"
    assert decision.follow_up_depth == 1


def test_root_question_has_maximum_two_followups():
    decision = derive_policy(
        session_with_current_question(depth=2, area="projects"),
        assessment(specificity=1, ownership=1, metrics=1, tradeoffs=1),
    )
    assert decision.action.value == "advance"
```

- [ ] **Step 2: Write agent schema tests**

Test that profile evidence IDs exist in the source index, question evidence points to the chosen coverage item, assessments contain only known evidence IDs, and reports aggregate persisted turns.

- [ ] **Step 3: Run tests and expose mock/fallback behavior**

Run: `cd backend && uv run pytest tests/offerpilot/test_interview_agents.py tests/offerpilot/test_interview_policy.py -q`

Expected: FAIL because the adapter imports the nonexistent model factory and falls back to canned results.

- [ ] **Step 4: Implement four bounded structured adapters**

Each adapter receives a typed context and calls `generate_structured`. It validates evidence references against context before returning domain entities. Remove broad `except Exception` branches that fabricate profiles, questions, or assessments.

- [ ] **Step 5: Align deterministic policy with Go**

Port the tested thresholds and axis selection exactly. Keep policy independent of model calls.

- [ ] **Step 6: Add privacy-safe tracing around material preparation, model calls, policy, and persistence**

Trace details contain counts and stable identifiers, not full source or answer text.

- [ ] **Step 7: Run interview agent and domain tests**

Run: `cd backend && uv run pytest tests/offerpilot/test_interview_agents.py tests/offerpilot/test_interview_policy.py -q`

Expected: PASS.

- [ ] **Step 8: Commit when available**

```bash
git add backend/app/offerpilot/interview backend/app/offerpilot/domain/interview backend/tests/offerpilot/test_interview_agents.py backend/tests/offerpilot/test_interview_policy.py
git commit -m "feat(offerpilot): connect interview agents to DeerFlow models"
```

---

### Task 8: Atomic Answer Idempotency, Persistence, And Recovery

**Files:**
- Create: `backend/tests/offerpilot/test_answer_idempotency.py`
- Create: `backend/tests/offerpilot/test_interview_recovery.py`
- Modify: `backend/app/offerpilot/application/use_cases.py`
- Modify: `backend/app/offerpilot/infrastructure/persistence/sqlite_store.py`
- Modify: `backend/app/offerpilot/infrastructure/persistence/commands.py`
- Modify: `backend/app/offerpilot/api/routers/interview.py`

**Interfaces:**
- Produces: atomic `commit_answer(...)` repository method
- Produces: `snapshot`, `review`, and `events` application methods
- Consumes: `clientAnswerId` and canonical request hash

- [ ] **Step 1: Write idempotency and conflict tests**

```python
def test_identical_answer_replay_does_not_call_assessor_twice(interview_fixture):
    request = answer_request(client_answer_id="answer-1", text="我的回答")
    first = asyncio.run(interview_fixture.use_cases.answer(request))
    second = asyncio.run(interview_fixture.use_cases.answer(request))
    assert second == first
    assert interview_fixture.assessor.calls == 1


def test_reused_answer_id_with_different_body_conflicts(interview_fixture):
    asyncio.run(interview_fixture.use_cases.answer(answer_request(client_answer_id="answer-1", text="first")))
    with pytest.raises(DomainError) as error:
        asyncio.run(interview_fixture.use_cases.answer(answer_request(client_answer_id="answer-1", text="different")))
    assert error.value.http_status == 409
```

- [ ] **Step 2: Write restart recovery tests using a temporary SQLite file**

Create an interview, answer one question, discard service objects, rebuild repositories from the same file, and assert snapshot, review, and event cursor contents.

- [ ] **Step 3: Run tests and identify non-atomic behavior**

Run: `cd backend && uv run pytest tests/offerpilot/test_answer_idempotency.py tests/offerpilot/test_interview_recovery.py -q`

Expected: at least one test fails because session save and command transition are separate commits or recovery mapping is incomplete.

- [ ] **Step 4: Add one SQLite transaction for answer commit**

Within one connection and transaction: verify expected session version, update snapshot, append events, and mark the command succeeded with its response. Roll back every write on failure.

- [ ] **Step 5: Complete snapshot, review, and paginated event queries**

Validate `after >= 0` and `1 <= limit <= 1000`. Map domain entities to the existing frontend camelCase schemas.

- [ ] **Step 6: Run persistence tests including concurrent duplicate answers**

Run: `cd backend && uv run pytest tests/offerpilot/test_answer_idempotency.py tests/offerpilot/test_interview_recovery.py -q`

Expected: PASS.

- [ ] **Step 7: Commit when available**

```bash
git add backend/app/offerpilot/application backend/app/offerpilot/infrastructure/persistence backend/app/offerpilot/api/routers/interview.py backend/tests/offerpilot/test_answer_idempotency.py backend/tests/offerpilot/test_interview_recovery.py
git commit -m "fix(offerpilot): make interview answers atomic and recoverable"
```

---

### Task 9: Go-Compatible Interview HTTP And NDJSON Streaming

**Files:**
- Create: `backend/tests/offerpilot/test_interview_http.py`
- Create: `backend/tests/offerpilot/test_interview_stream.py`
- Modify: `backend/app/offerpilot/api/routers/interview.py`
- Modify: `backend/app/offerpilot/application/dto.py`

**Interfaces:**
- Produces: one shared `execute_interview_action(payload, services)` path
- Produces NDJSON `trace` envelopes and exactly one `result` envelope
- Consumes: validated start, answer, and report requests

- [ ] **Step 1: Port Go HTTP projection tests**

Assert exact public question, feedback, progress, report, snapshot, review, and error fields. Include both `/api/interview` and `/api/v1/interview` aliases where the Go backend exposes them.

- [ ] **Step 2: Write the stream regression test for the observed hang**

```python
def test_interview_stream_reads_body_before_streaming(stream_client):
    with stream_client.stream(
        "POST",
        "/api/interview/stream",
        headers={"Accept": "application/x-ndjson"},
        json=valid_start_payload(),
        timeout=2.0,
    ) as response:
        lines = [json.loads(line) for line in response.iter_lines() if line]
    assert response.status_code == 200
    assert sum(item["type"] == "result" for item in lines) == 1
```

- [ ] **Step 3: Run tests and verify the current streaming hang or drift**

Run: `cd backend && uv run pytest tests/offerpilot/test_interview_http.py tests/offerpilot/test_interview_stream.py -q`

Expected: FAIL because the current generator reads `request.body()` after streaming starts and has separate execution logic.

- [ ] **Step 4: Extract one action executor and public projection layer**

The executor returns `(status_code, response_model)` and emits trace events through an injected sink. Both JSON and NDJSON routes call it.

- [ ] **Step 5: Read and validate request bytes before constructing `StreamingResponse`**

Use an async queue for trace events and a bounded background task for the command. Emit pending trace events, then exactly one result envelope even for business `4xx/5xx` responses.

- [ ] **Step 6: Ensure disconnect semantics preserve bounded command completion**

The response generator stops writing on disconnect, while the command task continues under `OFFERPILOT_INTERVIEW_TIMEOUT` and persists the idempotent result.

- [ ] **Step 7: Run HTTP, stream, and privacy tests**

Run: `cd backend && uv run pytest tests/offerpilot/test_interview_http.py tests/offerpilot/test_interview_stream.py tests/offerpilot/test_interview_recovery.py -q`

Expected: PASS; serialized traces contain no resume or answer body.

- [ ] **Step 8: Commit when available**

```bash
git add backend/app/offerpilot/api/routers/interview.py backend/app/offerpilot/application/dto.py backend/tests/offerpilot/test_interview_http.py backend/tests/offerpilot/test_interview_stream.py
git commit -m "fix(offerpilot): align interview HTTP and NDJSON contracts"
```

---

### Task 10: SSRF-Safe Web Crawler

**Files:**
- Create: `backend/app/offerpilot/crawler/__init__.py`
- Create: `backend/app/offerpilot/crawler/security.py`
- Create: `backend/app/offerpilot/crawler/fetcher.py`
- Create: `backend/app/offerpilot/crawler/extractors.py`
- Create: `backend/app/offerpilot/crawler/service.py`
- Create: `backend/tests/offerpilot/test_crawler_security.py`
- Create: `backend/tests/offerpilot/test_crawler_api.py`
- Modify: `backend/pyproject.toml`
- Modify: `backend/uv.lock`
- Modify: `backend/app/offerpilot/api/routers/auxiliary.py`

**Interfaces:**
- Produces: `validate_public_url(url) -> ValidatedURL`
- Produces: `SafeFetcher.fetch(request) -> CrawlResult`
- Produces: Go-compatible crawl error codes

- [ ] **Step 1: Declare the HTML parser as a direct dependency**

Run: `cd backend && uv add 'beautifulsoup4>=4.14.0'`

Expected: `pyproject.toml` directly lists `beautifulsoup4>=4.14.0`, `uv.lock` is refreshed, and `uv run python -c "from bs4 import BeautifulSoup"` exits successfully.

- [ ] **Step 2: Port blocked-address, redirect, and extraction tests**

```python
@pytest.mark.parametrize("url", [
    "http://127.0.0.1/",
    "http://[::1]/",
    "http://169.254.169.254/latest/meta-data/",
    "http://10.0.0.1/",
    "file:///etc/passwd",
])
def test_private_and_non_http_urls_are_rejected(url):
    with pytest.raises(BlockedURLError):
        validate_public_url(url, resolver=fake_resolver())
```

Test DNS results containing any blocked address, redirect-to-private, oversized Content-Length, streamed body overflow, too many redirects, timeout, empty extraction, and unsupported schemes.

Add an HTML extraction fixture containing `script`, `style`, `noscript`, and `template` elements. Assert that their contents are absent, the document title is retained, and visible text is normalized to single-space-separated content.

- [ ] **Step 3: Run tests and confirm no crawler implementation exists**

Run: `cd backend && uv run pytest tests/offerpilot/test_crawler_security.py tests/offerpilot/test_crawler_api.py -q`

Expected: FAIL because the current endpoint returns placeholder text.

- [ ] **Step 4: Implement URL normalization and address classification**

Mirror the Go reserved IPv4 and IPv6 prefixes. Strip fragments, reject embedded credentials, and revalidate every resolved redirect target.

- [ ] **Step 5: Implement a bounded httpx transport and extractors**

Use `trust_env=False`, explicit timeouts, disabled automatic unsafe redirects, response streaming, and a 2 MiB default limit. Parse HTML with `BeautifulSoup(markup, "html.parser")`; remove every `script`, `style`, `noscript`, and `template` node with `tag.decompose()`, then extract normalized visible text with `soup.get_text(" ", strip=True)`. Extract title, plain text, and bounded embedded job JSON without evaluating page code.

- [ ] **Step 6: Implement deterministic-first crawler service**

Return generic extraction when useful. Permit bounded Agent fallback only through tools that call the same safe fetcher.

- [ ] **Step 7: Map crawler exceptions to Go status codes and run tests**

Run: `cd backend && uv run pytest tests/offerpilot/test_crawler_security.py tests/offerpilot/test_crawler_api.py -q`

Expected: PASS.

- [ ] **Step 8: Commit when available**

```bash
git add backend/pyproject.toml backend/uv.lock backend/app/offerpilot/crawler backend/app/offerpilot/api/routers/auxiliary.py backend/tests/offerpilot/test_crawler_security.py backend/tests/offerpilot/test_crawler_api.py
git commit -m "feat(offerpilot): add SSRF-safe web crawler"
```

---

### Task 11: Speech Contract, Auth, Limits, And Logging

**Files:**
- Create: `backend/tests/offerpilot/test_speech_contract.py`
- Create: `backend/tests/offerpilot/test_security_middleware.py`
- Modify: `backend/app/offerpilot/api/routers/speech.py`
- Modify: `backend/app/offerpilot/api/middleware/middleware.py`
- Modify: `backend/app/offerpilot/config/settings.py`
- Modify: `backend/app/offerpilot/api/app.py`

**Interfaces:**
- Consumes: existing Mimo or Xunfei `SpeechService`
- Produces: raw-audio `/api/transcribe` and `{text, voice, format}` `/api/tts`
- Produces: request ID, auth, CORS, security-header, and structured-log behavior

- [ ] **Step 1: Write speech request-contract tests**

```python
def test_tts_uses_text_field(speech_client, fake_speech):
    response = speech_client.post("/api/tts", json={"text": "第一道问题", "format": "mp3"})
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert fake_speech.synthesized_text == "第一道问题"


def test_transcribe_accepts_raw_audio(speech_client, fake_speech):
    response = speech_client.post(
        "/api/transcribe",
        content=b"audio-bytes",
        headers={"Content-Type": "audio/webm", "X-File-Name": "answer.webm"},
    )
    assert response.status_code == 200
    assert response.json() == {"text": "转写结果"}
```

- [ ] **Step 2: Write middleware tests**

Cover constant-time Bearer validation behavior, health auth exemption, disallowed Origin, body limits, request ID propagation, security headers, and log redaction.

- [ ] **Step 3: Run tests and verify current TTS and error-shape failures**

Run: `cd backend && uv run pytest tests/offerpilot/test_speech_contract.py tests/offerpilot/test_security_middleware.py -q`

Expected: FAIL because TTS reads `input`, several errors leak raw exception strings, and auth uses ordinary string comparison.

- [ ] **Step 4: Align speech routes with Go and frontend contracts**

Read `text`, `voice`, and `format`; enforce character limits; preserve audio Content-Type; keep the frontend-compatible legacy speech error shapes.

- [ ] **Step 5: Replace middleware internals**

Use `secrets.compare_digest`, configured origin allowlists, structured logger calls, request-scoped IDs, and sanitized exception handlers. Do not log request bodies.

- [ ] **Step 6: Run all OfferPilot backend tests**

Run: `cd backend && uv run pytest tests/offerpilot -q`

Expected: PASS.

- [ ] **Step 7: Run Ruff on migrated packages**

Run: `cd backend && uv run ruff check app/offerpilot tests/offerpilot`

Expected: PASS.

- [ ] **Step 8: Commit when available**

```bash
git add backend/app/offerpilot/api backend/app/offerpilot/config backend/tests/offerpilot/test_speech_contract.py backend/tests/offerpilot/test_security_middleware.py
git commit -m "fix(offerpilot): align speech and API security contracts"
```

---

### Task 12: Frontend E2E, Restart Recovery, And GPU Soak Verification

**Files:**
- Create: `web/playwright.config.ts`
- Create: `web/e2e/offerpilot.spec.ts`
- Create: `backend/scripts/offerpilot_gpu_soak.sh`
- Create: `docs/offerpilot-python-migration-verification.md`
- Modify: `web/package.json`
- Modify: `web/package-lock.json`

**Interfaces:**
- Consumes: running Python backend on 8081 and frontend on 3000
- Produces: browser workflow evidence and GPU memory measurements

- [ ] **Step 1: Add Playwright Test as a development dependency**

Run: `cd web && npm install --save-dev @playwright/test && npx playwright install chromium`

Add scripts:

```json
{
  "test:e2e": "playwright test",
  "test:e2e:headed": "playwright test --headed"
}
```

- [ ] **Step 2: Configure Playwright for the existing frontend server**

```typescript
import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './e2e',
  timeout: 120_000,
  reporter: 'list',
  use: { baseURL: 'http://127.0.0.1:3000', trace: 'retain-on-failure' },
  webServer: {
    command: 'npm run dev',
    url: 'http://127.0.0.1:3000',
    timeout: 120_000,
    reuseExistingServer: true,
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
});
```

- [ ] **Step 3: Write browser workflows against stable visible labels**

Cover:

- Chat returns model output and not “模拟回复”.
- Pasted resume produces a diagnosis with sections and layout status.
- A pasted resume starts an interview, submits an answer, and reaches a report with a short configured question count.
- Reloading during an interview restores snapshot state.
- TTS request succeeds or the browser fallback activates without breaking the workflow.

- [ ] **Step 4: Run backend and frontend verification**

Run backend: `cd backend && uv run python run_offerpilot.py`

Run E2E in another terminal: `cd web && npm run test:e2e`

Expected: all Chromium tests PASS.

- [ ] **Step 5: Verify restart recovery**

Start an interview, submit one answer, record the interview ID, restart only the backend, then request:

```bash
curl --noproxy '*' -fsS http://127.0.0.1:8081/api/v1/interviews/INTERVIEW_ID
curl --noproxy '*' -fsS http://127.0.0.1:8081/api/v1/interviews/INTERVIEW_ID/review
curl --noproxy '*' -fsS 'http://127.0.0.1:8081/api/v1/interviews/INTERVIEW_ID/events?after=0&limit=100'
```

Replace `INTERVIEW_ID` with the recorded ID. All three commands must return 200 and consistent state.

- [ ] **Step 6: Create and run the GPU soak script**

The script must:

1. Capture `nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader,nounits` before startup.
2. Start the backend once.
3. Execute 10 chat requests, 5 resume diagnoses, and 3 short interviews sequentially.
4. Capture GPU memory after initialization and after each workflow group.
5. Fail when the backend PID count increases unexpectedly or memory grows monotonically beyond a documented tolerance.
6. Stop only the backend process started by the script.

- [ ] **Step 7: Run the complete verification suite**

```bash
cd backend && uv run pytest tests/offerpilot -q
cd backend && uv run ruff check app/offerpilot tests/offerpilot
cd web && npm run build
cd web && npm run test:e2e
cd backend && bash scripts/offerpilot_gpu_soak.sh
```

Expected: every command exits 0.

- [ ] **Step 8: Record evidence**

Write exact test counts, build result, E2E scenarios, restart recovery responses, configured model alias, model instance count, and measured GPU memory values to `docs/offerpilot-python-migration-verification.md`. Do not include credentials or private resume content.

- [ ] **Step 9: Commit when available**

```bash
git add web/package.json web/package-lock.json web/playwright.config.ts web/e2e backend/scripts/offerpilot_gpu_soak.sh docs/offerpilot-python-migration-verification.md
git commit -m "test(offerpilot): add end-to-end and GPU migration verification"
```

---

## Final Review Gate

Before declaring migration complete:

1. Search production code for `MockModelClient`, `模拟回复`, fixed resume score 70, fixed match score 75, and `crawler not fully implemented`.
2. Confirm no production import reaches the old mock client or old DeerFlow adapter.
3. Compare Python responses with the Go fixtures for every public endpoint.
4. Confirm the frontend source diff contains only test infrastructure and dependency metadata.
5. Run the full verification commands from Task 12 with fresh output.
6. Inspect service logs for leaked resume, answer, audio, provider response, or credential content.
7. Record any intentionally unsupported Go behavior as a failed acceptance criterion, not as completed work.
