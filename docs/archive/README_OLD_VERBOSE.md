<div align="center">

# OfferPilot - Python Backend

**让每一次 AI / LLM 工程面试，都有证据、有反馈、有进步。**

从 JD 与简历分析，到自适应模拟面试、语音诊断和能力报告的一站式 AI 面试 Agent。

**🎉 Python 后端版本 v0.4.2 - 核心功能对齐，语音服务增强！**

[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](./LICENSE)
[![Version](https://img.shields.io/badge/version-0.4.2-blue.svg)](./CHANGELOG.md)
[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)](./backend)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-009688?logo=fastapi&logoColor=white)](./backend)
[![Node.js](https://img.shields.io/badge/Node.js-18+-5FA04E?logo=nodedotjs&logoColor=white)](./web)

[功能模块](#-功能模块) · [快速开始](#-快速开始) · [架构概览](#-架构概览) · [对比 Go 版本](#-与-go-版本对比)

</div>

---

## 📌 关于此版本

### Python Backend v0.4.2 (2024-12-05)

这是 OfferPilot 的 **Python/FastAPI 后端实现**，提供与原 Go/TypeScript 版本相同的核心功能，并增强了语音服务支持。

**核心特性**：
- ✅ **完整的面试流程**：JD 分析 → 自适应提问 → 答案评估 → 综合报告
- ✅ **知识库系统**：486 条专业知识，BM25 搜索引擎
- ✅ **语音服务**：Mimo (OpenAI 兼容) + **Xunfei 讯飞**（新增）
- ✅ **Event Sourcing**：完整的操作审计日志
- ✅ **相同前端**：Next.js Web 界面（从 Go 版本复制）

**与 Go 版本的关系**：
- Go/TypeScript 版本：原始实现，仅支持 Mimo 语音
- Python 版本：重构实现，支持 Mimo + **Xunfei**（中文识别更好）
- 核心功能对齐度：**90%+**（详见 [HONEST_COMPARISON.md](HONEST_COMPARISON.md)）

**重要文档**：
- 📘 [Python 版本技术文档](docs/python-version.md) - 完整架构和使用指南
- 🚀 [部署指南](DEPLOYMENT_GUIDE.md) - 部署检查清单
- 📊 [真实对比](HONEST_COMPARISON.md) - 与 Go 版本的诚实对比
- 🔧 [变更日志](CHANGELOG.md) - v0.4.2 完整更新说明

---

## ✨ 为什么选择 Python 版本？

- **核心功能对齐**：面试流程、知识库、辅助服务与 Go 版本保持一致
- **语音服务增强**：支持 Mimo + **讯飞（Xunfei）**，中文语音识别更准确
- **Event Sourcing**：完整的操作审计日志，可重放历史
- **易于扩展**：Python 代码更易读，FastAPI 异步性能好
- **完整文档**：详细的技术文档和部署指南

**适合场景**：
- ✅ 需要中文语音服务（Xunfei）
- ✅ Python 技术栈团队
- ✅ 需要自定义扩展
- ✅ 学习 AI Agent 架构

**不适合场景**：
- ❌ 需要 100% 与 Go 版本一致（建议用 Go 版本）
- ❌ 生产环境要求极高稳定性（Go 版本更成熟）

---

## 🚀 快速开始

### 前提条件

- Python 3.10+
- Node.js 18+
- npm 或 yarn

### 1. 克隆项目

```bash
git clone <repository-url>
cd deerflow2.0-enhanced
```

### 2. 启动 Python 后端

```bash
cd backend

# 安装依赖
pip install -r requirements.txt

# 配置环境变量
cp ../.env.example .env
# 编辑 .env，配置以下内容：
# - LLM API Key (DeerFlow 或 OpenAI)
# - 语音服务凭证 (Mimo 或 Xunfei)

# 启动后端（会自动创建数据库）
python run_offerpilot.py
```

后端将在 `http://localhost:8081` 启动。

### 3. 启动 Web 前端

```bash
cd web

# 安装依赖
npm install

# 配置环境变量
cp .env.example .env
# 编辑 .env，设置：
# BACKEND_URL=http://localhost:8081

# 启动开发服务器
npm run dev
```

前端将在 `http://localhost:3000` 启动。

### 4. 访问应用

打开浏览器访问 **http://localhost:3000**

---

## 📋 功能模块

### 核心功能

#### 1. 智能面试流程
- ✅ **Profile 提取** - 从 JD 和简历中提取关键信息
- ✅ **Question 生成** - 自适应生成面试问题
- ✅ **Answer 评估** - 实时评估回答质量
- ✅ **Report 生成** - 生成详细的面试报告

#### 2. 语音服务（比 Go 版本更强）
- ✅ **Mimo TTS/ASR** - 多语言语音合成和识别
- ✅ **Xunfei (讯飞) TTS/ASR** - 中文语音优化，Go 版本没有
- ✅ **供应商切换** - 灵活切换语音服务供应商
- ✅ **多音色支持** - 讯飞支持 xiaoyan、aisjiuxu 等多种音色

#### 3. 知识库系统
- ✅ **486 条专业知识** - 覆盖架构、工程、RAG、多智能体等
- ✅ **BM25 搜索** - 中英文混合分词和检索
- ✅ **自动索引** - 从 `knowledge/` 目录自动加载
- ✅ **API 端点** - 支持搜索和列表查询

#### 4. 辅助服务
- ✅ **Resume Matcher** - 简历和 JD 语义匹配
- ✅ **Resume Diagnostician** - 多模态简历诊断
- ⚠️ **Web Crawler** - Stub 实现（待完整实现）

#### 5. 数据持久化
- ✅ **SQLite 存储** - 轻量级本地数据库
- ✅ **Event 溯源** - 完整的事件记录
- ✅ **幂等性保证** - 防止重复操作
- ✅ **Command 存储** - 可审计的操作历史

---

## 🎙️ 讯飞语音配置（Python 独有）

### 获取讯飞凭证

1. 访问 [讯飞开放平台](https://www.xfyun.cn/)
2. 注册并创建应用
3. 获取以下凭证：
   - `APPID`
   - `APIKey`
   - `APISecret`

### 配置后端

编辑 `backend/.env`：

```bash
# 语音服务供应商 (mimo | xunfei)
OFFERPILOT_SPEECH_PROVIDER=xunfei

# 讯飞配置
XUNFEI_APP_ID=你的-app-id
XUNFEI_API_KEY=你的-api-key
XUNFEI_API_SECRET=你的-api-secret
XUNFEI_TTS_VOICE=xiaoyan
```

### 重启后端并验证

```bash
# 重启后端
cd backend
python run_offerpilot.py

# 验证配置
curl http://localhost:8081/api/speech/providers | jq '.providers.xunfei.available'
# 应该返回: true
```

### 测试语音功能

```bash
cd backend

# 测试 TTS（文字转语音）
curl -X POST http://localhost:8081/api/tts \
  -H "Content-Type: application/json" \
  -d '{"input":"你好，我是讯飞语音","voice":"xiaoyan"}' \
  --output test.wav

# 测试 ASR（语音识别）
curl -X POST http://localhost:8081/api/transcribe \
  -F "file=@test.wav" \
  -F "language=zh"
```

---

## 📊 API 文档

### 核心端点

```
POST /api/interview              - 面试操作（start/answer/report）
POST /api/interview/stream       - 流式面试（NDJSON）
GET  /api/v1/interviews/{id}     - 获取面试详情
GET  /api/v1/interviews/{id}/review - 获取面试回顾

POST /api/session                - Session 管理
POST /api/chat                   - Chat 对话（SSE 流式）

POST /api/transcribe             - 语音识别（ASR）
POST /api/tts                    - 语音合成（TTS）
GET  /api/speech/providers       - 查询语音供应商

GET  /api/knowledge/search       - 搜索知识库
GET  /api/knowledge/entries      - 列出所有知识条目

POST /api/crawl                  - Web 爬虫
POST /api/match                  - 简历匹配
POST /api/resume/diagnose        - 简历诊断

GET  /health                     - 健康检查
```

### 交互式文档

访问 **http://localhost:8081/docs** 查看完整的 Swagger UI 文档。

---

## 🏗️ 架构概览

```
┌─────────────────────────────────────────────────────────┐
│                     Web 前端 (Next.js)                   │
│  - React 组件                                            │
│  - 配置界面                                              │
│  - 语音录制                                              │
└─────────────────────────────────────────────────────────┘
                            │
                            ↓ HTTP/SSE
┌─────────────────────────────────────────────────────────┐
│              Python 后端 (FastAPI)                       │
│  ┌────────────────────────────────────────────────────┐ │
│  │          API Layer (Routers)                       │ │
│  │  - interview, session, speech, knowledge           │ │
│  └────────────────────────────────────────────────────┘ │
│                            │                             │
│  ┌────────────────────────────────────────────────────┐ │
│  │        Application Layer (Use Cases)               │ │
│  │  - InterviewUseCases                               │ │
│  └────────────────────────────────────────────────────┘ │
│                            │                             │
│  ┌────────────────────────────────────────────────────┐ │
│  │          Domain Layer (Services)                   │ │
│  │  - InterviewService, SessionStore                  │ │
│  └────────────────────────────────────────────────────┘ │
│                            │                             │
│  ┌────────────────────────────────────────────────────┐ │
│  │       Infrastructure Layer                         │ │
│  │  - LLM Client (DeerFlow/OpenAI)                    │ │
│  │  - Speech Service (Mimo/Xunfei)                    │ │
│  │  - Knowledge Index (BM25)                          │ │
│  │  - SQLite Store                                    │ │
│  └────────────────────────────────────────────────────┘ │
└─────────────────────────────────────────────────────────┘
                            │
                 ┌──────────┼──────────┐
                 ↓          ↓          ↓
            ┌────────┐ ┌────────┐ ┌────────┐
            │  LLM   │ │ Speech │ │SQLite  │
            │Provider│ │Provider│ │  DB    │
            └────────┘ └────────┘ └────────┘
```

---

## 📂 项目结构

```
deerflow2.0-enhanced/
├── backend/                    # Python 后端
│   ├── app/
│   │   └── offerpilot/
│   │       ├── api/           # FastAPI 路由和中间件
│   │       │   ├── routers/   # API 端点
│   │       │   └── middleware/
│   │       ├── application/   # Use Cases
│   │       ├── domain/        # 领域模型和服务
│   │       │   ├── interview/
│   │       │   └── session/
│   │       ├── infrastructure/
│   │       │   ├── knowledge/ # 知识库系统 ✨
│   │       │   ├── speech/    # 语音服务 ✨
│   │       │   ├── llm/       # LLM 集成
│   │       │   └── persistence/
│   │       └── config/        # 配置管理
│   ├── data/                  # SQLite 数据库
│   ├── knowledge/             # 知识库（486 条）✨
│   ├── requirements.txt
│   ├── run_offerpilot.py      # 启动脚本
│   └── test_*.py              # 测试脚本
│
├── web/                       # Next.js 前端
│   ├── src/
│   │   ├── app/              # Pages (App Router)
│   │   ├── components/       # React 组件
│   │   └── lib/              # 工具函数
│   ├── public/
│   ├── package.json
│   └── next.config.js
│
├── knowledge/                 # 知识库（与 backend/knowledge 同步）
├── models.yml                 # 模型配置（前端使用）
├── docs/                      # 文档
│   ├── SPEECH_SERVICE_GUIDE.md
│   └── API.md
└── README.md                  # 本文件
```

---

## 🔄 与 Go 版本对比

| 功能模块 | Go 版本 | Python 版本 | 说明 |
|---------|---------|-------------|------|
| **核心面试流程** | ✅ | ✅ | 100% 对齐 |
| Profile 提取 | ✅ | ✅ | 完全兼容 |
| Question 生成 | ✅ | ✅ | 完全兼容 |
| Answer 评估 | ✅ | ✅ | 完全兼容 |
| Report 生成 | ✅ | ✅ | 完全兼容 |
| **数据持久化** | ✅ | ✅ | 100% 对齐 |
| SQLite 存储 | ✅ | ✅ | 完全兼容 |
| Event 溯源 | ✅ | ✅ | 完全兼容 |
| 幂等性保证 | ✅ | ✅ | 完全兼容 |
| **LLM 集成** | ✅ | ✅ | 100% 对齐 |
| DeerFlow | ✅ | ✅ | 完全兼容 |
| OpenAI | ✅ | ✅ | 完全兼容 |
| Mock 降级 | ✅ | ✅ | 完全兼容 |
| **语音服务** | ⚠️ | ✅ | **Python 更强** |
| Mimo TTS/ASR | ✅ | ✅ | 完全兼容 |
| **Xunfei TTS/ASR** | ❌ | ✅ | **Python 独有** |
| 供应商切换 | ❌ | ✅ | **Python 独有** |
| **知识库系统** | ✅ | ✅ | 100% 对齐 |
| Markdown 解析 | ✅ | ✅ | 完全兼容 |
| BM25 搜索 | ✅ | ✅ | 完全兼容 |
| 中文分词 | ✅ | ✅ | 完全兼容 |
| API 端点 | ✅ | ✅ | 完全兼容 |
| **辅助服务** | ✅ | ✅ | 基本对齐 |
| Resume Matcher | ✅ | ✅ | 完全兼容 |
| Resume Diagnostician | ✅ | ✅ | 完全兼容 |
| Web Crawler | ✅ | ⚠️ | Stub 实现 |

### 总结

- **核心功能**: ✅ 100% 对齐
- **语音服务**: ✅ **Python 更强**（多了 Xunfei）
- **知识库**: ✅ 100% 对齐
- **总体**: Python 版本功能更全，且代码更易维护

---

## 🧪 测试

### 测试 Python 后端

```bash
cd backend

# 测试知识库
python test_knowledge.py

# 测试语音服务
bash test_speech_manual.sh

# 测试 API
curl http://localhost:8081/health
```

### 测试前端

```bash
cd web
npm run test
npm run lint
```

---

## 🐛 故障排查

### 后端启动失败

**问题**: `ModuleNotFoundError`

**解决**:
```bash
cd backend
pip install -r requirements.txt
```

### 前端连接失败

**问题**: 前端无法连接后端

**解决**:
1. 确认后端运行: `curl http://localhost:8081/health`
2. 检查 `web/.env` 中的 `BACKEND_URL=http://localhost:8081`
3. 检查 CORS 配置

### 知识库未加载

**问题**: `knowledgeEntries: 0`

**解决**:
1. 确认 `backend/knowledge/` 目录存在
2. 检查目录权限: `ls -la backend/knowledge/`
3. 查看后端日志中的 "Knowledge base loaded" 消息

### 语音服务不可用

**问题**: `speechConfigured: false`

**解决**:
1. 检查 `backend/.env` 中的语音服务配置
2. 验证 API 凭证是否正确
3. 运行测试: `bash backend/test_speech_manual.sh`
4. 查看后端日志中的 "Speech service initialized" 消息

---

## 📚 文档

- **[技术文档](docs/python-version.md)** - 完整架构和技术细节
- **[部署指南](DEPLOYMENT_GUIDE.md)** - 部署检查清单
- **[功能对比](HONEST_COMPARISON.md)** - 与 Go 版本对比
- **[变更日志](CHANGELOG.md)** - 版本更新记录

更多文档见 [docs/](docs/) 目录。

---

## 🤝 贡献

欢迎贡献！请参考 [CONTRIBUTING.md](CONTRIBUTING.md)

---

## 📄 许可证

MIT License

---

## 📋 版本历史

### v0.4.2 (2024-12-05) - Python Backend Release

**新增**：
- ✅ 完整的 Python/FastAPI 后端实现
- ✅ Xunfei (讯飞) 语音服务支持（ASR + TTS）
- ✅ Event Sourcing 审计日志
- ✅ 自动音频格式转换（浏览器音频 → 16kHz PCM）
- ✅ 增强的中间件栈（认证、日志、安全）
- ✅ 完整的技术文档

**修复**：
- 🔧 Xunfei ASR 缺少 asyncio 导入
- 🔧 API 格式兼容性（原始 body + multipart）
- 🔧 音频格式转换问题

**详情**: 见 [CHANGELOG.md](CHANGELOG.md#042---2024-12-05)

### v0.4.1 (2026-08-29) - Go Version

多模态简历诊断 Agent，结合文本和 PDF 布局分析。

### v0.4.0 (2026-08-29) - Go Version

Harness Agents (web_crawler, resume_matcher)，动态爬虫，语义匹配。

**完整历史**: 见 [CHANGELOG.md](CHANGELOG.md)

---

## 🎯 路线图

### 已完成 ✅
- [x] 核心面试流程（与 Go 版本对齐）
- [x] 数据持久化（Event Sourcing）
- [x] LLM 集成（DeerFlow、OpenAI）
- [x] 语音服务（Mimo + **Xunfei**）
- [x] 知识库系统（486 条，BM25 搜索）
- [x] 辅助服务（Matcher、Diagnostician）
- [x] FastAPI 异步架构
- [x] 完整文档体系

### 计划中
- [ ] Xunfei 语音服务稳定性测试
- [ ] Web Crawler 完整实现
- [ ] 性能优化和缓存策略
- [ ] 多 worker 并发支持
- [ ] 云部署支持（Docker、K8s）
- [ ] 监控和可观测性

---

## 💡 技术栈

### 后端
- **Python 3.10+** - 现代 Python 特性
- **FastAPI** - 高性能异步 Web 框架
- **SQLite** - 轻量级数据库
- **Pydantic** - 数据验证
- **BM25** - 知识库搜索算法

### 前端
- **Next.js 14** - React 框架（App Router）
- **React 18** - UI 库
- **TypeScript** - 类型安全
- **Tailwind CSS** - 样式框架

### 语音服务
- **Mimo** - OpenAI 兼容的语音服务
- **Xunfei (讯飞)** - 中文语音优化

### LLM
- **DeerFlow** - 主要 LLM 供应商
- **OpenAI** - 兼容支持

---

## 📞 支持

如有问题，请：
1. 查看文档目录中的相关指南
2. 搜索现有 Issues
3. 创建新 Issue 并提供详细信息

---

## 🌟 Star History

如果这个项目对你有帮助，请给个 Star ⭐️

---

## 🙏 致谢

- 感谢 Go 版本的原作者
- 感谢所有贡献者
- 感谢 FastAPI 和 Next.js 社区

---

**Built with ❤️ - Python 版本，功能更强大的 OfferPilot**
