<div align="center">

![OfferPilot 产品界面](./assets/offerpilot-banner.jpg)

> 🧩 **求职投递搭档：[OfferPilot-plugin](https://github.com/zlr930/OfferPilot-plugin)**
>
> 自动填写简历与网申表单，减少重复录入。OfferPilot 帮你准备面试，配套插件帮你更轻松地完成投递。

### ✨ 为什么选择 OfferPilot？

- **证据驱动**：同时读取 JD 与简历，围绕真实经历生成问题、追问与评分。
- **完整闭环**：覆盖文本诊断、语音回答、自适应模拟面试和 Markdown / PDF 报告。
- **可审计 Agent**：展示安全的执行轨迹与决策摘要，不暴露私有思维链和敏感材料。
- **Python 后端**：FastAPI + asyncio 架构，支持 Mimo + **Xunfei (讯飞)** 语音服务。

**这是 Python/FastAPI 实现版本**。推荐使用 server-backed 部署：Next.js Web 通过受保护的 Python API 调用 LLM / ASR / TTS provider。

[Go/TypeScript 版本](https://github.com/zlr930/OfferPilot) | [功能对比](HONEST_COMPARISON.md)

</div>

---

## 🚀 快速开始

### 安装依赖

```bash
# Python 后端
cd backend
pip install -r requirements.txt

# Web 前端
cd web
npm install
```

### 配置环境变量

```bash
# 后端配置
cd backend
cp ../.env.example .env
# 编辑 .env，配置 LLM 和语音服务 API Keys
```

### 启动服务

```bash
# 启动后端（会自动创建数据库）
cd backend
python run_offerpilot.py
# 后端运行在 http://localhost:8081

# 启动前端
cd web
npm run dev
# 前端运行在 http://localhost:3000
```

访问 **http://localhost:3000** 开始使用。

---

## 🧪 质量评测

运行离线 Eval Harness（无需 LLM，确定性质量门禁）：

```bash
cd backend
python -m evals --pretty
```

评测系统验证：
- ✅ 题目重复率
- ✅ 证据有效性
- ✅ 覆盖率（模式、职级、组合）
- ✅ 模式一致性
- ✅ 隐私泄漏检测

详见 [docs/eval-harness.md](docs/eval-harness.md)

---

## 🎯 Python 版本特性

### 核心功能（与 Go 版本对齐）

- ✅ 证据加权的 JD 匹配
- ✅ 多模态简历诊断
- ✅ 自适应模拟面试
- ✅ 录音回答诊断
- ✅ 知识库检索（486 条）
- ✅ Markdown/PDF 报告导出

### Python 版本增强

- 🆕 **Xunfei (讯飞) 语音服务** - 中文识别更准确
- 🆕 **Event Sourcing** - 完整的操作审计日志
- 🆕 **自动音频转换** - 支持各种浏览器录音格式

### 技术栈

- **后端**: Python 3.10+ / FastAPI / SQLite
- **前端**: Next.js 14 / React / TypeScript
- **语音**: Mimo (OpenAI 兼容) + Xunfei (讯飞)
- **LLM**: DeerFlow / OpenAI API

---

## 📚 文档

- [技术文档](docs/python-version.md) - 完整架构和 API
- [部署指南](DEPLOYMENT_GUIDE.md) - 生产环境部署
- [功能对比](HONEST_COMPARISON.md) - 与 Go 版本对比
- [变更日志](CHANGELOG.md) - 版本更新记录

---

## 🔧 配置说明

### 语音服务配置

**使用 Mimo（推荐）**:
```bash
# .env
OFFERPILOT_SPEECH_PROVIDER=mimo
MIMO_API_KEY=your_key
MIMO_BASE_URL=https://api.xiaomimimo.com/v1
```

**使用 Xunfei（中文优化）**:
```bash
# .env
OFFERPILOT_SPEECH_PROVIDER=xunfei
XUNFEI_APP_ID=your_app_id
XUNFEI_API_KEY=your_key
XUNFEI_API_SECRET=your_secret
```

### LLM 配置

```bash
# DeerFlow
OFFERPILOT_MODEL_PROVIDER=deerflow
DEERFLOW_API_KEY=your_key
DEERFLOW_BASE_URL=https://api.deerflow.cn

# OpenAI
OFFERPILOT_MODEL_PROVIDER=openai
OPENAI_API_KEY=your_key
```

---

## 🎬 Demo

Demo 截图和示例与 Go 版本相同，见 [assets/](assets/) 目录。

- [证据加权的 JD 匹配](assets/jd-match-semantic-analysis.png)
- [多模态简历诊断](assets/resume-multimodal-diagnosis.png)
- [录音回答诊断](assets/demo1.png)
- [可审计处理轨迹](assets/cot.png)
- [模拟面试执行轨迹](assets/mock-interview-agent-trace.png)
- [证据化回答反馈](assets/mock-interview-evidence-feedback.png)
- [Markdown 诊断报告](assets/demo2.png) | [示例](assets/demo.md)

---

## 📋 版本历史

### v0.4.2 (2024-12-05) - Python Backend Release

**新增**:
- Python/FastAPI 后端完整实现
- Xunfei (讯飞) 语音服务支持
- Event Sourcing 审计日志
- 自动音频格式转换

**核心功能**: 与 Go v0.4.1 版本对齐（90%+）

[查看完整更新记录](CHANGELOG.md)

### Go 版本历史

- **v0.4.1** - 多模态简历诊断
- **v0.4.0** - 语义匹配与动态职位抓取
- **v0.3.x** - 连续诊断、题库升级、复盘导出

[查看 Go 版本 CHANGELOG](CHANGELOG.md)

---

## 🤝 贡献

欢迎贡献代码、报告问题或提出建议！

查看 [CONTRIBUTING.md](CONTRIBUTING.md) 了解贡献指南。

---

## 📄 许可证

MIT License - 查看 [LICENSE](LICENSE) 文件。

---

## 🙏 致谢

Python 版本基于 [Go/TypeScript 原始版本](https://github.com/zlr930/OfferPilot) 重构实现。

感谢原始作者和贡献者，以及 486 条专业知识库的整理。

---

<div align="center">

**OfferPilot Python Backend v0.4.2**

让每一次 AI / LLM 工程面试，都有证据、有反馈、有进步。

</div>
