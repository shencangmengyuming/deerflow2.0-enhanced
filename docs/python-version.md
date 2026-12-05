# OfferPilot Python 版本技术文档

## 📋 文档概览

本文档详细说明 OfferPilot Python 版本的架构、实现细节、与 Go 版本的关系，以及使用指南。

---

## 🏗️ 项目架构

### 技术栈

**后端**：
- **语言**: Python 3.9+
- **框架**: FastAPI (异步 Web 框架)
- **数据库**: SQLite + Event Sourcing
- **语音服务**: Mimo ASR/TTS + Xunfei (讯飞) ASR/TTS
- **LLM 集成**: DeerFlow + OpenAI API
- **搜索**: BM25 (中英文混合分词)

**前端**：
- **框架**: Next.js 14+ (React)
- **语言**: TypeScript
- **UI**: Tailwind CSS
- **状态管理**: React Hooks

### 目录结构

```
deerflow2.0-enhanced/
├── backend/                          # Python 后端
│   ├── app/offerpilot/
│   │   ├── api/                      # API 路由层
│   │   │   ├── app.py               # FastAPI 应用入口
│   │   │   ├── middleware/          # 中间件（认证、日志等）
│   │   │   └── routers/             # API 端点
│   │   │       ├── interview.py     # 面试流程 API
│   │   │       ├── speech.py        # 语音服务 API
│   │   │       ├── knowledge.py     # 知识库 API
│   │   │       ├── auxiliary.py     # 辅助服务 API
│   │   │       ├── session.py       # 会话管理 API
│   │   │       └── health.py        # 健康检查 API
│   │   │
│   │   ├── domain/                   # 领域模型层
│   │   │   ├── interview/           # 面试领域
│   │   │   │   ├── entities.py      # 实体（Interview, Question, Answer）
│   │   │   │   ├── service.py       # 领域服务
│   │   │   │   └── events.py        # 领域事件
│   │   │   └── session/             # 会话领域
│   │   │       ├── memory.py        # 聊天记忆
│   │   │       └── store.py         # 会话存储
│   │   │
│   │   ├── application/              # 应用服务层
│   │   │   └── use_cases.py         # 用例（InterviewUseCases）
│   │   │
│   │   ├── infrastructure/           # 基础设施层
│   │   │   ├── llm/                 # LLM 客户端
│   │   │   │   ├── client.py        # DeerFlow 客户端
│   │   │   │   └── deerflow_adapter.py  # LLM Agents 适配器
│   │   │   ├── speech/              # 语音服务
│   │   │   │   ├── speech_service.py    # 统一接口
│   │   │   │   └── xunfei_client.py     # 讯飞客户端
│   │   │   ├── knowledge/           # 知识库
│   │   │   │   └── index.py         # BM25 索引
│   │   │   ├── persistence/         # 数据持久化
│   │   │   │   ├── sqlite_store.py  # SQLite 存储
│   │   │   │   └── commands.py      # 命令存储（Event Sourcing）
│   │   │   └── agents/              # Stub Agents
│   │   │       └── stub_agents.py   # 简化实现
│   │   │
│   │   └── config/                   # 配置
│   │       └── settings.py          # 环境变量配置
│   │
│   ├── knowledge/                    # 知识库数据（486 条）
│   ├── data/                         # SQLite 数据库文件
│   ├── requirements.txt              # Python 依赖
│   └── run_offerpilot.py            # 启动脚本
│
├── web/                              # Next.js 前端
│   ├── src/
│   │   ├── app/                     # Next.js App Router
│   │   ├── components/              # React 组件
│   │   └── lib/                     # 工具库
│   ├── public/                      # 静态资源
│   └── package.json
│
├── docs/                             # 文档目录
│   ├── python-version.md            # 本文档
│   ├── deployment.md                # 部署指南（Go 版本）
│   └── ...
│
├── assets/                           # 静态资源（截图、Logo）
├── models.yml                        # LLM 模型配置
├── .env.example                      # 环境变量示例
├── README.md                         # 主文档
├── DEPLOYMENT_GUIDE.md              # Python 版本部署指南
├── HONEST_COMPARISON.md             # 真实功能对比
└── ASR_TRANSCRIPTION_FIX.md         # ASR 修复说明
```

---

## 🔄 与 Go 版本的关系

### 历史背景

- **Go 版本**: 原始项目，使用 TypeScript/Node.js 实现后端
- **Python 版本**: 基于 DeerFlow 2.0 项目重构，使用 Python/FastAPI 实现后端

### 关键区别

| 维度 | Go 版本 (TypeScript) | Python 版本 |
|------|---------------------|-------------|
| **后端语言** | TypeScript/Node.js | Python 3.9+ |
| **Web 框架** | 原生 http | FastAPI |
| **并发模型** | Event Loop (单线程) | asyncio (协程) |
| **语音服务** | 仅 Mimo | Mimo + **Xunfei** |
| **LLM 集成** | 直接 OpenAI SDK | DeerFlow 适配器 |
| **知识库** | TypeScript 实现 | Python 实现 |
| **前端** | Next.js | Next.js (相同) |

### 功能对齐度

✅ **已对齐的核心功能**:
- 面试流程（start → answer → report）
- 聊天会话管理
- 知识库搜索（486 条知识）
- Resume Matcher（简历匹配）
- Resume Diagnostician（简历诊断）
- Mimo 语音服务

🆕 **Python 版本新增功能**:
- **Xunfei (讯飞) 语音服务**（TTS + ASR）
- 多 LLM 供应商支持（DeerFlow 适配器）
- Event Sourcing 命令存储
- 更完善的中间件（认证、日志、安全头）

⚠️ **部分实现差异**:
- Web Crawler（Python 版本为 Stub 实现）
- 错误处理细节可能不同
- 超时设置可能不同

---

## 🚀 快速开始

### 环境要求

- Python 3.9+
- Node.js 18+
- SQLite 3
- 可选：Docker

### 安装步骤

#### 1. 后端安装

```bash
cd backend

# 创建虚拟环境
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# 安装依赖
pip install -r requirements.txt

# 配置环境变量
cp ../.env.example .env
# 编辑 .env 填入你的 API Keys
```

#### 2. 前端安装

```bash
cd web
npm install
```

### 配置说明

编辑 `backend/.env`:

```bash
# 服务器配置
OFFERPILOT_HOST=0.0.0.0
OFFERPILOT_PORT=8081

# 数据库
OFFERPILOT_DB_PATH=data/offerpilot.db

# LLM 配置
OFFERPILOT_MODEL_PROVIDER=deerflow  # 或 openai
OFFERPILOT_DEFAULT_MODEL=gpt-4
DEERFLOW_API_KEY=your_key
DEERFLOW_BASE_URL=https://api.deerflow.cn

# 语音服务提供商 (mimo | xunfei)
OFFERPILOT_SPEECH_PROVIDER=mimo

# Mimo 配置（推荐）
MIMO_API_KEY=your_key
MIMO_BASE_URL=https://api.xiaomimimo.com/v1
MIMO_ASR_MODEL=mimo-v2.5-asr
MIMO_TTS_MODEL=mimo-v2.5-tts
MIMO_TTS_VOICE=mimo_default

# Xunfei 配置（可选，新功能）
XUNFEI_APP_ID=your_app_id
XUNFEI_API_KEY=your_api_key
XUNFEI_API_SECRET=your_api_secret
XUNFEI_TTS_VOICE=xiaoyan
```

### 启动服务

#### 方式 1：分别启动

```bash
# 终端 1：启动后端
cd backend
python run_offerpilot.py

# 终端 2：启动前端
cd web
npm run dev
```

#### 方式 2：使用 PID 管理

```bash
# 启动后端
cd backend
nohup python run_offerpilot.py > /tmp/offerpilot-python.log 2>&1 &
echo $! > /tmp/offerpilot-python.pid

# 启动前端
cd web
nohup npm run dev > /tmp/offerpilot-web.log 2>&1 &
echo $! > /tmp/offerpilot-web.pid

# 停止服务
kill $(cat /tmp/offerpilot-python.pid)
kill $(cat /tmp/offerpilot-web.pid)
```

### 验证安装

```bash
# 检查后端健康
curl http://localhost:8081/health

# 预期输出:
{
  "status": "ok",
  "knowledgeEntries": 486,
  "speechConfigured": true,
  "modelConfigured": true
}

# 检查语音服务
curl http://localhost:8081/api/speech/providers

# 访问前端
# 浏览器打开: http://localhost:3000
```

---

## 🎯 核心功能说明

### 1. 面试流程

#### 启动面试

**API**: `POST /api/interview`

```json
{
  "action": "start",
  "job_description": "招聘 Python 后端工程师...",
  "resume": "我是一名有 5 年经验的..."
}
```

**流程**:
1. ProfileBuilder 分析 JD 和简历
2. 生成面试轮次规划
3. QuestionGenerator 生成第一个问题
4. 返回 `interview_id` 和第一个问题

#### 回答问题

**API**: `POST /api/interview`

```json
{
  "action": "answer",
  "interview_id": "iv_xxx",
  "question_id": "q_xxx",
  "answer": "我认为微服务架构..."
}
```

**流程**:
1. AnswerAssessor 评估回答质量
2. 给出分数和反馈
3. QuestionGenerator 生成下一个问题或结束

#### 生成报告

**API**: `POST /api/interview`

```json
{
  "action": "report",
  "interview_id": "iv_xxx"
}
```

**流程**:
1. ReportGenerator 分析所有问答
2. 生成综合评估报告
3. 返回报告内容

### 2. 语音服务

#### 语音识别 (ASR)

**API**: `POST /api/transcribe`

**前端方式**（原始 body）:
```javascript
await fetch('/api/transcribe', {
  method: 'POST',
  headers: { 'Content-Type': 'audio/wav' },
  body: audioBlob
});
```

**multipart 方式**:
```bash
curl -X POST http://localhost:8081/api/transcribe \
  -F "file=@recording.wav" \
  -F "language=zh"
```

**支持的提供商**:
- **Mimo**: Whisper 模型，支持多种格式（wav, mp3, webm）
- **Xunfei**: 讯飞 ASR，自动转换为 16kHz PCM

#### 语音合成 (TTS)

**API**: `POST /api/tts`

```json
{
  "input": "你好，这是面试反馈",
  "voice": "xiaoyan",  // Xunfei
  "speed": 50,         // 0-100, Xunfei only
  "volume": 50,
  "pitch": 50
}
```

### 3. 知识库搜索

**API**: `GET /api/knowledge/search?q=RAG&limit=5`

**实现**:
- BM25 搜索算法
- 中英文混合分词（Han unigrams + bigrams）
- 短语匹配加权
- 486 条专业知识

**搜索示例**:
```bash
curl "http://localhost:8081/api/knowledge/search?q=微服务架构&limit=3"
```

### 4. 辅助服务

#### Resume Matcher

**API**: `POST /api/match`

匹配简历与 JD 的相关度，输出语义分析。

#### Resume Diagnostician

**API**: `POST /api/resume/diagnose`

诊断简历问题，给出改进建议。

#### Web Crawler (Stub)

**API**: `POST /api/crawl`

抓取网页内容（当前为 Stub 实现）。

---

## 🔧 技术细节

### 1. Event Sourcing

Python 版本使用 Event Sourcing 模式存储面试命令：

```python
# 每个操作都记录为命令
command = {
    "command_id": "cmd_xxx",
    "interview_id": "iv_xxx",
    "action": "answer",
    "payload": {...},
    "timestamp": "2024-12-05T03:00:00Z"
}

# 存储到 SQLite
command_repo.save(command)

# 可以重放历史
events = command_repo.get_by_interview(interview_id)
```

**优势**:
- 完整的操作审计日志
- 可以重放历史状态
- 便于调试和分析

### 2. 语音服务架构

```python
# 统一接口
class SpeechServiceInterface(ABC):
    @abstractmethod
    async def transcribe(audio_data: bytes, format: str, language: str) -> str:
        pass
    
    @abstractmethod
    async def synthesize(text: str, voice: str, **kwargs) -> bytes:
        pass

# Mimo 实现
class MimoSpeechService(SpeechServiceInterface):
    async def transcribe(...):
        # 调用 Mimo API (OpenAI 兼容)
        
# Xunfei 实现
class XunfeiSpeechService(SpeechServiceInterface):
    async def transcribe(...):
        # 1. 转换音频格式（WAV → 16kHz PCM）
        # 2. WebSocket 连接
        # 3. 分块发送音频
        # 4. 实时接收结果

# 工厂模式切换
service = SpeechServiceFactory.create(
    provider=SpeechProvider.XUNFEI,
    app_id="xxx",
    api_key="xxx",
    api_secret="xxx"
)
```

### 3. 音频格式转换 (Xunfei)

Xunfei 要求 16kHz 单声道 PCM，需要转换：

```python
def _convert_to_pcm_16k(audio_data: bytes) -> bytes:
    with wave.open(io.BytesIO(audio_data), 'rb') as wav:
        # 1. 立体声 → 单声道（平均两个声道）
        if channels == 2:
            mono_samples = [(left + right) // 2 for ...]
        
        # 2. 降采样到 16kHz（简单抽取）
        if framerate != 16000:
            resampled = [samples[int(i * step)] for ...]
        
        return pcm_data
```

### 4. BM25 搜索

知识库使用 BM25 算法：

```python
# 参数
K1 = 1.35  # 词频饱和度
B = 0.72   # 文档长度归一化

# 计算公式
idf = log(1 + (N - df + 0.5) / (df + 0.5))
tf_norm = tf * (K1 + 1) / (tf + K1 * (1 - B + B * doc_len / avg_len))
score = sum(idf * tf_norm for each term)

# 短语匹配加权
if query in document:
    score *= 1.15
```

---

## 🐛 已知问题与解决方案

### 1. Xunfei ASR 转写失败

**问题**: 前端提示"录音转写失败"

**原因**:
1. 缺少 `asyncio` 导入
2. API 不支持原始 body（只支持 multipart）
3. 音频格式不兼容（需要转换）

**解决方案**: 见 [ASR_TRANSCRIPTION_FIX.md](../ASR_TRANSCRIPTION_FIX.md)

### 2. 长录音超时

**问题**: 录音超过 60 秒转写失败

**解决方案**: 增加超时时间或分段处理

```python
# 修改 xunfei_client.py
async with websockets.connect(url, timeout=120) as ws:  # 增加到 120 秒
    ...
```

### 3. 并发请求限制

**问题**: 多个用户同时使用时响应变慢

**解决方案**: 使用 Gunicorn 多 worker

```bash
gunicorn app.offerpilot.api.app:app \
  --worker-class uvicorn.workers.UvicornWorker \
  --workers 4 \
  --bind 0.0.0.0:8081
```

---

## 📊 性能优化

### 1. 数据库优化

```sql
-- 添加索引
CREATE INDEX idx_interviews_created ON interviews(created_at);
CREATE INDEX idx_commands_interview ON commands(interview_id);
```

### 2. 缓存知识库

```python
# 在内存中缓存知识库索引
@lru_cache(maxsize=1)
def get_knowledge_index():
    return KnowledgeIndex.load(knowledge_dir)
```

### 3. 异步并发

```python
# 并行调用 LLM
results = await asyncio.gather(
    llm.generate_question(...),
    llm.assess_answer(...),
    return_exceptions=True
)
```

---

## 🔐 安全建议

### 1. API 认证

```bash
# .env
OFFERPILOT_REQUIRE_AUTH=true
OFFERPILOT_API_KEY=随机生成的强密钥

# 生成密钥
openssl rand -hex 32
```

### 2. CORS 配置

```python
# 生产环境限制来源
OFFERPILOT_ALLOWED_ORIGINS=https://yourdomain.com
```

### 3. 敏感信息

```bash
# 不要提交 .env 到 Git
echo ".env" >> .gitignore

# 不要在日志中打印密钥
logger.info(f"API Key: {api_key[:8]}***")
```

---

## 📚 相关文档

| 文档 | 说明 |
|------|------|
| [README.md](../README.md) | 项目总览 |
| [DEPLOYMENT_GUIDE.md](../DEPLOYMENT_GUIDE.md) | 完整部署指南 |
| [HONEST_COMPARISON.md](../HONEST_COMPARISON.md) | 与 Go 版本真实对比 |
| [ASR_TRANSCRIPTION_FIX.md](../ASR_TRANSCRIPTION_FIX.md) | ASR 问题修复说明 |
| [deployment.md](deployment.md) | Go 版本部署指南 |
| [agent-harness-architecture.md](agent-harness-architecture.md) | Agent 架构设计 |

---

## 🤝 贡献指南

### 开发流程

1. Fork 项目
2. 创建功能分支：`git checkout -b feature/my-feature`
3. 编写代码和测试
4. 提交：`git commit -m "feat: add my feature"`
5. 推送：`git push origin feature/my-feature`
6. 创建 Pull Request

### 代码规范

- Python: PEP 8
- TypeScript: ESLint + Prettier
- 提交消息: Conventional Commits

---

## 📞 支持与反馈

- **Issues**: GitHub Issues
- **文档**: `/docs` 目录
- **示例**: `/assets/demo.md`

---

## 📄 许可证

与 Go 版本相同，遵循项目 LICENSE 文件。

---

**最后更新**: 2024-12-05  
**版本**: 1.0.0  
**维护者**: Python Backend Team
