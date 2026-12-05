# OfferPilot Python Backend - 未完成功能清单

**当前完成度**: 80%  
**核心功能**: ✅ 100% 完成  
**次要功能**: ⚠️ 部分未实现

---

## 🔴 高优先级（影响生产使用）

### 1. NDJSON 流式响应 ⚠️ 未实现

**Go 实现**: `POST /api/interview/stream`

**功能说明**:
- 实时推送执行过程（trace events）
- NDJSON 格式：每行一个 JSON 对象
- 类型：`{"type": "trace", "trace": {...}}` 和 `{"type": "result", ...}`

**影响**:
- 前端无法显示实时进度
- 用户体验下降（看不到 LLM 思考过程）

**工作量**: 2-3 小时

**实现位置**: `api/routers/interview.py`

```python
@router.post("/interview/stream")
async def handle_interview_stream(request: Request):
    async def generate():
        # Emit trace events
        yield json.dumps({"type": "trace", "trace": {...}}) + "\n"
        
        # Execute and emit result
        result = await execute_with_traces(...)
        yield json.dumps({"type": "result", "status": 200, "data": result}) + "\n"
    
    return StreamingResponse(
        generate(),
        media_type="application/x-ndjson",
        headers={"X-Accel-Buffering": "no"},
    )
```

---

## 🟡 中优先级（增强功能）

### 2. Session 管理 ⚠️ 未实现

**Go 实现**: 
- `POST /api/session` - 创建会话
- In-memory session store
- Chat history memory（40条记录）

**功能说明**:
- 管理用户会话
- 存储聊天历史
- 支持 `/api/chat` 端点

**影响**:
- 无法使用聊天功能
- 每次请求需要客户端传 sessionId

**工作量**: 1-2 小时

**实现位置**: 
- `domain/session/store.py`
- `domain/session/memory.py`
- `api/routers/session.py`

---

### 3. 语音服务 ⚠️ 未实现

**Go 实现**:
- `POST /api/transcribe` - 语音转文字（Mimo/Whisper）
- `POST /api/tts` - 文字转语音

**功能说明**:
- 音频上传识别
- 文字语音合成
- 支持多种语音格式

**影响**:
- 无法支持语音面试
- 用户只能文字输入

**工作量**: 2-3 小时

**实现位置**:
- `infrastructure/speech/mimo_client.py`
- `infrastructure/speech/tts_client.py`
- `api/routers/speech.py`

---

### 4. Web Crawler ⚠️ 未实现

**Go 实现**: 
- `POST /api/crawl` - 爬取网页内容
- `POST /api/v1/crawl`

**功能说明**:
- 从 URL 提取内容
- 转换为 Markdown
- 用于知识库补充

**影响**:
- 无法从 URL 导入 JD
- 无法爬取技术文档作为知识库

**工作量**: 2-3 小时

**实现位置**:
- `infrastructure/crawler/web_extractor.py`
- `api/routers/crawler.py`

---

### 5. Resume Matcher ⚠️ 未实现

**Go 实现**: 
- `POST /api/match` - JD + Resume 匹配度评分
- `POST /api/v1/match`

**功能说明**:
- 计算简历与 JD 匹配度
- 给出匹配理由
- 结构化输出

**影响**:
- 无法快速筛选简历
- 缺少辅助功能

**工作量**: 1-2 小时

**实现位置**:
- `infrastructure/agents/matcher_agent.py`
- `api/routers/match.py`

---

### 6. Resume Diagnostician ⚠️ 未实现

**Go 实现**: 
- `POST /api/resume/diagnose` - 简历诊断和建议
- `POST /api/v1/resume/diagnose`

**功能说明**:
- 分析简历质量
- 给出改进建议
- 结构化反馈

**影响**:
- 无法提供简历优化建议
- 缺少辅助功能

**工作量**: 1-2 小时

**实现位置**:
- `infrastructure/agents/diagnostician_agent.py`
- `api/routers/diagnostician.py`

---

## 🟢 低优先级（高级功能）

### 7. Event Sourcing 完整实现 ⚠️ 部分实现

**Go 实现**:
- `interview_session_events` 表存储所有事件
- 事件类型：`answer_committed` 等
- 支持事件回放和审计

**当前状态**:
- ✅ 表结构已创建
- ⚠️ 未写入事件
- ⚠️ 未实现事件查询

**功能说明**:
- 完整的事件日志
- 支持审计追踪
- 可重放历史状态

**影响**:
- 缺少审计日志
- 无法追溯历史操作
- 调试困难

**工作量**: 3-4 小时

**实现位置**:
- `infrastructure/persistence/events.py`
- `api/routers/interview.py` (GET /api/v1/interviews/{id}/events)

---

### 8. Checkpoint/Resume 机制 ⚠️ 未实现

**Go 实现**:
- `interview_checkpoints` 表
- `interview_model_invocations` 表
- LLM 调用失败可从 checkpoint 恢复

**功能说明**:
- 保存中间状态
- LLM 调用失败恢复
- 避免重复调用昂贵的 LLM

**影响**:
- LLM 调用失败需要完全重新执行
- 增加成本和延迟
- 用户体验不佳

**工作量**: 4-6 小时

**实现位置**:
- `infrastructure/persistence/checkpoints.py`
- `infrastructure/persistence/invocations.py`
- `domain/interview/service.py` (wrap LLM calls)

---

### 9. Lease 管理 ⚠️ 未实现

**Go 实现**:
- `interview_run_leases` 表
- 分布式锁机制
- 防止并发 recovery

**功能说明**:
- 分布式环境下的互斥
- Recovery run 锁定
- Lease 过期自动释放

**影响**:
- 单机部署无影响
- 多实例部署可能冲突

**工作量**: 2-3 小时

**实现位置**:
- `infrastructure/persistence/leases.py`

---

### 10. Outbox 模式 ⚠️ 未实现

**Go 实现**:
- `interview_outbox` 表
- 异步事件发布
- 重试机制

**功能说明**:
- 可靠的事件发布
- 支持重试和幂等
- 解耦事件生产和消费

**影响**:
- 事件发布不可靠
- 无异步通知能力

**工作量**: 3-4 小时

**实现位置**:
- `infrastructure/persistence/outbox.py`
- 后台 worker 进程

---

### 11. Chat 端点 ⚠️ 部分实现

**Go 实现**: `POST /api/chat`

**当前状态**:
- ✅ Router 已定义
- ⚠️ 依赖 Session Management（未实现）

**功能说明**:
- SSE 流式聊天
- 支持上下文记忆
- 多轮对话

**影响**:
- 无法使用聊天功能
- 只能用结构化面试接口

**工作量**: 1-2 小时（依赖 Session Management）

---

### 12. 认证中间件 ⚠️ 未启用

**Go 实现**: Bearer Token 认证

**当前状态**:
- ✅ 配置已定义 (`OFFERPILOT_API_KEY`)
- ✅ 中间件代码已写
- ⚠️ 默认未启用 (`OFFERPILOT_REQUIRE_AUTH=False`)

**功能说明**:
- API Key 验证
- Bearer Token 认证
- 防止未授权访问

**影响**:
- 当前无认证保护
- 仅适合内网或开发环境

**工作量**: 10 分钟（配置启用）

---

### 13. Interview Snapshot/Review 端点 ⚠️ 未实现

**Go 实现**:
- `GET /api/v1/interviews/{id}` - 获取快照
- `GET /api/v1/interviews/{id}/review` - 获取 review 数据

**功能说明**:
- 查询已完成的面试
- 获取详细报告
- 支持历史回顾

**影响**:
- 无法查询历史面试
- 只能在面试过程中看数据

**工作量**: 1 小时

---

## 📊 功能完整度矩阵

| 功能模块 | 优先级 | 状态 | 工作量 | 是否阻塞生产 |
|---------|--------|------|--------|------------|
| **核心面试流程** | 🔴 | ✅ 100% | - | - |
| **LLM 集成** | 🔴 | ✅ 100% | - | - |
| **幂等性** | 🔴 | ✅ 100% | - | - |
| **并发控制** | 🔴 | ✅ 100% | - | - |
| NDJSON 流式 | 🔴 | ⚠️ 0% | 2-3h | ✅ 是 |
| Session 管理 | 🟡 | ⚠️ 0% | 1-2h | ⚠️ 部分 |
| 语音服务 | 🟡 | ⚠️ 0% | 2-3h | ❌ 否 |
| Web Crawler | 🟡 | ⚠️ 0% | 2-3h | ❌ 否 |
| Resume Matcher | 🟡 | ⚠️ 0% | 1-2h | ❌ 否 |
| Resume Diagnostician | 🟡 | ⚠️ 0% | 1-2h | ❌ 否 |
| Chat 端点 | 🟡 | ⚠️ 50% | 1-2h | ❌ 否 |
| Event Sourcing | 🟢 | ⚠️ 30% | 3-4h | ❌ 否 |
| Checkpoint/Resume | 🟢 | ⚠️ 0% | 4-6h | ❌ 否 |
| Lease 管理 | 🟢 | ⚠️ 0% | 2-3h | ❌ 否 |
| Outbox 模式 | 🟢 | ⚠️ 0% | 3-4h | ❌ 否 |
| Snapshot/Review 端点 | 🟢 | ⚠️ 0% | 1h | ❌ 否 |
| 认证中间件 | 🟢 | ⚠️ 90% | 10min | ❌ 否 |

---

## 🎯 建议的实现顺序

### 如果要达到 90% 功能完整（1-2天）

1. **NDJSON 流式响应**（2-3h）⭐ 重要
2. **Session 管理**（1-2h）
3. **Chat 端点**（1h）
4. **语音服务**（2-3h）
5. **Snapshot/Review 端点**（1h）
6. **启用认证**（10min）

### 如果要达到 100% 功能完整（3-4天）

以上 + 

7. **Web Crawler**（2-3h）
8. **Resume Matcher/Diagnostician**（2-3h）
9. **Event Sourcing 完整实现**（3-4h）
10. **Checkpoint/Resume**（4-6h）
11. **Lease + Outbox**（5-7h）

---

## 💡 当前状态评估

### ✅ 可以直接投入生产的场景

1. **纯文字面试**
   - ✅ Start → Answer → Report 完整流程
   - ✅ LLM 实时生成问题和评估
   - ✅ 幂等性保证
   - ✅ 并发安全

2. **内网环境**
   - ✅ 无需认证
   - ✅ 无需流式响应（前端轮询）

### ⚠️ 需要补充的场景

1. **生产环境（公网）**
   - ⚠️ 需要启用认证
   - ⚠️ 需要 NDJSON 流式（更好的用户体验）

2. **语音面试**
   - ⚠️ 需要语音服务

3. **完整功能**
   - ⚠️ 需要 Session/Chat
   - ⚠️ 需要辅助服务（Crawler, Matcher, Diagnostician）

---

## 🚀 快速上线方案

### 方案 1: 最小可行（当前状态）

**时间**: 0 小时  
**功能**: 核心面试流程  
**限制**: 
- 仅文字输入
- 无实时进度
- 内网使用

### 方案 2: 生产就绪（+半天）

**时间**: 4-5 小时  
**新增功能**:
1. NDJSON 流式响应
2. 启用认证
3. Session 管理

**可用场景**: 生产环境文字面试

### 方案 3: 功能完整（+2天）

**时间**: 1-2 天  
**新增功能**: 
- 以上 +
- 语音服务
- Chat 端点
- Snapshot/Review
- 辅助服务

**可用场景**: 完整替代 Go 版本

---

## 📝 总结

**当前状态**: 
- ✅ 核心功能 100% 完成
- ✅ 生产可用（有限场景）
- ⚠️ 整体功能 80% 完成

**阻塞生产的功能**: 
- 🔴 NDJSON 流式响应（如果前端依赖）

**建议**: 
- 立即可用：内网文字面试
- 半天补充：生产环境部署（+认证+流式）
- 2天补充：完整功能替代 Go

需要我继续实现哪些功能？
