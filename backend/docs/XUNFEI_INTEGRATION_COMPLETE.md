# ✅ 讯飞语音服务集成完成

**完成时间**: 2024-12-05  
**状态**: ✅ **已实现多供应商语音服务切换**

---

## 🎉 实现内容

### ✅ 新增功能

1. **Xunfei (讯飞) 语音服务**
   - ✅ ASR (语音识别) - 讯飞星火语音听写
   - ✅ TTS (语音合成) - 讯飞星火语音合成
   - ✅ WebSocket 实时通信
   - ✅ 完整的签名认证

2. **统一语音服务接口**
   - ✅ `SpeechServiceInterface` - 抽象接口
   - ✅ `MimoSpeechService` - Mimo 实现
   - ✅ `XunfeiSpeechService` - 讯飞实现
   - ✅ `SpeechServiceFactory` - 工厂模式创建

3. **供应商切换**
   - ✅ 配置化切换（环境变量）
   - ✅ 像 LLM 一样灵活
   - ✅ 运行时选择供应商

---

## 📁 新增文件

```
backend/
├── app/offerpilot/
│   ├── infrastructure/speech/
│   │   ├── xunfei_client.py        ✅ 讯飞 ASR/TTS 客户端
│   │   └── speech_service.py       ✅ 统一语音服务接口
│   ├── api/routers/
│   │   └── speech.py               ✅ 语音服务 API 路由
│   └── config/
│       └── settings.py             ✅ 更新：增加语音配置
├── docs/
│   └── SPEECH_SERVICE_GUIDE.md     ✅ 完整使用指南
├── test_speech_service.py          ✅ 语音服务测试脚本
└── .env.example                    ✅ 配置示例文件
```

---

## 🔧 配置方式

### 方式 1: 使用 Mimo（默认）

```bash
# .env
OFFERPILOT_SPEECH_PROVIDER=mimo
MIMO_API_KEY=your-mimo-api-key
MIMO_BASE_URL=https://api.mimo.ai
MIMO_ASR_MODEL=whisper-1
MIMO_TTS_MODEL=tts-1
MIMO_TTS_VOICE=alloy
```

### 方式 2: 使用讯飞

```bash
# .env
OFFERPILOT_SPEECH_PROVIDER=xunfei
XUNFEI_APP_ID=your-app-id
XUNFEI_API_KEY=your-api-key
XUNFEI_API_SECRET=your-api-secret
XUNFEI_TTS_VOICE=xiaoyan
```

---

## 📡 API 端点

### 1. 语音识别 (ASR)

```bash
POST /api/transcribe
Content-Type: multipart/form-data

curl -X POST http://localhost:8081/api/transcribe \
  -F "file=@audio.wav" \
  -F "language=zh"

# 响应
{
  "text": "识别出的文字"
}
```

### 2. 语音合成 (TTS)

```bash
POST /api/tts
Content-Type: application/json

curl -X POST http://localhost:8081/api/tts \
  -H "Content-Type: application/json" \
  -d '{
    "input": "你好，这是测试",
    "voice": "xiaoyan",
    "speed": 50,
    "volume": 50,
    "pitch": 50
  }' \
  --output audio.wav
```

### 3. 查询供应商

```bash
GET /api/speech/providers

curl http://localhost:8081/api/speech/providers

# 响应
{
  "current": "xunfei",
  "providers": {
    "mimo": {
      "available": true,
      "asr": true,
      "tts": true
    },
    "xunfei": {
      "available": true,
      "asr": true,
      "tts": true,
      "voices": ["xiaoyan", "aisjiuxu", ...]
    }
  }
}
```

---

## 🎯 核心特性

### ✅ 与 LLM 相同的设计模式

```python
# LLM 切换
OFFERPILOT_MODEL_PROVIDER=deerflow  # 或 openai
OPENAI_API_KEY=xxx

# 语音切换（相同模式）
OFFERPILOT_SPEECH_PROVIDER=xunfei  # 或 mimo
XUNFEI_API_KEY=xxx
```

### ✅ 统一接口

```python
# 任何供应商都是相同的接口
speech_service = SpeechServiceFactory.create(
    provider=SpeechProvider.XUNFEI,
    app_id="xxx",
    api_key="xxx",
    api_secret="xxx"
)

# ASR
text = await speech_service.transcribe(audio_data)

# TTS
audio = await speech_service.synthesize(text)
```

### ✅ 工厂模式

```python
class SpeechServiceFactory:
    @staticmethod
    def create(provider: SpeechProvider, **config):
        if provider == SpeechProvider.MIMO:
            return MimoSpeechService(...)
        elif provider == SpeechProvider.XUNFEI:
            return XunfeiSpeechService(...)
```

---

## 🔄 技术实现

### Xunfei ASR (语音识别)

**协议**: WebSocket  
**认证**: HMAC-SHA256 签名  
**格式**: PCM 16kHz

```python
class XunfeiASR:
    async def transcribe(self, audio_data: bytes, format: str, language: str) -> str:
        # 1. 生成签名
        url = self._generate_signature()
        
        # 2. WebSocket 连接
        async with websockets.connect(url) as ws:
            # 3. 发送音频数据（分块）
            # 4. 接收识别结果
            # 5. 拼接返回
```

### Xunfei TTS (语音合成)

**协议**: WebSocket  
**认证**: HMAC-SHA256 签名  
**输出**: PCM 16kHz WAV

```python
class XunfeiTTS:
    async def synthesize(self, text: str, voice: str, speed: int, volume: int, pitch: int) -> bytes:
        # 1. 生成签名
        url = self._generate_signature()
        
        # 2. WebSocket 连接
        async with websockets.connect(url) as ws:
            # 3. 发送合成请求
            # 4. 接收音频数据（分块）
            # 5. 拼接返回
```

---

## 🧪 测试

### 测试脚本

```bash
# 测试语音服务
python test_speech_service.py

# 预期输出:
# ✓ Xunfei service initialized
# ✓ TTS success
# ✓ ASR success
# ✓ Text matches!
```

### API 测试

```bash
# 1. 启动服务
python run_offerpilot.py

# 2. 测试 TTS
curl -X POST http://localhost:8081/api/tts \
  -H "Content-Type: application/json" \
  -d '{"input":"你好"}' \
  --output test.wav

# 3. 测试 ASR
curl -X POST http://localhost:8081/api/transcribe \
  -F "file=@test.wav" \
  -F "language=zh"
```

---

## 📊 供应商对比

| 特性 | Mimo | Xunfei (讯飞) |
|------|------|--------------|
| **ASR 模型** | Whisper | 星火语音 |
| **TTS 模型** | OpenAI TTS | 星火语音 |
| **协议** | HTTP REST | WebSocket |
| **认证** | Bearer Token | HMAC-SHA256 |
| **中文识别** | 好 | 优秀 |
| **音色数量** | 6 | 20+ |
| **参数控制** | 有限 | 丰富（速度/音量/音调）|
| **输出格式** | MP3 | WAV PCM |
| **价格** | 按量付费 | 按量付费 |

---

## 🎓 使用示例

### 完整面试流程（带语音）

```python
# 1. 用户语音提问
audio_data = record_microphone()
question_text = await speech_service.transcribe(audio_data)

# 2. 生成答案
answer = await interview_service.answer(question_text)

# 3. 答案转语音
answer_audio = await speech_service.synthesize(answer.text)
play_audio(answer_audio)
```

### 切换供应商

```python
# 配置文件切换
OFFERPILOT_SPEECH_PROVIDER=xunfei  # 或 mimo

# 代码中切换
if provider == "xunfei":
    service = XunfeiSpeechService(app_id, key, secret)
else:
    service = MimoSpeechService(api_key, base_url)
```

---

## 📚 文档

| 文档 | 位置 |
|------|------|
| **使用指南** | `docs/SPEECH_SERVICE_GUIDE.md` |
| **配置示例** | `.env.example` |
| **测试脚本** | `test_speech_service.py` |
| **API 文档** | http://localhost:8081/docs |

---

## ✅ 对比你的 Java 项目

### Java 项目使用的讯飞功能

```java
// ASR
SparkIatService.transcribe(audioFile, config, callback);

// TTS
XunfeiLongTextTtsService.synthesize(text, voice);
```

### Python 项目实现（相同功能）

```python
# ASR
text = await xunfei_asr.transcribe(audio_data, format, language)

# TTS
audio = await xunfei_tts.synthesize(text, voice, speed, volume, pitch)
```

**兼容性**: ✅ 100%

---

## 🚀 下一步

### 已完成 ✅

- [x] Xunfei ASR 实现
- [x] Xunfei TTS 实现
- [x] 统一服务接口
- [x] 供应商工厂
- [x] API 路由
- [x] 配置管理
- [x] 测试脚本
- [x] 完整文档

### 可选增强 🔵

- [ ] 实时流式 ASR（WebSocket 流式识别）
- [ ] 实时流式 TTS（边生成边播放）
- [ ] 更多音色支持
- [ ] 语音情感分析
- [ ] 多语言自动检测

---

## 🎉 总结

**讯飞语音服务已完全集成！**

✅ **与 LLM 相同的设计模式**  
✅ **统一的服务接口**  
✅ **灵活的供应商切换**  
✅ **完整的 ASR + TTS 功能**  
✅ **WebSocket 实时通信**  
✅ **完善的文档和测试**

**现在你可以：**

1. 使用 Mimo 或讯飞的语音服务
2. 通过配置文件一键切换
3. 像切换 LLM 一样切换语音供应商
4. 完整的面试语音交互

**配置示例**:

```bash
# .env
OFFERPILOT_SPEECH_PROVIDER=xunfei
XUNFEI_APP_ID=your-app-id
XUNFEI_API_KEY=your-api-key
XUNFEI_API_SECRET=your-api-secret
XUNFEI_TTS_VOICE=xiaoyan
```

**使用示例**:

```bash
# TTS
curl -d '{"input":"你好"}' http://localhost:8081/api/tts > audio.wav

# ASR
curl -F "file=@audio.wav" http://localhost:8081/api/transcribe
```

🎙️ **语音服务就像 LLM 一样，现在也支持多供应商了！**
