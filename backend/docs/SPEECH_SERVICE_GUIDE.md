# OfferPilot 语音服务 - 多供应商支持

## 🎙️ 支持的供应商

OfferPilot 语音服务支持多个供应商，可以像 LLM 一样自由切换：

| 供应商 | ASR (语音识别) | TTS (语音合成) | 状态 |
|--------|---------------|---------------|------|
| **Mimo** | ✅ Whisper | ✅ OpenAI TTS | 默认 |
| **Xunfei (讯飞)** | ✅ 星火语音 | ✅ 星火语音 | ✅ 已实现 |

---

## 🔧 配置

### 方式 1: 使用 Mimo（默认）

在 `.env` 或环境变量中配置：

```bash
# Speech Provider
OFFERPILOT_SPEECH_PROVIDER=mimo

# Mimo Configuration
MIMO_API_KEY=your-mimo-api-key
MIMO_BASE_URL=https://api.mimo.ai
MIMO_ASR_MODEL=whisper-1
MIMO_ASR_LANGUAGE=auto
MIMO_TTS_MODEL=tts-1
MIMO_TTS_VOICE=alloy
```

### 方式 2: 使用 Xunfei (讯飞)

```bash
# Speech Provider
OFFERPILOT_SPEECH_PROVIDER=xunfei

# Xunfei Configuration (从讯飞开放平台获取)
XUNFEI_APP_ID=your-app-id
XUNFEI_API_KEY=your-api-key
XUNFEI_API_SECRET=your-api-secret
XUNFEI_TTS_VOICE=xiaoyan  # 可选: xiaoyan, aisjiuxu, etc.
```

#### 获取讯飞 API 凭证

1. 访问 [讯飞开放平台](https://www.xfyun.cn/)
2. 注册并登录
3. 创建应用
4. 在"我的应用"中获取：
   - `APPID`
   - `APIKey`
   - `APISecret`

---

## 📡 API 端点

### 1. 语音识别 (ASR)

**POST /api/transcribe**

```bash
# 使用 Mimo
curl -X POST http://localhost:8081/api/transcribe \
  -F "file=@audio.wav" \
  -F "language=zh"

# 使用 Xunfei（配置切换后）
curl -X POST http://localhost:8081/api/transcribe \
  -F "file=@audio.wav" \
  -F "language=zh"

# 响应
{
  "text": "这是识别出的文字内容"
}
```

**参数**:
- `file`: 音频文件（WAV, MP3, etc.）
- `language`: 语言代码（`zh`, `en`, `auto`）

### 2. 语音合成 (TTS)

**POST /api/tts**

```bash
# 使用 Mimo
curl -X POST http://localhost:8081/api/tts \
  -H "Content-Type: application/json" \
  -d '{
    "input": "你好，这是测试文本",
    "voice": "alloy"
  }' \
  --output audio.mp3

# 使用 Xunfei（配置切换后）
curl -X POST http://localhost:8081/api/tts \
  -H "Content-Type: application/json" \
  -d '{
    "input": "你好，这是测试文本",
    "voice": "xiaoyan",
    "speed": 50,
    "volume": 50,
    "pitch": 50
  }' \
  --output audio.wav
```

**请求参数**:
- `input`: 要合成的文本
- `voice`: 音色名称
  - Mimo: `alloy`, `echo`, `fable`, `onyx`, `nova`, `shimmer`
  - Xunfei: `xiaoyan`, `aisjiuxu`, `aisjinger`, `aisxping`, etc.
- `speed`: 语速（0-100，仅 Xunfei）
- `volume`: 音量（0-100，仅 Xunfei）
- `pitch`: 音调（0-100，仅 Xunfei）

**响应**:
- Mimo: `audio/mpeg` (MP3)
- Xunfei: `audio/wav` (WAV PCM)

### 3. 查询供应商信息

**GET /api/speech/providers**

```bash
curl http://localhost:8081/api/speech/providers
```

```json
{
  "current": "mimo",
  "providers": {
    "mimo": {
      "available": true,
      "asr": true,
      "tts": true,
      "models": {
        "asr": "whisper-1",
        "tts": "tts-1"
      }
    },
    "xunfei": {
      "available": false,
      "asr": true,
      "tts": true,
      "voices": ["xiaoyan", "aisjiuxu", "aisjinger", "aisxping"]
    }
  }
}
```

---

## 🔄 切换供应商

### 在运行时切换

**方式 1: 修改环境变量并重启**

```bash
# 切换到 Xunfei
export OFFERPILOT_SPEECH_PROVIDER=xunfei
export XUNFEI_APP_ID=your-app-id
export XUNFEI_API_KEY=your-api-key
export XUNFEI_API_SECRET=your-api-secret

# 重启服务
python run_offerpilot.py
```

**方式 2: 修改 `.env` 文件并重启**

```bash
# 编辑 .env
vim .env

# 修改
OFFERPILOT_SPEECH_PROVIDER=xunfei

# 重启
python run_offerpilot.py
```

### 在 Docker 中切换

```yaml
# docker-compose.yml
services:
  offerpilot-python:
    environment:
      # 切换到 Xunfei
      - OFFERPILOT_SPEECH_PROVIDER=xunfei
      - XUNFEI_APP_ID=your-app-id
      - XUNFEI_API_KEY=your-api-key
      - XUNFEI_API_SECRET=your-api-secret
```

```bash
docker-compose restart offerpilot-python
```

---

## 🎯 使用场景

### 场景 1: 完整面试流程（带语音）

```python
import asyncio
import httpx

async def interview_with_voice():
    base_url = "http://localhost:8081"
    
    # 1. 用户语音提问 → 转文字
    with open("user_question.wav", "rb") as f:
        files = {"file": f}
        data = {"language": "zh"}
        response = await httpx.post(f"{base_url}/api/transcribe", files=files, data=data)
        user_text = response.json()["text"]
    
    # 2. 文字回答 → 语音
    response = await httpx.post(
        f"{base_url}/api/tts",
        json={"input": "这是面试问题的回答", "voice": "xiaoyan"}
    )
    
    with open("answer.wav", "wb") as f:
        f.write(response.content)
```

### 场景 2: 批量转写

```bash
# 批量转写音频文件
for file in audio/*.wav; do
  curl -X POST http://localhost:8081/api/transcribe \
    -F "file=@$file" \
    -F "language=zh" \
    > "${file%.wav}.txt"
done
```

### 场景 3: 实时语音对话

```python
# 实时 ASR → 处理 → TTS
async def voice_chat_loop():
    while True:
        # 录音
        audio_data = await record_audio()
        
        # ASR
        text = await transcribe(audio_data)
        
        # 处理
        response = await process_text(text)
        
        # TTS
        audio = await synthesize(response)
        
        # 播放
        await play_audio(audio)
```

---

## 🔧 高级配置

### Xunfei 音色列表

| 音色 | 名称 | 特点 |
|------|------|------|
| `xiaoyan` | 小燕 | 标准女声 |
| `aisjiuxu` | 许久 | 男声 |
| `aisjinger` | 京儿 | 女声（儿化音）|
| `aisxping` | 小萍 | 温柔女声 |
| `xiaofeng` | 小峰 | 男声 |
| `yefang` | 夜芳 | 女声 |

### Mimo 音色列表

| 音色 | 特点 |
|------|------|
| `alloy` | 中性 |
| `echo` | 男声 |
| `fable` | 英式男声 |
| `onyx` | 男声 |
| `nova` | 女声 |
| `shimmer` | 女声 |

---

## 📊 性能对比

| 指标 | Mimo | Xunfei |
|------|------|--------|
| **ASR 延迟** | ~1-2s | ~1-3s |
| **TTS 延迟** | ~1-2s | ~2-3s |
| **支持格式** | 多种 | PCM/WAV |
| **音质** | 高 | 高 |
| **中文识别** | 好 | 优秀 |
| **价格** | 按量付费 | 按量付费 |

---

## 🐛 故障排查

### Xunfei 认证失败

```
Error: "authentication failed"
```

**解决**:
1. 检查 `XUNFEI_APP_ID`, `XUNFEI_API_KEY`, `XUNFEI_API_SECRET` 是否正确
2. 确认讯飞应用已开通"语音听写"和"语音合成"服务
3. 检查 IP 白名单（如果配置了）

### 音频格式不支持

```
Error: "audio format not supported"
```

**解决**:
- Mimo: 支持 WAV, MP3, M4A 等多种格式
- Xunfei: 推荐使用 PCM 16kHz 单声道

转换格式:
```bash
# 使用 ffmpeg 转换
ffmpeg -i input.mp3 -ar 16000 -ac 1 -f wav output.wav
```

### 超时

```
Error: "timeout"
```

**解决**:
1. 检查网络连接
2. 增加超时时间
3. 减小音频文件大小

---

## 🎉 总结

OfferPilot 现在支持：

✅ **多供应商语音服务**  
✅ **统一 API 接口**  
✅ **一键切换供应商**  
✅ **完整的 ASR + TTS 功能**  
✅ **与面试流程集成**

**配置示例**:

```bash
# .env
OFFERPILOT_SPEECH_PROVIDER=xunfei  # 或 mimo
XUNFEI_APP_ID=your-app-id
XUNFEI_API_KEY=your-api-key
XUNFEI_API_SECRET=your-api-secret
```

**使用示例**:

```bash
# ASR
curl -F "file=@audio.wav" http://localhost:8081/api/transcribe

# TTS
curl -d '{"input":"你好"}' http://localhost:8081/api/tts > audio.wav
```

像 LLM 一样，语音服务现在也支持灵活切换！🎙️
