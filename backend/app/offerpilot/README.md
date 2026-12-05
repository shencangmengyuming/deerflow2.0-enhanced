# OfferPilot Python Backend

OfferPilot 的 Python 后端复用 DeerFlow 配置和模型工厂，对齐只读 Go 参考实现的
聊天、简历诊断、匹配、结构化面试、语音和职位抓取契约。生产路径不包含 mock、
固定模型评分或无效 JSON 的伪造回退。实现已接受离线契约验证；真实提供商、浏览器、
重启和 GPU 验收状态见 [验证记录](../../../docs/offerpilot-python-migration-verification.md)。

## 结构与模型生命周期

- `model_gateway/`：每个已配置 alias 只构造一个模型，共享一个并发信号量；启动
  `initialize()` 校验配置但不推理。默认并发为 1，关闭仅释放本应用引用，不清理共享 GPU。
- `interview/`：ProfileBuilder、QuestionGenerator、AnswerAssessor、CoveragePlanner、
  ReportGenerator，全部复用同一 gateway；有界结构化输出与一次修复，失败显式返回。
- `domain/interview/`：Go 阈值、追问深度/轴、状态机；`application/` 管理幂等、恢复和公开投影。
- `infrastructure/persistence/`：SQLite 快照、命令、事件和版本 CAS；`knowledge/` 为内部 BM25 检索。
- `infrastructure/speech/`：MiMo JSON 协议、讯飞音频解码与终态验证。
- `crawler/`：固定 IP/TLS 安全传输、静态提取、校园招聘适配器、有界发现。
- `api/`：FastAPI 路由、严格有界请求、安全恢复、日志和生命周期。

模型 alias 来自仓库根目录的 DeerFlow `config.yaml`，不是独立的 OfferPilot API
客户端。图像输入要求 `supports_vision: true`。回调、追踪、verbose/debug 和提供商
DEBUG 日志在模型操作前校验；不安全配置拒绝调用，不静默篡改共享模型或全局追踪状态。

## 配置与启动

从 `backend/` 运行 `uv sync` 安装已声明依赖。按部署需要配置环境变量或本地 `.env`，
不要将真实密钥写入版本库：

```dotenv
OFFERPILOT_HOST=127.0.0.1
OFFERPILOT_PORT=18081
OFFERPILOT_DB_PATH=data/offerpilot.db
OFFERPILOT_DEFAULT_MODEL=deepseek-live
OFFERPILOT_MODEL_MAX_CONCURRENT=1
OFFERPILOT_REQUIRE_AUTH=true
# OFFERPILOT_API_KEY 由安全环境提供
```

当前本地正式配置使用仓库根目录（已忽略）的 `config.yaml`：模型 alias 为
`deepseek-live`，底层模型为 `deepseek-flash`，通过
`deerflow.models.patched_deepseek:PatchedChatDeepSeek` 加载，输出上限为 8192 tokens。
`api_key` 只写 `$DEEPSEEK_API_KEY` 环境变量引用，不得把真实密钥写入 YAML 或提交。

启动使用 `uv run python run_offerpilot.py`，它配置安全 JSON 日志并关闭 Uvicorn
access log。直接使用默认 Uvicorn 命令会绕过该日志配置，不是推荐部署入口。
启动迁移 SQLite、严格加载 `backend/knowledge/` 并发布一个服务容器；配置/数据库/
语料错误脱敏后终止启动。空语料使 readiness=false。缺失可选语音密钥不会伪造服务。
测试或迁移验收应选择独立端口和临时数据库，避免占用用户服务的 3000/8081。

任意非空 `OFFERPILOT_API_KEY` 都启用 Bearer 常量时间校验，与 RequireAuth 标志
无关；RequireAuth=true 且无密钥时拒绝受保护 API。精确的 health 路径公开。
`OFFERPILOT_ALLOWED_ORIGINS` 控制允许来源；不允许来源返回 403，允许的 OPTIONS
返回 204，无需认证。所有响应，包括恢复后的 500，都具有 `Cache-Control: no-store`、
安全请求 ID、nosniff 和 no-referrer。日志只包含方法、匹配路由模板（或 unmatched）、
状态、耗时、请求 ID 和稳定错误码，不包含原始路径、查询、请求体或提供商异常。

## API 契约

| 接口 | 行为 |
| --- | --- |
| `GET /health`, `/health/live`, `/health/ready` | 相同 Go 字段集合，service=`offerpilot-python`、version=`0.4.2`；ready 不满足时 503 |
| `POST /api/session` | 创建会话；规范化 ID，重复 ID 不覆盖历史 |
| `POST /api/chat` | 真实 SSE：session、thinking_delta、text_delta、done、`[DONE]`；失败为 error + `[DONE]` |
| `POST /api/resume/diagnose`, `/api/v1/resume/diagnose` | content + 可选 images；语义诊断及显式布局评估状态 |
| `POST /api/match`, `/api/v1/match` | jd + resume；结构化维度分数和证据映射 |
| `POST /api/crawl`, `/api/v1/crawl` | 公网 URL；Go text/title/source/provider/strategy 结果 |
| `POST /api/interview`, `/api/v1/interview` | action=start/answer/report |
| `POST /api/interview/stream` | 安全 trace NDJSON，最后恰好一个 result；与 JSON 共享执行器 |
| `GET /api/v1/interviews/{id}` | 恢复当前题、进度、轮次和延迟反馈 |
| `GET /api/v1/interviews/{id}/review` | schema 1.0.0；仅按已答题固定引用恢复答案正文 |
| `GET /api/v1/interviews/{id}/events` | after/limit 有界的元数据事件页，无原始载荷 |
| `POST /api/transcribe` | 原始 WAV/MP3 音频体，可选 X-File-Name |
| `POST /api/tts` | 严格 JSON text、可选 voice/format；不接受 input 别名 |
| `GET /api/speech/providers` | 可用提供商能力，不暴露密钥 |

知识列表和搜索不提供公共路由。普通 DTO、快照和日志不暴露私有语料正文/路径。
Review 是有意保留的已答题证据正文接口，要求相同 API 认证且 no-store；正文不存回数据库。

默认输入上限：JSON 256 KiB、面试 2 MiB、简历诊断 12 MiB、音频 25 MiB、聊天
20000 字符、TTS 5000 字符。简历支持至多三张 JPEG/PNG data URL，每张 3 MiB。
语义验证最多修复一次；无效模型/提供商输出返回脱敏错误而非固定结果。
聊天每会话保留最近 40 条消息，仅成功且非空的完整输出写入助手历史。
断连停止输出并关闭模型迭代器，等待清理后释放容量。

## 面试状态、证据与持久化

Start 接受 config 和 materials（jd/resume 为字符串或 `{name,text}`）；允许材料
为空但内部知识检索提供有效锚点的知识面试。所有模型引用必须逐字段匹配所给锚点。
知识引用先转为稳定不透明 ID、`knowledge:` locator 和公开题名，再进入领域快照。

生成题目后冻结该题的知识引用集合；评估只按这些引用精确解析，不根据回答重新 BM25
检索，也不扩展到整个 coverage 集合。模型私有参考正文只存在于局部适配器上下文。
公开叙述检查正文泄漏：完整参考答案、内部 marker、来源路径及私有来源独有的分句或
连续片段仍失败关闭；能在公开 JD/简历中定位的通用技术表述不会被误判。未知或
篡改的历史引用失败关闭。问题携带已持久化历史及本轮
待提交的答案/评估/决策；题目生成失败不提交答案或覆盖游标。

Go 确定性策略选择 prerequisite/follow_up/advance/complete，最多根题深度二。
ADVANCE 由共享 gateway 的 CoveragePlanner 根据候选优先级、已问次数、最后轮次、
题型分布及评估信号选择有效目标；游标耗尽不固定重复末题，没有 planner 不静默降级。

回答必须带 `clientAnswerId`。单事务检查 expected version，写快照、事件/游标与命令
成功响应，任何一步失败全部回滚。同键同规范化请求重放已存结果；不同请求/已答题
冲突返回 409。跨实例 running 命令返回 503，不重复推理；崩溃留下 running 状态，
不会自动再执行。仅确定 failed 的同请求允许重试。旧空 principal 命令按请求单行迁移，
仅允许省略默认 inputMode=text/durationMs=0 的有限旧哈希形式。

Report 在完成后聚合既有评分，不重新评分。首次成功报告投影存入 snapshot JSON，
version+1 并 CAS；重复读取和重建仓库返回同一报告，竞争写入返回 CAS 获胜快照。
保存失败回滚并返回安全错误。没有数据库 schema 迁移；旧快照 report 缺失视为未生成。

每进程最多接受 64 个后台面试命令，默认 300 秒截止。NDJSON 断连仅停止进度输出，
已接受命令仍完成原子提交；关闭应用会等待这些有界命令。进度只有固定 stage/status、
计数和耗时，包含 planner，不含材料、答案、alias 或模型输出。

## 语音

MiMo 默认 BaseURL=`https://api.xiaomimimo.com/v1`，ASR=`mimo-v2.5-asr`，
TTS=`mimo-v2.5-tts`，voice=`mimo_default`。请求使用 Go 的 `/chat/completions`
JSON input_audio/messages/audio 协议和双认证头。ASR 临时错误最多三次请求（100/200 ms
退避），TTS 不重试。响应 identity 编码且流式上限 32 MiB；TTS 严格解码 base64。
仅 2xx 响应可成功；408/429/5xx 为临时失败，其余非 2xx（包括重定向）为提供商拒绝。
讯飞要求有效音频解码及终态消息，超时/部分结果失败；PCM TTS 包装为真实的 16 kHz
单声道 16-bit WAV，MP3 输出显式拒绝。WebSocket 日志隔离，签名 URL 不进入日志。
语音 HTTP 错误保留前端兼容的顶层 error 字段，提供商正文/密钥不回传。

## 爬虫

每个 DNS 答案必须为公网地址；逐次重定向校验，连接固定到已校验 IP，保留 Host、TLS
证书验证/SNI。无环境代理/认证/全局 cookie；TLS >=1.2，最多三次重定向，单次 10 秒，
流式 2 MiB，拒绝压缩响应避免解压分配绕过上限。HTML/JSON 静态提取不执行脚本。

固定 Alibaba/ByteDance 校招适配器遵循 Go 的 endpoint、POST/GET、token 和字段 fixture。
Alibaba 仅将初始页面返回的 cookie 对转发到同源 API；跨源 POST 拒绝。静态 JS/API
发现最多读取 256 KiB、200 匹配、32 候选，确定性预读最多八次；模型回退最多四次
已观察 URL 选择，整个回退 90 秒。所有读取复用相同 SSRF/IP/TLS/大小防线。
候选保留 script/API/document 来源；script 不论 MIME 都只扫描候选，不能成为 JD。
发现结果要求有效职位 JSON 或含正文结构的 HTML，纯文本发现结果明确拒绝；直接输入
页面的普通文本快速路径不变。普通读取与 provider POST 共享超时归一化，HTTPX 和
墙钟超时均返回 408 `crawl_timeout`。
无法提取有效内容返回明确错误，不伪造 JD；日志不含 URL、正文、签名或 cookie。

## 离线验证与真实验收

从 `backend/` 运行：

```bash
uv run pytest tests/offerpilot -q
OFFERPILOT_LIVE_SMOKE=0 DEERFLOW_LIVE_TESTS=0 uv run pytest -q -rs
uv run ruff check .
uv run pytest scripts/test_offerpilot_soak_verify.py scripts/test_offerpilot_gpu_analyze.py -q
```

旧根目录 smoke 已改为同步 pytest 包装、临时数据库和安全断言，不打印私有结果。
真实模型/语音 smoke 仅在显式 `OFFERPILOT_LIVE_SMOKE=1` 后执行；DeerFlow live
测试另需 `DEERFLOW_LIVE_TESTS=1`。配置文件存在本身不授权网络调用。

从 `web/` 可安全运行 `npm run build`、`npm run test:e2e -- --list` 和
`node --test scripts/offerpilot-e2e-*.test.mjs`。真实 E2E 需显式授权、mock=false，
并设置 `OFFERPILOT_E2E_BACKEND_URL=http://127.0.0.1:<独立端口>`；前端默认 3300，
拒绝复用服务和 3000/8081。验证直连及 BFF 的 Python 身份，严格检查 SSE 终态、音频
容器、浏览器实际音频解码、五次回答进度和最终报告；禁用 trace/screenshot/video 和
持久化失败输出。WAV 校验受支持编码、采样宽度、速率和数据对齐；MP3 校验完整帧长，
不是只检查签名。响应 JSON/NDJSON 解析错误固定化，私有内容断言只比较布尔值；
执行模式的报告器只输出序号与状态，隐藏异常、步骤、附件和 worker 输出。真实验收
须保留此报告器，不用 `--reporter` 覆盖。离线自测需要已安装 Chromium，仅使用
合成 DOM/音频并拦截网络；不启动前后端服务，不等同于真实 E2E 或扬声器播放验证。

GPU harness 默认独立 18082、临时 DB 和自有进程组；监听端口归属、readiness、SSE/
JSON 终态都通过后才接受样本。`--preflight` 和 `--verify` 为离线自测入口，实际 soak
仍需 `OFFERPILOT_GPU_SOAK_ALLOW_LIVE=1`。重启 harness 另需显式授权。
真实浏览器、重启、提供商日志检查和 GPU soak 未执行时必须标为 UNVERIFIED，
不能用离线通过替代。详细计数、风险和测试期间偏差见验证记录及最终修复报告。
