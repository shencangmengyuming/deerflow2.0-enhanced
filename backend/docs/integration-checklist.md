"""Integration checklist for production-ready OfferPilot Python backend."""

## 🔴 Phase 2A: Critical Features (Must-Have)

### 1. DeerFlow LLM Integration (4-6 hours)

**Current**: Stub agents return fake data
**Needed**: Real LLM calls to DeerFlow

**Files to create**:
- `infrastructure/llm/deerflow_adapter.py`
  - DeerFlowQuestionGenerator
  - DeerFlowAnswerAssessor
  - DeerFlowProfileBuilder
  - DeerFlowReportGenerator

**Changes**:
- Replace stub agents in `api/app.py` lifespan
- Use `deerflow.agents.model_factory.get_model_factory()`
- Call `model.structured_generate()` with prompts

**Test**: Generated questions should be real technical questions, not "关于XX，能分享一下你的理解吗？"

### 2. Command Idempotency (4-6 hours)

**Current**: Duplicate requests execute twice
**Needed**: Return cached result for duplicate idempotency_key

**Files to create**:
- `infrastructure/persistence/sqlite_commands.py`
  - CommandRepository.create_or_get()
  - CommandRepository.transition()
  - CommandRepository.get_by_idempotency_key()

**Changes**:
- `application/use_cases.py`: Wrap answer() in command pattern
- Check if command exists before executing
- Save result to `result_json` on success

**Test**: 
```python
# Same clientAnswerId twice should return same result
response1 = await answer(request)
response2 = await answer(request)  # Should be instant from cache
assert response1 == response2
```

### 3. Concurrency Control (2-3 hours)

**Current**: Racing requests can corrupt session state
**Needed**: Per-session lock/coordinator

**Files to modify**:
- `application/use_cases.py`: Add asyncio.Lock per session_id
- Use lock in answer() use case

**Code**:
```python
class InterviewUseCases:
    def __init__(self, ...):
        self._session_locks: dict[str, asyncio.Lock] = {}
    
    async def answer(self, request: AnswerRequest):
        lock = self._get_session_lock(request.interview_id)
        async with lock:
            # Load, process, save
            ...
```

**Test**: 
```python
# Two concurrent answers should serialize
await asyncio.gather(
    answer(req1),
    answer(req2),
)
# No version conflict errors
```

---

## 🟡 Phase 2B: Important Features (Should-Have)

### 4. NDJSON Streaming (2-3 hours)

**Current**: /api/interview/stream returns 501 Not Implemented
**Needed**: Real-time trace events

**Files to modify**:
- `api/routers/interview.py`: Implement handle_interview_stream()

**Code**:
```python
async def handle_interview_stream(request: Request):
    async def generate():
        # Wrap use case with trace callback
        async def on_trace(event):
            yield json.dumps({"type": "trace", "trace": event}) + "\n"
        
        result = await use_case.start_with_traces(req, on_trace)
        yield json.dumps({"type": "result", "status": 200, "data": result}) + "\n"
    
    return StreamingResponse(generate(), media_type="application/x-ndjson")
```

### 5. Session Management (1-2 hours)

**Current**: Session endpoints not implemented
**Needed**: POST /api/session, session memory

**Files to create**:
- `api/routers/session.py`
- `domain/session/store.py` (in-memory session store)

---

## 🟢 Phase 2C: Nice-to-Have Features

### 6. Event Sourcing (3-4 hours)
- Append events to `interview_session_events`
- Use for audit trail and replay

### 7. Checkpoint/Resume (4-6 hours)
- Save checkpoints during long LLM calls
- Resume from checkpoint on failure

### 8. Auxiliary Services (3-4 hours)
- Speech transcription/TTS
- Web crawler
- Resume matcher/diagnostician

---

## ✅ Acceptance Criteria

**Minimal Production-Ready** (Phase 2A complete):
- [ ] Real LLM-generated questions (not stub data)
- [ ] Real answer assessment (rubric scores, feedback)
- [ ] Idempotency: Duplicate requests return cached result
- [ ] Concurrency: No version conflicts under concurrent load
- [ ] Error handling: Domain errors map to correct HTTP status codes

**Contract Test** (Python output == Go output):
```bash
# Start interview with same materials
go_response = POST http://localhost:8080/api/interview {action: start, ...}
py_response = POST http://localhost:8081/api/interview {action: start, ...}

# Questions should be similar quality (not exact match due to LLM randomness)
assert go_response.question.text != "关于XX，能分享一下你的理解吗？"
assert py_response.question.text != "关于XX，能分享一下你的理解吗？"

# Schema should match exactly
assert go_response.keys() == py_response.keys()
assert go_response.progress == py_response.progress
```

---

## 📊 Completion Status

| Phase | Features | Status | Time |
|-------|----------|--------|------|
| Phase 1 | Domain + SQLite + API框架 | ✅ Done | 1 evening |
| **Phase 2A** | **LLM + Idempotency + Concurrency** | ❌ **TODO** | **1-2 days** |
| Phase 2B | Streaming + Session | 🔵 Optional | 0.5 day |
| Phase 2C | Events + Recovery + Auxiliary | 🔵 Optional | 1-2 days |

**Current**: 40% complete  
**After Phase 2A**: 80% complete (production-ready)  
**After Phase 2B**: 90% complete (feature-complete)  
**After Phase 2C**: 100% complete (full parity with Go)

---

## 🚀 Quick Win Path

**If you need it working ASAP** (1-2 days):
1. ✅ Already done: Structure, SQLite, API framework
2. 🔴 **Do Phase 2A**: LLM + Idempotency + Concurrency
3. 🎯 Deploy and test

**If you want full parity** (3-4 days):
1. ✅ Phase 1
2. 🔴 Phase 2A
3. 🟡 Phase 2B
4. 🟢 Phase 2C (selective)

---

## 🎓 Recommendation

**Current state**: 
- Good for **local testing** and **understanding the architecture**
- Not ready for **production** (fake LLM, no idempotency)

**To make it production-ready**:
- Complete **Phase 2A** (1-2 days of focused work)
- Then it can replace Go backend in production

**Alternative approach**:
- Keep Go backend for now
- Use Python backend for **new features** only
- Gradually migrate endpoints one by one
