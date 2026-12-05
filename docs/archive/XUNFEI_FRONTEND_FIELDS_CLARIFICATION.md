# 讯飞前端配置字段说明

## ✅ 更正说明

之前我说讯飞的 `APP_ID` 和 `API_SECRET` 需要"不暴露到前端"是**不准确**的。

实际情况是：**所有供应商在前端配置界面都只显示部分字段**。

---

## 📋 前端配置界面的实际显示

### MiMo ASR
- ✅ API Key: `MIMO_API_KEY`
- ✅ Base URL: `https://api.xiaomimimo.com/v1`
- ✅ Model: `mimo-v2.5-asr`

### Whisper (OpenAI)
- ✅ API Key: `OPENAI_API_KEY`
- ✅ Base URL: `https://api.openai.com/v1`
- ✅ Model: `OPENAI_ASR_MODEL`

### Xunfei ASR（已更新）
- ✅ API Key: `XUNFEI_API_KEY`
- ✅ Base URL: `wss://iat-api.xfyun.cn/v2/iat`
- ✅ Model: `spark-asr-v2.5`

---

## 🔧 更新内容

我已经更新了配置文件，让讯飞也能显示 Base URL 和 Model：

### 1. `models.yml` 更新

```yaml
multimodal:
  - name: Xunfei ASR
    provider: xunfei
    model: spark-asr-v2.5
    env_key: XUNFEI_API_KEY
    model_env_key: XUNFEI_ASR_MODEL        # ← 新增
    base_url: wss://iat-api.xfyun.cn/v2/iat
    base_url_env_key: XUNFEI_ASR_BASE_URL  # ← 新增

tts:
  - name: Xunfei TTS
    provider: xunfei
    model: spark-tts-v2.5
    env_key: XUNFEI_API_KEY
    model_env_key: XUNFEI_TTS_MODEL        # ← 新增
    base_url: wss://tts-api.xfyun.cn/v2/tts
    base_url_env_key: XUNFEI_TTS_BASE_URL  # ← 新增
    voice: ${XUNFEI_TTS_VOICE}
    voice_env_key: XUNFEI_TTS_VOICE        # ← 新增
```

### 2. `.env.example` 更新

```bash
# Xunfei TTS
XUNFEI_API_KEY=your-api-key
XUNFEI_TTS_MODEL=spark-tts-v2.5
XUNFEI_TTS_BASE_URL=wss://tts-api.xfyun.cn/v2/tts
XUNFEI_TTS_VOICE=xiaoyan

# Xunfei ASR
XUNFEI_ASR_MODEL=spark-asr-v2.5
XUNFEI_ASR_BASE_URL=wss://iat-api.xfyun.cn/v2/iat
```

---

## ⚠️ 关于 APP_ID 和 API_SECRET

### 为什么前端不显示这两个字段？

**真实原因**: `models.yml` 的格式**只支持固定的字段**：
- `env_key` (API Key)
- `base_url` / `base_url_env_key`
- `model` / `model_env_key`
- `voice` / `voice_env_key`

**没有** `app_id_env_key` 或 `api_secret_env_key` 这样的字段。

### 实际工作方式

```
前端选择 Xunfei
    ↓
前端只发送: {"provider": "xunfei", "text": "..."}
    ↓
后端读取完整配置:
  - XUNFEI_APP_ID (从后端 .env)
  - XUNFEI_API_KEY (从前端传递或后端 .env)
  - XUNFEI_API_SECRET (从后端 .env)
    ↓
后端调用讯飞 API
```

---

## 🎯 配置位置总结

### Go 前端 `.env`（可选，仅用于配置界面显示）

```bash
XUNFEI_API_KEY=86f9f60da8d9f65a979dec8ed4978997
XUNFEI_TTS_MODEL=spark-tts-v2.5
XUNFEI_TTS_BASE_URL=wss://tts-api.xfyun.cn/v2/tts
XUNFEI_TTS_VOICE=xiaoyan
XUNFEI_ASR_MODEL=spark-asr-v2.5
XUNFEI_ASR_BASE_URL=wss://iat-api.xfyun.cn/v2/iat
```

### Python 后端 `.env`（必须，实际调用使用）

```bash
OFFERPILOT_SPEECH_PROVIDER=xunfei
XUNFEI_APP_ID=b00b747e
XUNFEI_API_KEY=86f9f60da8d9f65a979dec8ed4978997
XUNFEI_API_SECRET=ZjMyNTgyY2RiYmEzMWQ0NGQzYTVmMTNj
XUNFEI_TTS_VOICE=xiaoyan
```

---

## 📸 现在前端应该显示

刷新前端配置页面后，Xunfei ASR 应该显示：

```
○ Xunfei ASR                spark-asr-v2.5

  API Key    [XUNFEI_API_KEY              ] 👁
  Base URL   wss://iat-api.xfyun.cn/v2/iat
  Model      spark-asr-v2.5
```

Xunfei TTS 应该显示：

```
○ Xunfei TTS                spark-tts-v2.5

  API Key    [XUNFEI_API_KEY              ] 👁
  Base URL   wss://tts-api.xfyun.cn/v2/tts
  Model      spark-tts-v2.5
  Voice      xiaoyan
```

---

## 💡 为什么还需要后端配置 APP_ID 和 API_SECRET？

因为讯飞的 WebSocket 认证需要这三个参数：

```python
# Python 后端代码
signature = hmac_sha256(
    api_secret,  # ← 需要 API_SECRET
    f"host: {host}\ndate: {date}\nGET {path} HTTP/1.1"
)

authorization = base64(
    f'api_key="{api_key}", '  # ← 需要 API_KEY
    f'signature="{signature}"'
)

url = f"{ws_url}?authorization={authorization}"

params = {
    "common": {"app_id": app_id}  # ← 需要 APP_ID
}
```

前端只需要选择 "Xunfei"，后端会自动使用完整凭证。

---

## ✅ 总结

1. **前端配置界面的限制**: 只能显示固定的几个字段（API Key, Base URL, Model, Voice）
2. **不是安全考虑**: 是 `models.yml` 格式限制
3. **所有供应商都一样**: MiMo、OpenAI、Xunfei 都只显示部分字段
4. **实际调用**: 由后端处理，使用后端 `.env` 中的完整凭证

🎙️ **现在刷新前端，讯飞应该显示和其他供应商一样多的字段了！**
