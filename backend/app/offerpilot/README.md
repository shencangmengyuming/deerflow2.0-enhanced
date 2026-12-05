# OfferPilot Python Backend

Python 重构版 OfferPilot 后端，按迁移计划逐步对齐 Go 行为；面试 HTTP/NDJSON、答案原子持久化和恢复已实现。

## 项目结构

```
app/offerpilot/
├── domain/              # 领域层（纯业务逻辑）
│   ├── interview/       # 面试核心领域
│   │   ├── entities.py      # 实体（InterviewSession, Question, Assessment）
│   │   ├── value_objects.py # 值对象（State, Focus, Difficulty 枚举）
│   │   ├── errors.py        # 领域错误
│   │   ├── policy.py        # 题目适配策略
│   │   ├── service.py       # 领域服务
│   │   └── ports.py         # 接口定义（Repository, Agent）
│   ├── session/         # 会话管理
│   └── shared/          # 共享类型
│       └── types.py         # EvidenceRef, SourceDocument 等
│
├── application/         # 应用层（用例编排）
│   ├── dto.py           # 数据传输对象
│   └── use_cases.py     # 用例（Start, Answer, Report）
│
├── infrastructure/      # 基础设施层（适配器）
│   ├── persistence/
│   │   └── sqlite_store.py  # SQLite 持久化
│   ├── agents/
│   │   └── stub_agents.py   # LLM Agent 桩实现
│   ├── llm/             # 未接入生产的历史客户端
│   ├── speech/          # 语音服务（待实现）
│   └── crawler/         # 历史占位目录
│
├── interview/           # 四个有界结构化 agent、public evidence projection、安全 trace
├── crawler/             # 公网 URL 校验、固定 IP 连接、有界页面/职位提取
├── api/                 # API 层（FastAPI）
│   ├── app.py           # FastAPI 应用
│   ├── middleware/      # 中间件（认证、日志、Request ID）
│   └── routers/
│       ├── health.py    # 健康检查
│       └── interview.py # 面试接口
│
└── config/
    └── settings.py      # 配置管理
```

## 快速开始

### 1. 安装依赖

```bash
cd backend
# 依赖已在 pyproject.toml 中定义
uv sync
```

### 2. 配置环境变量

创建 `.env` 文件（可选）：

```bash
# Server
OFFERPILOT_HOST=0.0.0.0
OFFERPILOT_PORT=8081
OFFERPILOT_API_KEY=your-api-key-here
OFFERPILOT_REQUIRE_AUTH=false

# Database
OFFERPILOT_DB_PATH=data/offerpilot.db

# LLM
# Name an alias in DeerFlow config.yaml, which holds provider settings.
OFFERPILOT_DEFAULT_MODEL=gpt-4
OFFERPILOT_MODEL_MAX_CONCURRENT=1
```

`model_gateway/` provides shared DeerFlow model access for migrating application
services. One gateway caches one model per configured alias and bounds concurrent
text, structured, and streaming operations. Image inputs require the alias's
`supports_vision: true`. It returns typed text, thinking, and usage data and raises
sanitized errors instead of fabricating model output. Legacy LLM clients remain
available while their callers migrate; application startup now composes only the
shared gateway and calls `initialize()` once without a provider request.

Startup initializes SQLite migrations, the command repository, session memory,
and the corpus in `backend/knowledge/`. Missing or unreadable corpus data and
invalid database/model configuration abort startup with a sanitized error.
An existing empty corpus can start but keeps readiness false. Speech is available only when the selected
provider has all its credentials; absent credentials leave it unavailable.

`POST /api/transcribe` accepts a raw audio body with its `Content-Type` and
optional `X-File-Name`, bounded by `OFFERPILOT_MAX_AUDIO_BYTES` (25 MiB by
default). `POST /api/tts` accepts strict JSON `text`, optional `voice`, and
optional `format`; `input` and other unknown fields are rejected. JSON is
bounded by `OFFERPILOT_MAX_JSON_BYTES` (256 KiB), and text by
`OFFERPILOT_MAX_TTS_TEXT_CHARS` (5000 Unicode characters). Mimo forwards the
requested `wav` or `mp3` format to its provider. Xunfei produces WAV only and
fails explicitly for MP3 rather than labeling PCM bytes as MPEG. Speech errors
retain the frontend-compatible top-level legacy `error` shape, while provider
exception text and credentials never enter responses or logs.

When `OFFERPILOT_REQUIRE_AUTH=true`, non-health API routes require a Bearer token
checked with constant-time comparison against `OFFERPILOT_API_KEY`; a missing
server key fails explicitly. Requests with an `Origin` outside
`OFFERPILOT_ALLOWED_ORIGINS` return `403 origin_not_allowed`, including
preflights. Every response carries a caller-supplied or generated
`X-Request-ID`, `X-Content-Type-Options: nosniff`, and
`Referrer-Policy: no-referrer`. Structured request logs contain only request ID,
method, path (never query), status, duration, and stable error code—never bodies,
audio, credentials, resume/answer content, model output, or private knowledge.
Focused verification:
`uv run pytest tests/offerpilot/test_speech_contract.py tests/offerpilot/test_security_middleware.py -q`.

`POST /api/chat` streams actual model output through the shared gateway. It
keeps the latest 40 user/assistant messages per client session and uses the
original OfferPilot coaching prompt. SSE sends `session`, optional provider
`thinking_delta`, `text_delta`, and `done` with token usage, followed by `[DONE]`.
Failures send a sanitized `error` followed by `[DONE]`; incomplete, empty, or
cancelled generations never add an assistant history entry. Disconnects close
the provider iterator and await its asynchronous cleanup before releasing the
response. The response owns and joins the streaming task: a bounded graceful
drain lets natural cleanup finish, then one cancellation stops an active read.
Provider adapters must make finalizers cancellation-safe; arbitrary iterators
with long, cancellation-unsafe finalizers do not meet this contract. A stopped
request never commits an assistant entry during draining. Session creation
trims client IDs and rejects duplicates; a padded ID colliding with an existing
session returns the Go-compatible session creation error without changing its
history. An absent chat service
returns HTTP 503. The message limit is `OFFERPILOT_MAX_MESSAGE_CHARS` (default
20000 Unicode characters), in addition to the bounded JSON body.

`POST /api/resume/diagnose` and `/api/v1/resume/diagnose` now use the shared
gateway for typed resume diagnosis. Send `content` and optional `images` (up to
three JPEG/PNG data URLs, each at most 3 MiB). The JSON body limit is
`OFFERPILOT_MAX_RESUME_DIAGNOSIS_BYTES` (default 12 MiB). Text supplies career
facts; images supply visual layout evidence and require a vision-capable alias.
The response contains `overallScore`, `summary`, `strengths`, `risks`, semantic
`diagnosis`, `layout`, `mode`, `agent`, `traceId` and `traceIds`. A semantic
validation failure allows one repair; failed parsing, unavailable models or a
second invalid result return sanitized HTTP 503 `resume_diagnosis_failed`.
Text-only layout scores are zero and indicate that visual judgment was absent.

`POST /api/match` and `/api/v1/match` accept `jd` and `resume`, with strict JSON
bounded by `OFFERPILOT_MAX_INTERVIEW_BYTES` (default 2 MiB). The shared gateway
produces semantic `score`, `matched`, `missing`, `suggestions`, `level`, `focus`,
`summary`, four-part `breakdown`, and requirement-to-resume `evidence` mappings.
Scores must equal the four integer dimensions exactly. Matched claims require
positive evidence quoting the supplied resume; missing verdicts can explain absent evidence. Invalid
semantic results get one repair; parsing, provider, configuration, timeout, or
exhausted repair failures return sanitized HTTP 503 `matching_failed`. Responses
carry server-generated `agent`, `traceId`, and `traceIds` without private traces.

`POST /api/crawl` and `/api/v1/crawl` accept strict JSON `{"url":"https://..."}`
and return the Go `text`, optional `title`, `source`, `provider`, `strategy`,
`agent`, `tool`, `traceId` and `traceIds` fields. URLs default to HTTPS, omit
fragments, reject credentials and are limited to 4096 Unicode characters; the
request uses `OFFERPILOT_MAX_JSON_BYTES` (256 KiB default). All DNS answers must
be public. Every redirect is validated again, and connections use a checked IP
while preserving the origin Host and TLS certificate/SNI checks. System proxies,
ambient credentials and cookies are absent. Each fetch allows three redirects,
10 seconds including DNS/body streaming, and 2 MiB. The transport requests
uncompressed data and rejects unsolicited encodings to bound decompression.

Extraction uses BeautifulSoup's built-in HTML parser. Script, style, noscript,
template and navigation content are removed before selecting the document title;
visible text has single spaces. Titles inside removed nodes cannot hide the
remaining document title or appear in result metadata.
Embedded JSON/JSON-LD job data is parsed with byte/node bounds and never executed.
Useful deterministic content returns `fast_path` without a model call. A page
shell can trigger at most four model-selected GET reads within 90 seconds, using
the existing shared gateway. Targets must exactly match observed page links;
each read uses the same safe fetcher and final content still comes from the
deterministic extractor. Unsupported or script-only pages can return explicit
`422 page_content_missing`; JavaScript execution and provider-specific APIs are
not inferred. Errors preserve `invalid_url`, `url_not_allowed`, `page_too_large`,
`crawl_timeout`, `crawl_canceled`, `crawl_failed` and `crawler_unavailable`.
Crawler logs contain no page body, credentials or fetched URL. Enable ordinary
application logs; httpcore DEBUG logging is rejected because it can emit private
upstream headers. Crawler initialization and health make no network/model calls.

The interview knowledge retriever reuses the same BM25 index, with stable entry
IDs, `source="knowledge"`, original file locators, and bounded excerpts. It
returns at most 20 entries (default 8). Context queries prioritize the active
objective and question; full JD/resume seed retrieval only without an objective.
Models consume these references instead of choosing arbitrary files or IDs.

`GET /health/live` reports process liveness. `GET /health` reports actual service
capabilities and knowledge entry count. `GET /health/ready` returns HTTP 503 while
required services are absent or the knowledge corpus is empty. Startup now wires
real profile, question, assessment and report adapters to the same model gateway
and knowledge retriever. A nonempty corpus can be ready without optional speech
or crawling. Startup performs no interview inference.

Interview agents return bounded typed output and validate every evidence field
against the supplied canonical/retrieved set. Invalid schema or semantics permits
one repair within the role timeout (90 seconds; assessment 180 seconds); provider
failure or a second invalid result returns sanitized unavailability, never a canned
answer. Assessment/report evidence is mandatory. Knowledge references are projected
to stable SHA-256 opaque IDs, `knowledge:` locators and public question text before
entering domain data; raw corpus paths and reference answers remain adapter-local.
DTO projection also protects legacy snapshot references. Reports load completed,
persisted turns and aggregate existing rubric scores instead of reassessing them.
Question generation receives full typed prior turn history plus the current
pending answer/assessment/decision without applying that turn early. A failed
generation leaves session answers, state and coverage cursor unchanged.
Knowledge public references resolve deterministically through an in-memory
canonical index, independently of BM25 ranking or result limits. Every referenced
knowledge entry in question/assessment history and persisted report evidence is
recovered for private-body guards; unknown or altered references fail closed.
Private bodies remain adapter-local and are never written into interview snapshots,
trace events or public DTOs. Repetition validation uses only the most recent six
questions and remains inside the single-repair boundary.

Deterministic policy follows Go thresholds, area-specific follow-up axes and a
maximum depth of two per root; completion counts the pending answer. Snapshot JSON
preserves coverage area, root identity and decisions without a schema migration.
Legacy snapshots infer area from resume evidence and reconstruct roots from parent
links. Request-local `ExecutionTrace` accepts fixed stages/statuses, IDs, counts,
timings and failure classes only; no materials, answers, model output or aliases.
Answer persistence requires a durable command repository. One SQLite transaction
checks the expected session version, writes its snapshot, appends the committed
event and saves the successful command response. Any failure rolls those writes
back. Retrying the same `clientAnswerId` and canonical JSON hash returns the stored
response without another assessment; a changed request or another key for the
same question returns 409. Concurrent requests on one application instance wait
on the session lock. Another instance seeing a running command returns 503 and
does not call the model. A process lost while running leaves that command running;
it is never silently retried. A recorded failed command can retry the same request.
Hashing and execution share one validated typed answer: omitted inputMode means
text and omitted durationMs means zero. Text whitespace is retained, with trimming
used only to reject an empty answer. Historical empty-principal commands are
identified before insertion and migrated for the requested session/key in one
SQLite transaction. Old raw hashes may omit only typed defaults (inputMode=text,
durationMs=0); their finite equivalent forms upgrade to the canonical hash in that
same transaction. Their IDs, state, response, error and timestamps remain intact.
Nondefault omissions and other hash changes conflict. An existing target key
conflicts explicitly instead of creating a second
command; no bulk command migration runs at startup.

Recovery uses `GET /api/v1/interviews/{id}`, `/review` and `/events?after=0&limit=100`.
Snapshots restore current questions, turns, progress and deferred feedback; review
always reveals feedback and returns schema `1.0.0`. Review recovers only reference
bodies bound to answered questions by exact canonical public-reference lookup.
Missing or altered knowledge fails explicitly. Private reference bodies are used
only for that requested review response and never saved in SQLite, traces or logs.
Events expose metadata and `nextSequence`, without raw payloads; `after` must be
nonnegative and `limit` between 1 and 1000.

Interview JSON accepts both `/api/interview` and `/api/v1/interview`.
`/api/interview/stream` reads and validates the bounded JSON body before response
construction and sends compact UTF-8 NDJSON: safe `trace` envelopes followed by
exactly one `result` envelope, including business failures. Both transports use
one action executor. Public question/feedback/profile/report mappings follow Go's
camelCase fields, omitted optionals, positive half-up rounding and evidence-based
report dimensions, coverage and readiness. Request and captured result data use
`OFFERPILOT_MAX_INTERVIEW_BYTES`; fixed error metadata remains available when
the configured input limit is smaller than the error envelope.

An accepted command continues after disconnect within
`OFFERPILOT_INTERVIEW_TIMEOUT` (default 300 seconds). Stream writes and trace queue
delivery stop, while answer commit/replay retains the same SQLite transaction.
At most 64 commands are admitted per process; excess requests return a retryable
503. Each stream buffers at most 64 trace events, dropping excess progress instead
of blocking the command. Shutdown joins accepted bounded tasks before releasing
the shared gateway. Resume/answer bodies, private knowledge and paths are excluded
from traces. Recover or retry with the same `clientAnswerId` after a lost response.

HTTP/stream verification:
`uv run pytest tests/offerpilot/test_interview_http.py tests/offerpilot/test_interview_stream.py tests/offerpilot/test_interview_recovery.py -q`.

Persistence/recovery verification:
`uv run pytest tests/offerpilot/test_answer_idempotency.py tests/offerpilot/test_interview_recovery.py -q`.

Interview verification (provider I/O replaced with local deterministic test adapters):
`uv run pytest tests/offerpilot/test_interview_agents.py tests/offerpilot/test_interview_policy.py tests/offerpilot/test_lifecycle_health.py -q`.

Focused matching, retrieval and lifecycle checks:
`uv run pytest tests/offerpilot/test_job_match.py tests/offerpilot/test_interview_knowledge.py tests/offerpilot/test_lifecycle_health.py -q`.

OfferPilot's model gateway requires tracing and debug/verbose model output to be
disabled and models to have no callbacks or listeners. It rejects unsafe state
at initialization and before each model operation so private resumes and answers
cannot reach those observers. It leaves application tracing and shared models
unchanged; unsafe configurations receive a sanitized model-unavailable error.
Calls also isolate callback state from the original model wrapper and explicitly
disable tracing for their execution, so concurrent callback changes cannot
observe private input. Provider clients remain shared rather than reinitialized.

### 3. 运行测试

```bash
python test_offerpilot.py
```

输出示例：
```
============================================================
OfferPilot API Test
============================================================
✓ SQLite store initialized: data/offerpilot.db
✓ Interview service initialized
✓ Use cases initialized

--- Testing Start Interview ---
✓ Interview started: interview_abc123
  State: questioning
  First question: 请描述一下你在分布式系统方面的经验。
  Progress: {'answered': 0, 'target': 3, 'current': 1, 'percent': 0}

--- Testing Answer Question ---
✓ Answer processed
  State: questioning
  Feedback score: 85
  Feedback verdict: strong
  Next question: 具体的性能指标是多少？QPS 和延迟分别是什么水平？

============================================================
✓ All tests passed!
============================================================
```

### 4. 启动服务器

```bash
python run_offerpilot.py
```

或使用 uvicorn：

```bash
uvicorn app.offerpilot.api.app:app --host 0.0.0.0 --port 8081
```

服务启动后访问：
- API 文档: http://localhost:8081/docs
- 健康检查: http://localhost:8081/health

## API 接口

### 健康检查

```bash
GET /health
GET /health/live
GET /health/ready
```

### 开始面试

```bash
POST /api/interview
Content-Type: application/json

{
  "action": "start",
  "clientSessionId": "session_001",
  "model": "gpt-4",
  "config": {
    "focus": "mixed",
    "difficulty": "medium",
    "questionCount": 5,
    "language": "zh",
    "feedbackMode": "immediate"
  },
  "materials": {
    "jd": "Looking for backend engineer...",
    "resume": "Experience with Go, Redis..."
  }
}
```

### 回答问题

```bash
POST /api/interview
Content-Type: application/json

{
  "action": "answer",
  "interviewId": "int_abc123",
  "questionId": "q_001",
  "clientAnswerId": "ans_001",
  "answer": {
    "text": "我在支付网关项目中...",
    "inputMode": "text"
  }
}
```

### 生成报告

```bash
POST /api/interview
Content-Type: application/json

{
  "action": "report",
  "interviewId": "int_abc123"
}
```

## 与 Go 版本的兼容性

### ✅ 已实现

- [x] SQLite schema 兼容（表结构、字段类型、时间戳毫秒）
- [x] Domain 实体和值对象
- [x] 面试状态机（start → answer → report）
- [x] Policy 决策引擎（initial → prerequisite/follow_up/advance → complete）
- [x] 乐观锁（version 控制）
- [x] HTTP API 接口（/api/interview）
- [x] 健康检查接口
- [x] 错误格式（code, message, retryable, field）
- [x] Request ID 中间件
- [x] CORS 支持

### 🚧 待实现

- [x] Command 幂等性（interview_commands 表）
- [x] Event Sourcing（interview_session_events）
- [x] Snapshot/Review/Events 恢复
- [x] NDJSON 流式响应（/api/interview/stream）
- [x] DeerFlow LLM 集成（真实有界结构化 agents）
- [ ] 语音服务（transcription/TTS）
- [ ] 爬虫服务
- [x] Resume Diagnostician (typed text and multimodal output with one semantic repair)
- [x] Resume Matcher
- [ ] 认证中间件

### 📊 兼容性测试

运行契约测试（与 Go 对比）：

```bash
# TODO: 实现契约测试套件
pytest tests/contract/
```

## 开发指南

### 添加新的 LLM Agent

1. 在 `infrastructure/agents/` 创建新 agent
2. 实现对应的 Protocol（如 `QuestionGenerator`）
3. 在 `app.py` 中注入依赖

### 集成 DeerFlow 模型

```python
# infrastructure/llm/deerflow_adapter.py
from deerflow.agents.model_factory import ModelFactory

class DeerFlowQuestionGenerator:
    def __init__(self, model_factory: ModelFactory):
        self.model_factory = model_factory
    
    async def generate(self, context: QuestionContext) -> Question:
        model = await self.model_factory.get_model(context.model)
        response = await model.structured_generate(
            prompt=self._build_prompt(context),
            schema=QuestionSchema,
        )
        return Question.from_dict(response)
```

### 添加新路由

```python
# api/routers/new_feature.py
from fastapi import APIRouter

router = APIRouter()

@router.post("/new-endpoint")
async def handle_new_feature(request: dict):
    # Implementation
    pass

# 在 app.py 中注册
app.include_router(new_feature.router, prefix="/api")
```

## 性能指标

| 指标 | 目标 | 当前状态 |
|------|------|----------|
| Start Interview | < 2s | ⏱️ 待测试 |
| Answer Question | < 3s | ⏱️ 待测试 |
| Generate Report | < 5s | ⏱️ 待测试 |
| Concurrent Requests | 100 req/s | ⏱️ 待测试 |

## 故障排查

### SQLite 锁定错误

```
sqlite3.OperationalError: database is locked
```

**解决方案**：检查是否有其他进程占用数据库，增加 `busy_timeout`。

### Import 错误

```
ModuleNotFoundError: No module named 'app.offerpilot'
```

**解决方案**：确保从 `backend/` 目录运行脚本。

### 时间戳不匹配

Go 使用毫秒，Python 默认秒。确保所有时间戳转换使用：

```python
int(datetime.utcnow().timestamp() * 1000)  # 转为毫秒
datetime.utcfromtimestamp(ms / 1000)       # 从毫秒转回
```

## 部署

### Docker

```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY backend/ .
RUN pip install uv && uv sync
CMD ["python", "run_offerpilot.py"]
```

### Nginx 灰度路由

```nginx
upstream offerpilot_go {
    server localhost:8080;
}

upstream offerpilot_python {
    server localhost:8081;
}

server {
    location /api/interview {
        # 10% 流量到 Python
        if ($request_id ~ ^[0-1]) {
            proxy_pass http://offerpilot_python;
        }
        proxy_pass http://offerpilot_go;
    }
}
```

## 贡献

1. 遵循现有代码风格（使用 `ruff` 格式化）
2. 新功能需添加测试
3. 保持与 Go 版本的外部行为一致性
4. 更新文档

## License

与主项目相同

---

**状态**: 🚧 开发中 | **版本**: 1.0.0-alpha | **最后更新**: 2024-12-05
