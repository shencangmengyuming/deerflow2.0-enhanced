# 讯飞语音服务配置说明

## ❓ 为什么前端只显示部分配置？

前端的配置界面基于 `models.yml` 的固定格式，只支持以下字段：
- `env_key` (API Key)
- `base_url_env_key` (Base URL)
- `model_env_key` (Model)
- `voice_env_key` (Voice)

**讯飞需要 3 个凭证**:
- `XUNFEI_APP_ID`
- `XUNFEI_API_KEY`
- `XUNFEI_API_SECRET`

但前端配置界面只显示了 `XUNFEI_API_KEY` 和 `XUNFEI_TTS_VOICE`。

---

## ✅ 推荐配置方式（前后端分离）

### 架构说明

```
前端配置界面
    ↓ (选择 Xunfei TTS)
前端 BFF 层 (Next.js)
    ↓ (调用 /api/tts)
Python 后端
    ↓ (使用完整凭证: APP_ID + API_KEY + API_SECRET)
讯飞 API
```

### 配置步骤

#### 1. Python 后端配置（完整凭证）

编辑: `/home/lsx/workplace/Interview-Projects/deerflow2.0-enhanced/backend/.env`

```bash
# 语音服务供应商
OFFERPILOT_SPEECH_PROVIDER=xunfei

# 讯飞完整凭证（三个都需要）
XUNFEI_APP_ID=你的-app-id
XUNFEI_API_KEY=你的-api-key
XUNFEI_API_SECRET=你的-api-secret
XUNFEI_TTS_VOICE=xiaoyan
```

#### 2. Go 前端配置（显示用）

编辑: `/home/lsx/workplace/Interview-Projects/OfferPilot/.env`

```bash
# 这些只是用于前端配置界面显示
# 实际调用会通过 Python 后端
XUNFEI_API_KEY=你的-api-key
XUNFEI_TTS_VOICE=xiaoyan

# 注意: APP_ID 和 API_SECRET 在后端配置
```

#### 3. 重启 Python 后端

```bash
kill $(cat /tmp/offerpilot-python.pid)
cd /home/lsx/workplace/Interview-Projects/deerflow2.0-enhanced/backend
python run_offerpilot.py > /tmp/offerpilot-python.log 2>&1 &
echo $! > /tmp/offerpilot-python.pid

# 确认讯飞已启用
tail -f /tmp/offerpilot-python.log
# 应该看到: Speech service initialized: Xunfei (iFlytek)
```

#### 4. 在前端选择讯飞

1. 访问 http://localhost:3003
2. 点击右上角设置图标
3. 进入"模型配置"
4. 在"TTS 语音合成"标签页选择 "Xunfei TTS"
5. 只需要填写 `XUNFEI_API_KEY`（其他凭证已在后端配置）
6. 保存

---

## 🔄 工作流程

### 用户视角

```
用户在前端选择 "Xunfei TTS"
    ↓
用户输入文本 "你好"
    ↓
前端调用 Next.js BFF: POST /api/tts
    ↓
Next.js 转发到 Python 后端: POST http://localhost:8081/api/tts
    ↓
Python 后端使用完整的三个凭证调用讯飞
    ↓
返回音频给用户
```

### 技术细节

**前端代码** (`web/src/app/api/tts/route.ts`):
```typescript
const BACKEND_URL = process.env.BACKEND_URL ?? 'http://localhost:8081';

export async function POST(req: Request) {
  const body = await req.json();
  
  // 转发到 Python 后端
  const backendRes = await fetch(`${BACKEND_URL}/api/tts`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  
  return new Response(backendRes.body);
}
```

**Python 后端** (`backend/api/routers/speech.py`):
```python
@router.post("/tts")
async def text_to_speech(request: dict):
    # 使用完整的讯飞凭证
    service = request.app.state.speech_service  # XunfeiSpeechService
    audio = await service.synthesize(text, voice)
    return Response(content=audio, media_type="audio/wav")
```

---

## 📋 配置检查清单

### Python 后端

```bash
# 1. 检查配置
cd /home/lsx/workplace/Interview-Projects/deerflow2.0-enhanced/backend
grep XUNFEI .env

# 应该看到:
# OFFERPILOT_SPEECH_PROVIDER=xunfei
# XUNFEI_APP_ID=...
# XUNFEI_API_KEY=...
# XUNFEI_API_SECRET=...
# XUNFEI_TTS_VOICE=xiaoyan

# 2. 验证后端状态
curl http://localhost:8081/api/speech/providers | jq '.providers.xunfei.available'
# 应该返回: true
```

### Go 前端

```bash
# 1. 检查配置
cd /home/lsx/workplace/Interview-Projects/OfferPilot
grep XUNFEI .env

# 应该看到:
# XUNFEI_API_KEY=...
# XUNFEI_TTS_VOICE=...

# 2. 检查 models.yml
grep -A 5 "Xunfei TTS" models.yml

# 应该看到 Xunfei TTS 配置
```

---

## 🧪 测试

### 1. 后端直接测试

```bash
# TTS
curl -X POST http://localhost:8081/api/tts \
  -H "Content-Type: application/json" \
  -d '{"input":"你好，这是讯飞测试","voice":"xiaoyan"}' \
  --output test_xunfei.wav

# 检查音频文件
file test_xunfei.wav
# 应该显示: RIFF (little-endian) data, WAVE audio

# ASR
curl -X POST http://localhost:8081/api/transcribe \
  -F "file=@test_xunfei.wav" \
  -F "language=zh"

# 应该返回: {"text":"你好，这是讯飞测试"}
```

### 2. 前端测试

1. 访问 http://localhost:3003
2. 在配置界面选择 "Xunfei TTS"
3. 开始模拟面试
4. 选择语音模式
5. 听到的语音应该是讯飞合成的

---

## 💡 为什么这样设计？

### 安全性

- `APP_ID` 和 `API_SECRET` 不暴露到前端
- 只有后端才有完整凭证
- 前端只负责选择和展示

### 灵活性

- 前端可以切换不同供应商（Mimo/OpenAI/Xunfei）
- 后端统一处理所有供应商的认证逻辑
- 添加新供应商只需修改后端

### 兼容性

- 不需要修改前端配置界面代码
- 利用现有的 `models.yml` 格式
- 保持前后端分离

---

## ❓ 常见问题

### Q1: 为什么不能在前端配置 APP_ID 和 API_SECRET?

**A**: 前端配置界面的格式是固定的，只支持有限的字段。如果要支持更多字段，需要修改前端代码，工作量较大。

**推荐方案**: 在后端配置完整凭证，前端只负责选择。

### Q2: 我配置了 XUNFEI_API_KEY，但还是不工作？

**A**: 检查以下几点：
1. 后端的 `.env` 中是否配置了 `XUNFEI_APP_ID` 和 `XUNFEI_API_SECRET`
2. 后端是否已重启
3. 查看后端日志：`tail -f /tmp/offerpilot-python.log`

### Q3: 如何验证讯飞配置是否正确？

**A**: 
```bash
# 查询供应商状态
curl http://localhost:8081/api/speech/providers | jq '.providers.xunfei.available'

# 如果返回 true，说明配置正确
# 如果返回 false，检查后端 .env 文件
```

---

## 📝 总结

**配置位置**:
- **Python 后端** (`.env`): 完整的三个凭证 ✅
- **Go 前端** (`.env`): 只需 `XUNFEI_API_KEY`（显示用）

**工作原理**:
- 前端选择供应商 → 调用后端 API → 后端使用完整凭证

**测试方法**:
- 直接测试后端 API
- 在前端选择讯飞并使用

🎙️ **现在你可以在前端选择讯飞，后端会自动使用完整的凭证调用！**
