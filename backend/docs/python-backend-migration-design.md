# OfferPilot Python Backend Migration Design (Phase 0)

**Status**: Phase 0 - Audit and Design  
**Date**: 2024-12-05  
**Goal**: 1:1 external behavior compatibility with Go backend

---

## Executive Summary

This document provides a comprehensive audit of the existing Go backend and a design for migrating OfferPilot to Python while maintaining **complete external behavior compatibility**. The migration is not a source code translation but a re-implementation that preserves all HTTP contracts, data formats, state machine behavior, and reliability guarantees.

### Scope

- **In Scope**: Interview API, session management, speech transcription/synthesis, web crawler, resume matching, resume diagnosis
- **Out of Scope**: Directory structure translation, Go package mapping, internal implementation details
- **Target**: Independent FastAPI application on port 8081, coexisting with Go backend during migration

### Key Principles

1. **External Behavior Over Internal Structure**: HTTP contracts, JSON schemas, status codes, error formats must match exactly
2. **State Machine Fidelity**: Interview state transitions, idempotency, versioning, recovery must behave identically
3. **Data Format Compatibility**: SQLite schema, JSON serialization, timestamp units must be byte-compatible
4. **Reliability Parity**: NDJSON streaming, cancellation, timeouts, retries must have identical behavior
5. **Domain Independence**: OfferPilot domain logic must not depend on FastAPI, LangGraph, or DeerFlow internals

---

## 1. Go Backend Audit

### 1.1 HTTP API Surface

The Go backend exposes the following HTTP endpoints (source: `backend/internal/httpapi/server.go`):

#### Health & Readiness
```
GET  /health              - Service health (status, version, capabilities)
GET  /health/live         - Liveness probe
GET  /health/ready        - Readiness probe (checks model configuration)
```

#### Session Management
```
POST /api/session         - Create new client session
```

#### Chat
```
POST /api/chat            - SSE-streamed chat with session memory
```

#### Interview (Core Domain)
```
POST /api/interview              - Start/Answer/Report (action-based multiplexer)
POST /api/interview/stream       - NDJSON-streamed interview with execution traces
POST /api/v1/interview           - V1 interview endpoint (same handler)
GET  /api/v1/interviews/{id}     - Snapshot retrieval
GET  /api/v1/interviews/{id}/review      - Review data
GET  /api/v1/interviews/{id}/events      - Event stream
```

#### Speech
```
POST /api/transcribe      - Audio → Text (Mimo/Whisper)
POST /api/tts             - Text → Audio (voice synthesis)
```

#### Auxiliary Services
```
POST /api/crawl           - Web content extraction
POST /api/v1/crawl        - V1 crawler endpoint
POST /api/match           - Resume + JD matching
POST /api/v1/match        - V1 matcher endpoint
POST /api/resume/diagnose - Resume diagnosis
POST /api/v1/resume/diagnose - V1 resume diagnosis endpoint
```

### 1.2 Interview Domain Model

#### Core Entities (from `backend/internal/interview/types.go`)

**InterviewSession** (aggregate root):
- `ID`: Interview identifier
- `ClientSessionID`: Client session for memory/history
- `Model`: LLM model identifier
- `Config`: Interview configuration (focus, difficulty, question count, language, feedback mode)
- `State`: `awaiting_answer` | `completed`
- `Profile`: Candidate profile extracted from materials
- `Sources`: Evidence documents and anchors
- `Answers`: Completed question-answer records
- `CurrentQuestion`: Active question (nullable)
- `CoverageCursor`: Next coverage point to explore
- `StartedAt`, `CompletedAt`: Timestamps
- `Version`: Optimistic concurrency control

**Actions**:
- `start`: Initialize interview with JD/resume/knowledge
- `answer`: Submit answer to current question, receive feedback and next question
- `report`: Generate final assessment report

**Question**:
- `ID`, `Text`: Question identifier and content
- `Kind`: `knowledge` | `project` | `behavioral` | `follow_up` | `prerequisite`
- `Difficulty`: `easy` | `medium` | `hard`
- `CoveragePointID`: Which profile anchor this question addresses
- `EvidenceRefs`: Source anchors (JD, resume, knowledge)
- `Adaptation`: Policy decision (trigger, follow-up axis, depth, based-on question)

**Assessment**:
- Rubric scores: `Correctness`, `Depth`, `Specificity`, `Ownership`, `Metrics`, `Tradeoffs` (0-5 scale)
- `Strengths`, `Gaps`, `FactualErrors`: Narrative feedback
- `ClaimChecks`: Verifiable claims with verdicts (`supported`, `unverified`, `contradicted`, `not_in_material`)
- `EvidenceRefs`: References to source materials

**Profile**:
- `JD`: Job description requirements and responsibilities
- `Resume`: Projects and skills
- `Coverage`: Prioritized list of topics/anchors to cover
- Each element has `EvidenceRefs` linking to source documents

**Sources**:
- `Documents`: Map of source ID → SourceDocument (content, anchors)
- `Anchors`: Map of anchor ID → SourceAnchor (locator, text, kind)

#### State Machine

```
                  ┌─────────────┐
                  │   Start     │ POST /api/interview action=start
                  └──────┬──────┘
                         │
                         ▼
                ┌────────────────┐
                │ awaiting_answer │◄───┐
                └────────┬───────┘    │
                         │            │
                         │ POST       │ Next question
                         │ action=    │ available
                         │ answer     │
                         ▼            │
                 ┌──────────┐        │
                 │ Assess   │────────┘
                 │ Generate │
                 └────┬─────┘
                      │
                      │ All questions
                      │ completed
                      ▼
                ┌──────────┐
                │completed │
                └──────────┘
                      │
                      │ POST action=report
                      ▼
                 ┌────────┐
                 │ Report │
                 └────────┘
```

**Policy-Based Question Adaptation** (from `backend/internal/interview/policy.go`):
- `initial`: First question from highest-priority coverage point
- `prerequisite`: Answer showed factual errors → verify foundational understanding
- `follow_up`: Answer lacked depth → dig deeper on specific axis (ownership, metrics, tradeoff, verification, principle, boundary, example)
- `advance`: Coverage point complete → move to next uncovered anchor
- `complete`: All questions answered → transition to completed state

#### Idempotency & Concurrency

**Command Pattern** (from `backend/internal/interview/persistence.go`):
- Every `answer` request creates a `Command` with:
  - `IdempotencyKey`: Client-provided deduplication key
  - `SubjectID`: Question ID being answered
  - `RequestHash`: SHA256 of request body
  - `Status`: `pending` → `running` → `succeeded` | `failed`
- Table: `interview_commands` with unique constraints on `(session_id, idempotency_key)` and `(session_id, action, subject_id)`
- Duplicate requests return cached result from succeeded command
- Racing requests block on per-session coordinator, reload after winner commits

**Optimistic Locking**:
- `InterviewSession.Version` increments on every mutation
- `Save(session, expectedVersion)` fails with `ErrStoreConflict` if version mismatches
- Client must reload and retry

**Event Sourcing** (partial):
- `interview_session_events` table records `answer_committed` events with sequence numbers
- `interview_session_cursors` tracks last sequence per session
- Outbox pattern: `interview_outbox` table for async event publishing

#### Recovery & Resilience

**Checkpoint/Resume** (from `backend/internal/interview/recovery.go`):
- LLM calls are expensive and may fail mid-execution
- `interview_checkpoints` table stores intermediate state during question generation/assessment
- `interview_model_invocations` tracks each LLM call with status, attempt count, deduplication by `(run_id, request_hash, attempt)`
- Failed runs can resume from last checkpoint instead of restarting

**Leases** (from `backend/internal/interview/sqlite_store.go`):
- `interview_run_leases` table prevents concurrent execution of same recovery run
- Lease acquired with token, expires after timeout, renewable

### 1.3 SQLite Schema

**Core Tables** (from `backend/internal/interview/sqlite_store.go` migrations):

```sql
-- Session aggregate snapshots
CREATE TABLE interview_sessions (
    id TEXT PRIMARY KEY,
    version INTEGER NOT NULL CHECK (version >= 0),
    snapshot_json BLOB NOT NULL,  -- Full InterviewSession JSON
    created_at_ms INTEGER NOT NULL,
    updated_at_ms INTEGER NOT NULL
);

-- Command idempotency and deduplication
CREATE TABLE interview_commands (
    id TEXT PRIMARY KEY,
    principal_id TEXT NOT NULL DEFAULT '',  -- Future: multi-tenancy
    session_id TEXT NOT NULL,
    action TEXT NOT NULL,  -- 'start', 'answer', 'report'
    idempotency_key TEXT NOT NULL,
    subject_id TEXT NOT NULL DEFAULT '',  -- Question ID for answer commands
    request_hash TEXT NOT NULL,  -- SHA256 of request JSON
    status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'succeeded', 'failed')),
    result_json BLOB,  -- Cached response for succeeded commands
    error_json BLOB,
    created_at_ms INTEGER NOT NULL,
    updated_at_ms INTEGER NOT NULL,
    UNIQUE (principal_id, session_id, action, idempotency_key)
);
CREATE UNIQUE INDEX interview_commands_subject_unique
    ON interview_commands (principal_id, session_id, action, subject_id)
    WHERE subject_id <> '';

-- Event log
CREATE TABLE interview_session_events (
    session_id TEXT NOT NULL,
    sequence INTEGER NOT NULL CHECK (sequence > 0),
    event_id TEXT NOT NULL UNIQUE,
    command_id TEXT NOT NULL DEFAULT '',
    event_type TEXT NOT NULL,  -- 'answer_committed', etc.
    payload_json BLOB NOT NULL,
    created_at_ms INTEGER NOT NULL,
    PRIMARY KEY (session_id, sequence)
);

-- Event sequence cursors
CREATE TABLE interview_session_cursors (
    session_id TEXT PRIMARY KEY,
    last_sequence INTEGER NOT NULL CHECK (last_sequence >= 0)
);

-- Recovery checkpoints
CREATE TABLE interview_checkpoints (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    command_id TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL,
    sequence INTEGER NOT NULL CHECK (sequence >= 0),
    state_json BLOB NOT NULL,  -- Checkpoint state
    created_at_ms INTEGER NOT NULL,
    UNIQUE (run_id, sequence)
);

-- LLM invocation deduplication
CREATE TABLE interview_model_invocations (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    command_id TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL,
    agent TEXT NOT NULL,  -- 'question_generator', 'assessor', etc.
    request_hash TEXT NOT NULL,  -- Hash of LLM request
    status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'succeeded', 'failed', 'manual_review')),
    attempt INTEGER NOT NULL CHECK (attempt > 0),
    result_json BLOB,
    error_json BLOB,
    created_at_ms INTEGER NOT NULL,
    updated_at_ms INTEGER NOT NULL,
    UNIQUE (run_id, request_hash, attempt)
);

-- Distributed lease for recovery runs
CREATE TABLE interview_run_leases (
    run_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    lease_token TEXT NOT NULL,
    expires_at_ms INTEGER NOT NULL,
    updated_at_ms INTEGER NOT NULL
);

-- Outbox for async event publishing
CREATE TABLE interview_outbox (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    sequence INTEGER NOT NULL CHECK (sequence > 0),
    event_type TEXT NOT NULL,
    payload_json BLOB NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'claimed', 'published')),
    available_at_ms INTEGER NOT NULL,
    claim_owner TEXT NOT NULL DEFAULT '',
    claim_until_ms INTEGER,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    last_error TEXT NOT NULL DEFAULT '',
    created_at_ms INTEGER NOT NULL,
    published_at_ms INTEGER,
    UNIQUE (session_id, sequence, event_type)
);

-- Migration tracking
CREATE TABLE interview_store_migrations (
    version INTEGER PRIMARY KEY,
    applied_at_ms INTEGER NOT NULL
);
```

**Key Constraints**:
- Timestamps are **milliseconds since Unix epoch** (not seconds)
- JSON fields use `BLOB` type for binary storage
- Foreign keys are **not enforced** via SQLite FK constraints (domain enforces referential integrity)
- Optimistic locking via `version` column
- Idempotency via unique constraints + status transitions

### 1.4 HTTP Contract Details

#### Request/Response Formats

**Start Interview**:
```json
// Request: POST /api/interview
{
  "action": "start",
  "clientSessionId": "sess_abc123",  // Optional, server generates if missing
  "model": "gpt-4",  // Optional
  "config": {
    "focus": "mixed" | "knowledge" | "projects",
    "difficulty": "easy" | "medium" | "hard",
    "questionCount": 5,
    "language": "zh",
    "feedbackMode": "immediate" | "deferred"  // Also accepts "after_each", "report_only"
  },
  "materials": {
    "jd": {"text": "...", "name": "job.txt"},  // Or just "jd": "plain text"
    "resume": {"text": "...", "name": "resume.pdf"}
  }
}

// Response: 200 OK
{
  "interviewId": "int_xyz789",
  "state": "questioning",
  "profile": {
    "targetRole": "Backend Engineer",
    "seniority": "Senior",
    "topics": ["Distributed Systems", "Go", "PostgreSQL"],
    "projects": ["Payment Gateway", "Cache Layer"]
  },
  "question": {
    "id": "q_001",
    "index": 1,
    "text": "请描述一下你在支付网关项目中的核心职责。",
    "kind": "opening",
    "focus": "project",
    "topic": "Payment Gateway",
    "difficulty": "medium",
    "depth": 0,
    "maxDepth": 2,
    "evidenceRefs": [
      {"id": "anchor_01", "source": "resume", "label": "简历项目 · payment-gateway", "excerpt": "...", "locator": "projects[0]"}
    ]
  },
  "progress": {
    "answered": 0,
    "target": 5,
    "current": 1,
    "percent": 0
  }
}
```

**Answer Question**:
```json
// Request: POST /api/interview
{
  "action": "answer",
  "interviewId": "int_xyz789",
  "questionId": "q_001",
  "clientAnswerId": "ans_client_001",  // Idempotency key
  "answer": {
    "text": "我在支付网关项目中负责...",
    "inputMode": "text" | "voice",
    "durationMs": 15000  // Optional, for voice input
  }
}

// Response: 200 OK
{
  "interviewId": "int_xyz789",
  "state": "questioning",
  "feedback": {
    "questionId": "q_001",
    "score": 65,
    "verdict": "partial" | "weak" | "strong",
    "summary": "回答涵盖了基本职责，但缺少量化指标。",
    "strengths": ["清晰描述了负责模块"],
    "gaps": ["缺少性能指标", "未提及技术决策"],
    "claimChecks": [
      {"claim": "负责支付网关核心接口", "verdict": "supported", "evidenceRefs": ["anchor_01"]}
    ],
    "coachTip": "用结论、证据、个人动作、指标口径和方案取舍重新组织回答。",
    "knowledgeVerdict": "not_applicable",  // "correct" | "partial" | "incorrect" for knowledge questions
    "correction": "",  // Set if factual errors detected
    "evidenceRefs": [...]
  },
  "nextQuestion": {
    "id": "q_002",
    "index": 2,
    "text": "支付网关的 QPS 和延迟是多少？",
    "kind": "follow_up",
    "focus": "project",
    "difficulty": "medium",
    "depth": 1,
    "parentQuestionId": "q_001",
    "adaptation": {
      "strategy": "verify_resume",
      "basedOn": "上一轮缺少指标、基线或测量口径，继续追问可验证数据。"
    },
    ...
  },
  "progress": {"answered": 1, "target": 5, "current": 2, "percent": 20},
  "reportReady": false
}

// Deferred feedback mode:
{
  ...
  "feedback": {
    "questionId": "q_001",
    "deferred": true,
    "verdict": "deferred",
    "summary": "本轮反馈已延迟至最终报告。",
    "strengths": [],
    "gaps": [],
    "claimChecks": [],
    "coachTip": "",
    "knowledgeVerdict": "deferred"
  },
  ...
}
```

**Generate Report**:
```json
// Request: POST /api/interview
{
  "action": "report",
  "interviewId": "int_xyz789"
}

// Response: 200 OK
{
  "interviewId": "int_xyz789",
  "state": "completed",
  "overallScore": 72,
  "readiness": "borderline" | "not_ready" | "ready",
  "summary": "候选人展现了扎实的项目经验，但在技术深度和量化表达上仍有提升空间。",
  "dimensions": [
    {
      "key": "knowledge_depth",
      "label": "知识深度",
      "score": 68,
      "assessed": true,
      "sampleCount": 2,
      "summary": "基于 2 轮对应题型的结构化评估聚合，得分 68/100。",
      "evidence": ["理解分布式一致性基本概念", "缺少深度的权衡分析"]
    },
    ...
  ],
  "strengths": ["项目经验丰富", "表达清晰"],
  "risks": ["量化指标不足", "技术决策缺少深度"],
  "jdCoverage": [
    {
      "requirement": "分布式系统经验",
      "status": "covered" | "partial" | "missing",
      "evidence": ["q_001", "q_003"]
    },
    ...
  ],
  "projectCoverage": [
    {
      "project": "Payment Gateway",
      "depth": 2,
      "risks": ["缺少性能优化细节"]
    },
    ...
  ],
  "turns": [
    {
      "question": {...},
      "answer": "我在支付网关项目中...",
      "feedback": {...}
    },
    ...
  ],
  "nextDrills": ["针对本轮证据重答一遍，并补足个人职责、测量口径与取舍。"]
}
```

#### Streaming Format (NDJSON)

**POST /api/interview/stream**:
- Content-Type: `application/x-ndjson; charset=utf-8`
- Each line is a JSON object terminated by `\n`
- Server flushes after each line
- Three envelope types:

```json
// Execution traces (progress updates)
{"type": "trace", "trace": {"id": "...", "parent": "...", "span": "request", "name": "Validate interview answer", "status": "complete", "error": null, "detail": ""}}

// Final result (success or error)
{"type": "result", "status": 200, "data": {"interviewId": "...", "state": "questioning", ...}}

// Error result
{"type": "result", "status": 400, "data": {"error": {"code": "validation", "message": "...", "retryable": false, "field": "questionId"}}}
```

**Client cancellation**: Close connection → server stops processing

#### Error Format

```json
{
  "error": {
    "code": "validation" | "not_found" | "conflict" | "invalid_state" | "grounding" | "unavailable" | "internal",
    "message": "Human-readable error message",
    "retryable": true | false,
    "field": "fieldName"  // Optional, for validation errors
  }
}
```

**HTTP Status Codes**:
- `400 Bad Request`: `validation`, `invalid_json`
- `404 Not Found`: `not_found`
- `409 Conflict`: `conflict` (version mismatch, idempotency conflict), `invalid_state`
- `422 Unprocessable Entity`: `grounding` (evidence extraction failed)
- `429 Too Many Requests`: Rate limiting (not currently implemented)
- `500 Internal Server Error`: `internal`
- `503 Service Unavailable`: `unavailable` (model not configured, external service down)

#### Authentication & Security

- **Authorization**: `Authorization: Bearer <API_KEY>` header
- **CORS**: Configured via `AllowedOrigins` (default: `localhost:3000`, `127.0.0.1:3000`)
- **Request ID**: `X-Request-ID` header (server generates if missing, echoed in response)
- **Security Headers**:
  - `X-Content-Type-Options: nosniff`
  - `Referrer-Policy: no-referrer`
  - `Cache-Control: no-store` (on responses with sensitive data)

#### Size Limits

- Max JSON body: 256 KB (general endpoints)
- Max interview request: 2 MB
- Max audio body: 25 MB
- Max resume diagnosis: 12 MB
- Max chat message: 20,000 characters
- Max TTS text: 5,000 characters
- Max URL: 4,096 characters

#### Timeouts

- Read header timeout: 5 seconds
- Idle timeout: 90 seconds
- Interview run timeout: 5 minutes (for `/api/interview/stream`)

### 1.5 Dependencies & External Services

**LLM Client** (`backend/internal/llm/client.go`):
- Supports OpenAI-compatible APIs and Anthropic Claude
- JSON mode for structured outputs
- Vision support for image inputs
- Retry logic with exponential backoff

**Speech Services** (`backend/internal/speech/mimo.go`):
- **Transcription**: Mimo API (fallback: OpenAI Whisper)
- **Synthesis**: TTS provider (voice cloning support)
- Audio format detection and conversion

**Knowledge Retrieval** (`backend/internal/knowledge/`):
- Not fully implemented in current Go backend (stub)
- Intended for RAG-based knowledge injection

**Web Crawler** (`backend/internal/webcrawler/agent.go`):
- LLM-based content extraction from URLs
- Markdown conversion
- Error handling for inaccessible pages

**Resume Matcher** (`backend/internal/jobmatch/`):
- LLM-based JD + Resume matching
- Structured output with match score and reasoning

**Resume Diagnostician** (`backend/internal/resumediagnosis/agent.go`):
- LLM-based resume feedback
- Structured critique with actionable suggestions

### 1.6 Test Coverage

**Test Files**:
- `backend/internal/httpapi/*_test.go`: HTTP handler tests (8 files)
- `backend/internal/interview/*_test.go`: Domain logic tests (19 files, ~8,594 lines)
- Total interview package: ~8,594 lines of Go code

**Key Test Scenarios**:
- Idempotency: Duplicate answer requests return cached results
- Concurrency: Racing answer requests don't corrupt state
- Recovery: Failed LLM calls resume from checkpoints
- State transitions: Policy-based question adaptation
- Projection: Snapshot and event stream reconstruction
- Schema evolution: SQLite migration tests

---

## 2. Python Backend Design

### 2.1 Architecture Principles

1. **Domain-Driven Design**: Interview domain logic is independent of infrastructure
2. **Hexagonal Architecture**: Domain core + adapters (FastAPI, SQLite, LLM, DeerFlow)
3. **Clear Boundaries**: OfferPilot code must not import DeerFlow internal modules directly
4. **Testability**: Domain logic testable without HTTP server or database
5. **Gradual Migration**: New Python API coexists with Go API during transition

### 2.2 Directory Structure

```
backend/
├── app/
│   └── offerpilot/              # OfferPilot Python implementation
│       ├── __init__.py
│       ├── api/                 # FastAPI application layer
│       │   ├── __init__.py
│       │   ├── app.py           # FastAPI app factory
│       │   ├── middleware.py    # Auth, CORS, logging, request ID
│       │   ├── dependencies.py  # Dependency injection
│       │   └── routers/
│       │       ├── __init__.py
│       │       ├── health.py    # Health endpoints
│       │       ├── session.py   # Session management
│       │       ├── interview.py # Interview endpoints
│       │       ├── chat.py      # Chat streaming
│       │       ├── speech.py    # Transcription/TTS
│       │       └── auxiliary.py # Crawler, matcher, diagnosis
│       ├── domain/              # Core business logic (pure Python)
│       │   ├── __init__.py
│       │   ├── interview/
│       │   │   ├── __init__.py
│       │   │   ├── entities.py  # InterviewSession, Question, Assessment
│       │   │   ├── value_objects.py  # Focus, Difficulty, State enums
│       │   │   ├── service.py   # Interview orchestration
│       │   │   ├── policy.py    # Question adaptation policy
│       │   │   ├── errors.py    # DomainError, error codes
│       │   │   └── ports.py     # Repository interfaces, Agent protocols
│       │   ├── session/
│       │   │   ├── __init__.py
│       │   │   ├── store.py     # In-memory session store
│       │   │   └── memory.py    # Chat history memory
│       │   └── shared/
│       │       ├── __init__.py
│       │       └── types.py     # Shared types (EvidenceRef, SourceDocument)
│       ├── application/         # Use case orchestration
│       │   ├── __init__.py
│       │   ├── start_interview.py
│       │   ├── answer_question.py
│       │   ├── generate_report.py
│       │   └── dto.py           # Data transfer objects (request/response)
│       ├── infrastructure/      # External adapters
│       │   ├── __init__.py
│       │   ├── persistence/
│       │   │   ├── __init__.py
│       │   │   ├── sqlite_store.py       # SQLite repository implementation
│       │   │   ├── sqlite_commands.py    # Command/idempotency handling
│       │   │   ├── sqlite_events.py      # Event log implementation
│       │   │   ├── sqlite_recovery.py    # Checkpoint/lease management
│       │   │   └── migrations.py         # Schema migration runner
│       │   ├── llm/
│       │   │   ├── __init__.py
│       │   │   ├── deerflow_adapter.py   # Adapter to DeerFlow model factory
│       │   │   ├── openai_adapter.py     # Direct OpenAI client
│       │   │   └── client.py             # Unified LLM interface
│       │   ├── speech/
│       │   │   ├── __init__.py
│       │   │   ├── mimo_client.py        # Mimo transcription
│       │   │   └── tts_client.py         # TTS synthesis
│       │   ├── crawler/
│       │   │   ├── __init__.py
│       │   │   └── web_extractor.py      # Web content crawler
│       │   └── agents/
│       │       ├── __init__.py
│       │       ├── question_generator.py # Question generation agent
│       │       ├── assessor.py           # Answer assessment agent
│       │       ├── profile_builder.py    # Profile extraction agent
│       │       └── reporter.py           # Report generation agent
│       └── config/
│           ├── __init__.py
│           └── settings.py      # Configuration (from env vars)
└── tests/
    └── offerpilot/
        ├── unit/                # Domain logic tests
        ├── integration/         # Persistence + LLM tests
        └── e2e/                 # HTTP API tests
```

### 2.3 Domain Model (Python)

**Core Entities** (in `domain/interview/entities.py`):

```python
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional

class InterviewState(str, Enum):
    AWAITING_ANSWER = "awaiting_answer"
    COMPLETED = "completed"

class Focus(str, Enum):
    MIXED = "mixed"
    KNOWLEDGE = "knowledge"
    PROJECTS = "projects"

class Difficulty(str, Enum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"

@dataclass
class InterviewConfig:
    focus: Focus
    difficulty: Difficulty
    question_count: int
    language: str
    feedback_mode: str  # "immediate" | "deferred"

@dataclass
class Question:
    id: str
    text: str
    kind: str
    difficulty: Difficulty
    coverage_point_id: str
    evidence_refs: list[EvidenceRef]
    adaptation: QuestionAdaptation

@dataclass
class Assessment:
    correctness: int  # 0-5
    depth: int
    specificity: int
    ownership: int
    metrics: int
    tradeoffs: int
    strengths: list[str]
    gaps: list[str]
    factual_errors: list[str]
    claim_checks: list[ClaimCheck]
    evidence_refs: list[EvidenceRef]

@dataclass
class AnswerRecord:
    question: Question
    answer: AnswerPayload
    assessment: Assessment
    assessed_at: datetime

@dataclass
class InterviewSession:
    id: str
    client_session_id: str
    model: str
    config: InterviewConfig
    state: InterviewState
    profile: Profile
    sources: SourceCollection
    answers: list[AnswerRecord]
    current_question: Optional[Question]
    coverage_cursor: int
    started_at: datetime
    completed_at: Optional[datetime]
    version: int  # Optimistic locking

    def apply_answer(self, answer: AnswerPayload, assessment: Assessment, next_question: Optional[Question]) -> None:
        """Apply answer, update state, increment version."""
        # Mutate aggregate
        self.answers.append(AnswerRecord(...))
        self.current_question = next_question
        if next_question is None:
            self.state = InterviewState.COMPLETED
            self.completed_at = datetime.utcnow()
        self.version += 1
```

**Repository Protocol** (in `domain/interview/ports.py`):

```python
from abc import ABC, abstractmethod
from typing import Protocol

class InterviewRepository(Protocol):
    async def create(self, session: InterviewSession) -> None:
        """Create new interview session. Raises ConflictError if ID exists."""
        ...

    async def load(self, interview_id: str) -> InterviewSession:
        """Load session by ID. Raises NotFoundError if missing."""
        ...

    async def save(self, session: InterviewSession, expected_version: int) -> None:
        """Save session with optimistic locking. Raises ConflictError on version mismatch."""
        ...

class AgentProtocol(Protocol):
    async def generate_question(self, context: QuestionContext) -> Question:
        """Generate next interview question."""
        ...

    async def assess_answer(self, question: Question, answer: str, context: AssessmentContext) -> Assessment:
        """Assess answer quality."""
        ...
```

### 2.4 Application Layer

**Use Case: Answer Question** (in `application/answer_question.py`):

```python
from app.offerpilot.domain.interview.service import InterviewService
from app.offerpilot.domain.interview.errors import DomainError, ErrorCode
from app.offerpilot.infrastructure.persistence.sqlite_commands import CommandRepository

class AnswerQuestionUseCase:
    def __init__(
        self,
        interview_service: InterviewService,
        command_repo: CommandRepository,
    ):
        self.interview_service = interview_service
        self.command_repo = command_repo

    async def execute(self, request: AnswerRequest) -> AnswerResponse:
        # 1. Validate request
        self._validate(request)
        
        # 2. Create or get command for idempotency
        command, created = await self.command_repo.create_or_get(
            session_id=request.interview_id,
            action="answer",
            idempotency_key=request.client_answer_id,
            subject_id=request.question_id,
            request_hash=hash_json(request),
        )
        
        # 3. If command already succeeded, return cached result
        if command.status == "succeeded":
            return AnswerResponse.parse_obj(command.result)
        
        # 4. If command is running (race), wait and reload
        if command.status == "running":
            await self._wait_for_command(command.id)
            command = await self.command_repo.get(command.id)
            if command.status == "succeeded":
                return AnswerResponse.parse_obj(command.result)
        
        # 5. Transition command to running
        await self.command_repo.transition(command.id, "pending", "running")
        
        try:
            # 6. Execute domain logic
            response = await self.interview_service.answer(request)
            
            # 7. Commit result atomically (session + command + event)
            await self.command_repo.commit_answer(
                command_id=command.id,
                session=updated_session,
                result=response,
                event=AnswerCommittedEvent(...),
            )
            
            return response
        except Exception as e:
            # 8. Mark command as failed
            await self.command_repo.transition(command.id, "running", "failed", error=e)
            raise
```

### 2.5 Infrastructure Layer

#### SQLite Repository Implementation

**Key Challenges**:
1. **Timestamp Units**: Go uses milliseconds, Python `datetime` defaults to seconds → must convert to `int(dt.timestamp() * 1000)`
2. **JSON Serialization**: Must match Go's `encoding/json` behavior (field names, omitempty, null handling)
3. **Atomic Transactions**: Answer commit must update session + command + event in single transaction
4. **Connection Pooling**: SQLite with WAL mode, single writer connection

```python
import sqlite3
import json
from datetime import datetime
from typing import Optional

class SQLiteInterviewStore:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._init_db()
    
    def _init_db(self):
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA foreign_keys = ON")
        self._run_migrations(conn)
        conn.close()
    
    async def create(self, session: InterviewSession) -> None:
        snapshot_json = self._serialize_session(session)
        now_ms = int(datetime.utcnow().timestamp() * 1000)
        
        async with self._connection() as conn:
            cursor = await conn.execute(
                """
                INSERT INTO interview_sessions (id, version, snapshot_json, created_at_ms, updated_at_ms)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO NOTHING
                """,
                (session.id, session.version, snapshot_json, now_ms, now_ms),
            )
            if cursor.rowcount == 0:
                raise ConflictError(f"Interview {session.id} already exists")
    
    async def save(self, session: InterviewSession, expected_version: int) -> None:
        if session.version != expected_version + 1:
            raise ConflictError("Version mismatch")
        
        snapshot_json = self._serialize_session(session)
        now_ms = int(datetime.utcnow().timestamp() * 1000)
        
        async with self._connection() as conn:
            cursor = await conn.execute(
                """
                UPDATE interview_sessions
                SET version = ?, snapshot_json = ?, updated_at_ms = ?
                WHERE id = ? AND version = ?
                """,
                (session.version, snapshot_json, now_ms, session.id, expected_version),
            )
            if cursor.rowcount == 0:
                # Determine if not found or version conflict
                exists = await conn.execute("SELECT 1 FROM interview_sessions WHERE id = ?", (session.id,)).fetchone()
                if not exists:
                    raise NotFoundError(f"Interview {session.id} not found")
                raise ConflictError(f"Interview {session.id} version conflict")
    
    def _serialize_session(self, session: InterviewSession) -> bytes:
        """Serialize session to JSON blob, matching Go encoding/json behavior."""
        # Extract source contents for separate storage
        source_contents = {doc_id: doc.content for doc_id, doc in session.sources.documents.items()}
        
        # Build snapshot matching Go's sqliteSessionSnapshot
        snapshot = {
            "session": session.to_dict(),  # Must match Go JSON field names
            "sourceContents": source_contents if source_contents else None,  # omitempty behavior
        }
        return json.dumps(snapshot, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
```

#### LLM Adapter (DeerFlow Integration)

```python
from deerflow.agents.model_factory import ModelFactory
from app.offerpilot.domain.interview.ports import AgentProtocol

class DeerFlowLLMAdapter:
    def __init__(self, model_factory: ModelFactory):
        self.model_factory = model_factory
    
    async def generate_question(self, context: QuestionContext) -> Question:
        # Build prompt from context
        prompt = self._build_question_prompt(context)
        
        # Invoke DeerFlow model with structured output
        model = await self.model_factory.get_model(context.model_name)
        response = await model.structured_generate(
            prompt=prompt,
            schema=QuestionSchema,
            temperature=0.7,
        )
        
        return Question.from_dict(response)
    
    def _build_question_prompt(self, context: QuestionContext) -> str:
        # Construct prompt matching Go implementation
        return f"""You are conducting a technical interview...
        
Profile: {context.profile}
Previous questions: {context.previous_questions}
Policy decision: {context.policy_decision}

Generate the next interview question..."""
```

### 2.6 API Layer (FastAPI)

**FastAPI Application** (in `api/app.py`):

```python
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from app.offerpilot.api.routers import interview, health, session, chat, speech, auxiliary
from app.offerpilot.api.middleware import auth_middleware, request_id_middleware

def create_app() -> FastAPI:
    app = FastAPI(
        title="OfferPilot API",
        description="AI-powered technical interview coaching",
        version="1.0.0",
    )
    
    # Middleware
    app.middleware("http")(request_id_middleware)
    app.middleware("http")(auth_middleware)
    
    # CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-File-Name", "X-Request-ID"],
    )
    
    # Routers
    app.include_router(health.router)
    app.include_router(session.router, prefix="/api")
    app.include_router(interview.router, prefix="/api")
    app.include_router(chat.router, prefix="/api")
    app.include_router(speech.router, prefix="/api")
    app.include_router(auxiliary.router, prefix="/api")
    
    return app
```

**Interview Router** (in `api/routers/interview.py`):

```python
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from app.offerpilot.application.dto import StartRequest, AnswerRequest, ReportRequest
from app.offerpilot.application.start_interview import StartInterviewUseCase
from app.offerpilot.domain.interview.errors import DomainError, ErrorCode

router = APIRouter()

@router.post("/interview")
async def handle_interview(
    request: dict,
    use_case: StartInterviewUseCase = Depends(),
):
    """
    Multiplexed interview endpoint (action-based routing).
    Matches Go behavior: POST /api/interview with action field.
    """
    action = request.get("action")
    
    if action == "start":
        req = StartRequest.parse_obj(request)
        response = await use_case.execute(req)
        return response.dict(exclude_none=True)
    
    elif action == "answer":
        req = AnswerRequest.parse_obj(request)
        response = await use_case.execute(req)
        return response.dict(exclude_none=True)
    
    elif action == "report":
        req = ReportRequest.parse_obj(request)
        response = await use_case.execute(req)
        return response.dict(exclude_none=True)
    
    else:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "validation",
                    "message": "action must be start, answer, or report",
                    "retryable": False,
                    "field": "action",
                }
            },
        )

@router.post("/interview/stream")
async def handle_interview_stream(request: Request):
    """
    NDJSON-streamed interview with execution traces.
    Must match Go streaming behavior exactly.
    """
    async def generate():
        # Send trace events
        yield json.dumps({"type": "trace", "trace": {...}}) + "\n"
        
        # Execute interview logic
        try:
            result = await execute_interview(request_body)
            yield json.dumps({"type": "result", "status": 200, "data": result}) + "\n"
        except DomainError as e:
            yield json.dumps({"type": "result", "status": e.http_status, "data": {"error": e.to_dict()}}) + "\n"
    
    return StreamingResponse(
        generate(),
        media_type="application/x-ndjson; charset=utf-8",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )
```

### 2.7 Configuration

**Environment Variables** (in `config/settings.py`):

```python
from pydantic import BaseSettings

class OfferPilotSettings(BaseSettings):
    # Server
    offerpilot_host: str = "0.0.0.0"
    offerpilot_port: int = 8081
    offerpilot_api_key: str = ""
    offerpilot_require_auth: bool = True
    
    # Database
    offerpilot_db_path: str = "data/offerpilot.db"
    
    # LLM
    offerpilot_model_provider: str = "deerflow"  # "deerflow" | "openai"
    offerpilot_default_model: str = "gpt-4"
    
    # Speech
    offerpilot_speech_provider: str = "mimo"
    offerpilot_tts_provider: str = "openai"
    
    # Limits
    offerpilot_max_json_bytes: int = 256 * 1024
    offerpilot_max_interview_bytes: int = 2 * 1024 * 1024
    offerpilot_max_audio_bytes: int = 25 * 1024 * 1024
    offerpilot_interview_timeout: int = 300  # seconds
    
    class Config:
        env_file = ".env"
```

### 2.8 Testing Strategy

**Unit Tests** (domain logic, no I/O):
```python
def test_interview_state_transition():
    session = InterviewSession(...)
    assert session.state == InterviewState.AWAITING_ANSWER
    
    session.apply_answer(answer, assessment, next_question=None)
    assert session.state == InterviewState.COMPLETED
    assert session.version == 2
```

**Integration Tests** (with SQLite):
```python
@pytest.mark.asyncio
async def test_idempotent_answer(sqlite_store):
    # Submit answer twice with same idempotency key
    response1 = await use_case.execute(answer_request)
    response2 = await use_case.execute(answer_request)
    
    # Both return same result, no duplicate side effects
    assert response1 == response2
    
    session = await sqlite_store.load(interview_id)
    assert len(session.answers) == 1
```

**Contract Tests** (HTTP API matches Go):
```python
@pytest.mark.e2e
async def test_start_interview_response_format(client):
    response = await client.post("/api/interview", json={
        "action": "start",
        "config": {"focus": "mixed", "difficulty": "medium", "questionCount": 5, "language": "zh", "feedbackMode": "immediate"},
        "materials": {"jd": "...", "resume": "..."},
    })
    
    assert response.status_code == 200
    data = response.json()
    
    # Validate response schema matches Go exactly
    assert "interviewId" in data
    assert "state" in data
    assert data["state"] in ["questioning", "completed"]
    assert "profile" in data
    assert "question" in data
    assert "progress" in data
    
    # Validate question structure
    question = data["question"]
    assert "id" in question
    assert "index" in question
    assert "text" in question
    assert "kind" in question
    assert "focus" in question
    assert question["focus"] in ["knowledge", "project"]
```

### 2.9 Deployment

**Standalone FastAPI Application**:
```bash
# Start OfferPilot Python API on port 8081
cd backend
uvicorn app.offerpilot.api.app:create_app --host 0.0.0.0 --port 8081 --factory
```

**Nginx Reverse Proxy** (route based on migration status):
```nginx
upstream offerpilot_go {
    server localhost:8080;
}

upstream offerpilot_python {
    server localhost:8081;
}

server {
    listen 80;
    
    # Health checks → both backends
    location /health {
        proxy_pass http://offerpilot_go;
    }
    
    # Interview endpoints → route based on feature flag or gradual rollout
    location /api/interview {
        # Phase 1: All traffic to Go
        proxy_pass http://offerpilot_go;
        
        # Phase 2: Canary (10% to Python)
        # if ($request_id ~ ^[0-1]) {
        #     proxy_pass http://offerpilot_python;
        # }
        
        # Phase 3: Full migration
        # proxy_pass http://offerpilot_python;
    }
    
    # Other endpoints → Go (until migrated)
    location /api/ {
        proxy_pass http://offerpilot_go;
    }
}
```

---

## 3. Migration Plan

### 3.1 Phased Approach

**Phase 0: Audit and Design** (this document) ✓
- Audit Go backend contracts
- Design Python architecture
- Identify compatibility requirements

**Phase 1: Foundation** (Weeks 1-2)
- Set up Python project structure
- Implement domain entities and value objects
- Implement SQLite repository with migrations
- Unit tests for domain logic

**Phase 2: Core Interview Logic** (Weeks 3-4)
- Implement InterviewService
- Implement policy-based question adaptation
- Implement idempotency and command handling
- Integration tests with SQLite

**Phase 3: LLM Integration** (Week 5)
- Implement DeerFlow LLM adapter
- Implement agents (question generator, assessor, reporter)
- Mock LLM responses for testing

**Phase 4: HTTP API** (Week 6)
- Implement FastAPI routers
- Implement NDJSON streaming
- Implement middleware (auth, CORS, request ID)
- E2E contract tests against Go baseline

**Phase 5: Auxiliary Services** (Week 7)
- Implement speech adapters (transcription, TTS)
- Implement web crawler
- Implement resume matcher/diagnostician

**Phase 6: Recovery & Resilience** (Week 8)
- Implement checkpoint/resume logic
- Implement lease management
- Implement outbox pattern
- Chaos testing (kill processes mid-execution)

**Phase 7: Validation** (Week 9)
- Run contract test suite against both Go and Python
- Performance testing (latency, throughput)
- Load testing (concurrent requests, race conditions)
- Data migration testing (Go → Python database)

**Phase 8: Canary Deployment** (Week 10)
- Deploy Python API alongside Go
- Route 10% traffic to Python
- Monitor error rates, latency, state corruption
- Rollback plan

**Phase 9: Full Migration** (Week 11)
- Route 100% traffic to Python
- Deprecate Go API
- Monitor for 2 weeks

**Phase 10: Cleanup** (Week 12)
- Remove Go backend code
- Archive Go repository
- Update documentation

### 3.2 Compatibility Testing

**Contract Test Suite**:
- JSON schema validation for all requests/responses
- HTTP status code verification
- Error format validation
- Streaming format validation (NDJSON line-by-line comparison)
- Timestamp format verification (milliseconds vs seconds)
- Idempotency behavior (duplicate requests)
- Concurrency behavior (racing requests)

**Data Compatibility**:
- Serialize InterviewSession in Python, deserialize in Go → must succeed
- Serialize InterviewSession in Go, deserialize in Python → must succeed
- SQLite database created by Go must be readable by Python
- SQLite database created by Python must be readable by Go

**Behavioral Compatibility**:
- Same inputs to Go and Python must produce equivalent outputs (modulo LLM non-determinism)
- State transitions must be identical
- Error conditions must trigger same error codes and status codes

### 3.3 Risk Mitigation

**Risk**: Subtle JSON serialization differences break compatibility
- **Mitigation**: Exhaustive contract tests, schema validation, Go ↔ Python round-trip tests

**Risk**: Timestamp unit mismatch (seconds vs milliseconds)
- **Mitigation**: Dedicated timestamp conversion utilities, unit tests

**Risk**: SQLite concurrency issues (write contention)
- **Mitigation**: Single-writer connection pool (match Go behavior), optimistic locking tests

**Risk**: NDJSON streaming flush behavior differs
- **Mitigation**: Manual flush after each line, comparison tests with Go baseline

**Risk**: State corruption during migration (Go and Python write to same session)
- **Mitigation**: **Strict rule**: One backend owns one session at a time, routing is sticky by session ID

**Risk**: LLM adapter behaves differently than Go implementation
- **Mitigation**: Mock LLM responses for deterministic tests, A/B testing in production

---

## 4. Compatibility Checklist

### 4.1 HTTP API

- [ ] All endpoints return identical status codes for same inputs
- [ ] All response JSON fields match Go field names (camelCase)
- [ ] Error responses match Go error format exactly
- [ ] NDJSON streaming flushes after each line
- [ ] Streaming trace events match Go format
- [ ] Request size limits match Go limits
- [ ] Timeouts match Go timeouts
- [ ] Authentication behavior matches Go (Bearer token)
- [ ] CORS headers match Go CORS configuration
- [ ] Security headers match Go security headers
- [ ] Request ID propagation matches Go

### 4.2 Data Model

- [ ] InterviewSession JSON serialization matches Go
- [ ] Question JSON serialization matches Go
- [ ] Assessment JSON serialization matches Go
- [ ] EvidenceRef JSON serialization matches Go
- [ ] Profile JSON serialization matches Go
- [ ] Timestamps are milliseconds since epoch
- [ ] Enums serialize as strings (not integers)
- [ ] Null vs omitted fields match Go omitempty behavior
- [ ] Empty arrays serialize as `[]` (not null)

### 4.3 SQLite Schema

- [ ] Table names match Go exactly
- [ ] Column names match Go exactly
- [ ] Column types match Go (TEXT, INTEGER, BLOB)
- [ ] Constraints match Go (PRIMARY KEY, UNIQUE, CHECK)
- [ ] Indexes match Go
- [ ] Migration version table matches Go
- [ ] Timestamps stored as INTEGER milliseconds
- [ ] JSON stored as BLOB (not TEXT)
- [ ] Foreign key enforcement OFF (match Go)

### 4.4 State Machine

- [ ] Start → awaiting_answer transition matches Go
- [ ] Answer → awaiting_answer transition matches Go
- [ ] Answer → completed transition matches Go
- [ ] Policy decisions match Go (initial, prerequisite, follow_up, advance, complete)
- [ ] Question adaptation logic matches Go
- [ ] Progress calculation matches Go
- [ ] Report readiness logic matches Go

### 4.5 Idempotency

- [ ] Duplicate answer requests return cached result
- [ ] Idempotency key uniqueness enforced
- [ ] Request hash comparison matches Go
- [ ] Command status transitions match Go
- [ ] Racing requests block correctly

### 4.6 Concurrency

- [ ] Optimistic locking prevents lost updates
- [ ] Version conflict error matches Go
- [ ] Per-session coordination prevents races
- [ ] Session reload after blocking matches Go

### 4.7 Recovery

- [ ] Checkpoints saved at same points as Go
- [ ] Checkpoint state serialization matches Go
- [ ] LLM invocation deduplication matches Go
- [ ] Lease acquisition/release matches Go
- [ ] Resume logic matches Go

### 4.8 Auxiliary Services

- [ ] Speech transcription format matches Go
- [ ] TTS audio format matches Go
- [ ] Web crawler output matches Go
- [ ] Resume matcher output matches Go
- [ ] Resume diagnostician output matches Go

---

## 5. Open Questions

1. **DeerFlow Integration**: Should OfferPilot use DeerFlow's model factory, or maintain independent LLM clients?
   - **Recommendation**: Adapter pattern allows both; use DeerFlow for consistency but keep abstraction

2. **Shared Database**: Should Go and Python share the same SQLite database during migration?
   - **Recommendation**: Yes, but enforce session ownership (one backend per session)

3. **Event Publishing**: Should Python implement full outbox pattern immediately?
   - **Recommendation**: Implement tables but defer async publishing to Phase 6+

4. **Knowledge Retrieval**: Go backend has stubs for RAG; should Python implement fully?
   - **Recommendation**: Match Go behavior (stub); defer full RAG to post-migration

5. **Performance Target**: What are acceptable latency/throughput targets vs Go?
   - **Recommendation**: Python should be within 20% of Go latency, same throughput under load

---

## 6. Next Steps

**Immediate Actions**:
1. **Review this document** with team for completeness and accuracy
2. **Confirm compatibility requirements** (any relaxations acceptable?)
3. **Set up Python project structure** in `backend/app/offerpilot/`
4. **Implement SQLite repository** with schema migrations
5. **Write contract test harness** to validate Go ↔ Python equivalence

**Success Criteria for Phase 0**:
- [x] Complete audit of Go backend contracts
- [x] Document all HTTP endpoints, request/response formats, error codes
- [x] Document SQLite schema with all tables, columns, constraints
- [x] Document state machine behavior and policy decisions
- [x] Design Python architecture with clear boundaries
- [x] Identify all compatibility requirements
- [ ] Team review and approval ← **NEXT**

---

## Appendix A: Go Package Summary

| Package | Lines of Code | Responsibility |
|---------|--------------|----------------|
| `internal/httpapi` | ~2,500 | HTTP server, middleware, routing, serialization |
| `internal/interview` | ~8,600 | Interview domain logic, state machine, persistence |
| `internal/session` | ~300 | In-memory session store, chat history memory |
| `internal/llm` | ~800 | LLM client abstraction, JSON mode, retries |
| `internal/speech` | ~400 | Speech transcription and synthesis |
| `internal/webcrawler` | ~300 | Web content extraction |
| `internal/jobmatch` | ~200 | Resume + JD matching |
| `internal/resumediagnosis` | ~300 | Resume feedback |
| `internal/knowledge` | ~200 | Knowledge retrieval (stub) |
| `internal/profile` | ~400 | Profile extraction from materials |
| `internal/chat` | ~200 | Chat streaming client |
| `internal/harness` | ~600 | Interview agent execution (LangGraph-like) |
| `internal/executiontrace` | ~200 | Distributed tracing/span logging |
| `internal/config` | ~100 | Environment configuration |
| **Total** | **~15,100** | Full Go backend |

## Appendix B: Key Go Files to Reference

**Domain Logic**:
- `backend/internal/interview/service.go`: Core interview orchestration
- `backend/internal/interview/policy.go`: Question adaptation policy
- `backend/internal/interview/types.go`: Domain entities and value objects
- `backend/internal/interview/errors.go`: Domain error codes

**Persistence**:
- `backend/internal/interview/sqlite_store.go`: SQLite repository, schema migrations
- `backend/internal/interview/sqlite_persistence.go`: Command/event persistence
- `backend/internal/interview/recovery.go`: Checkpoint/resume logic

**HTTP API**:
- `backend/internal/httpapi/server.go`: HTTP server setup, middleware
- `backend/internal/httpapi/interview.go`: Interview endpoints, streaming

**Tests** (behavioral specs):
- `backend/internal/interview/*_test.go`: Domain logic tests (reference for expected behavior)
- `backend/internal/httpapi/*_test.go`: HTTP contract tests

---

**Document Status**: Phase 0 Complete, Awaiting Review  
**Next Milestone**: Team approval → Begin Phase 1 (Foundation)
