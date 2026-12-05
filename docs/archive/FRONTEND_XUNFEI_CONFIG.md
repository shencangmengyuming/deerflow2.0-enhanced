# 前端添加讯飞语音服务配置

## ✅ 已完成的修改

### 1. 更新 `models.yml`

**位置**: `/home/lsx/workplace/Interview-Projects/OfferPilot/models.yml`

**新增内容**:

```yaml
tts:
  - name: MiMo TTS
    provider: mimo
    # ...

  - name: OpenAI TTS
    provider: openai
    # ...

  # ✅ 新增讯飞 TTS
  - name: Xunfei TTS
    provider: xunfei
    model: spark-tts-v2.5
    env_key: XUNFEI_API_KEY
    base_url: wss://tts-api.xfyun.cn/v2/tts
    voice: ${XUNFEI_TTS_VOICE}

multimodal:
  - name: MiMo ASR
    provider: mimo
    # ...

  - name: Whisper
    provider: openai
    # ...

  # ✅ 新增讯飞 ASR
  - name: Xunfei ASR
    provider: xunfei
    model: spark-asr-v2.5
    env_key: XUNFEI_API_KEY
    base_url: wss://iat-api.xfyun.cn/v2/iat
```

### 2. 更新 `.env.example`

**位置**: `/home/lsx/workplace/Interview-Projects/OfferPilot/.env.example`

**新增内容**:

```bash
# Xunfei TTS (讯飞星火语音合成)
XUNFEI_APP_ID=your-app-id
XUNFEI_API_KEY=your-api-key
XUNFEI_API_SECRET=your-api-secret
XUNFEI_TTS_VOICE=xiaoyan

# Xunfei ASR (讯飞星火语音识别，复用 XUNFEI_API_KEY)
```

---

## 🎯 如何在前端配置讯飞

### 步骤 1: 配置环境变量

在 Go 版本项目的 `.env` 文件中添加：

```bash
# 从讯飞开放平台获取 (https://www.xfyun.cn/)
XUNFEI_APP_ID=your-xunfei-app-id
XUNFEI_API_KEY=your-xunfei-api-key
XUNFEI_API_SECRET=your-xunfei-api-secret
XUNFEI_TTS_VOICE=xiaoyan
```

### 步骤 2: 重启服务

```bash
cd /home/lsx/workplace/Interview-Projects/OfferPilot

# Docker 方式
docker-compose restart

# 或本地开发方式
# 重启 Go 后端
# 重启 Next.js 前端
```

### 步骤 3: 在前端配置界面中查看

1. 打开前端：http://localhost:3000
2. 点击右上角设置图标
3. 进入"模型配置"
4. 在"TTS 语音合成"标签页，你会看到：
   - ✅ MiMo TTS
   - ✅ OpenAI TTS
   - ✅ **Xunfei TTS** (新增)

5. 在"语音识别 / 多模态"标签页，你会看到：
   - ✅ MiMo ASR
   - ✅ Whisper
   - ✅ **Xunfei ASR** (新增)

---

## 📸 效果预览

### TTS 语音合成标签页

```
┌─────────────────────────────────────────────┐
│ 文本模型  TTS 语音合成  语音识别 / 多模态    │
│           ───────────                        │
│                                              │
│ 模拟面试语音播报                              │
│                                              │
│ ○ MiMo TTS                   mimo-v2.5-tts │
│   API Key    [MIMO_API_KEY        ] 👁      │
│   Base URL   https://api.xiaom...           │
│   Model      mimo-v2.5-tts                  │
│   Voice      mimo_default                   │
│                                              │
│ ○ OpenAI TTS                 tts-1          │
│   API Key    [OPENAI_API_KEY      ] 👁      │
│   Base URL   https://api.openai.com/v1     │
│   Model      OPENAI_TTS_MODEL               │
│                                              │
│ ○ Xunfei TTS            spark-tts-v2.5     │ ← 新增
│   API Key    [XUNFEI_API_KEY      ] 👁      │
│   Base URL   wss://tts-api.xfyun.cn/v2/tts │
│   Model      spark-tts-v2.5                 │
│   Voice      xiaoyan                        │
│                                              │
└─────────────────────────────────────────────┘
```

### 语音识别 / 多模态标签页

```
┌─────────────────────────────────────────────┐
│ 文本模型  TTS 语音合成  语音识别 / 多模态    │
│                         ───────────          │
│                                              │
│ 录音转写使用                                  │
│                                              │
│ ○ MiMo ASR                mimo-v2.5-asr    │
│   API Key    [MIMO_API_KEY        ] 👁      │
│   Base URL   https://api.xiaom...           │
│   Model      mimo-v2.5-asr                  │
│                                              │
│ ○ Whisper                   whisper-1       │
│   API Key    [OPENAI_API_KEY      ] 👁      │
│   Base URL   https://api.openai.com/v1     │
│   Model      whisper-1                      │
│                                              │
│ ○ Xunfei ASR            spark-asr-v2.5     │ ← 新增
│   API Key    [XUNFEI_API_KEY      ] 👁      │
│   Base URL   wss://iat-api.xfyun.cn/v2/iat │
│   Model      spark-asr-v2.5                 │
│                                              │
└─────────────────────────────────────────────┘
```

---

## 🔧 配置字段说明

### Xunfei TTS 配置

| 字段 | 环境变量 | 说明 |
|------|---------|------|
| API Key | `XUNFEI_API_KEY` | 讯飞 API Key |
| Base URL | 固定 | `wss://tts-api.xfyun.cn/v2/tts` |
| Model | 固定 | `spark-tts-v2.5` |
| Voice | `XUNFEI_TTS_VOICE` | 音色：`xiaoyan`, `aisjiuxu`, etc. |

**注意**: 讯飞还需要额外的 `XUNFEI_APP_ID` 和 `XUNFEI_API_SECRET`，这些在前端配置界面不可见，但需要在 `.env` 中配置。

### Xunfei ASR 配置

| 字段 | 环境变量 | 说明 |
|------|---------|------|
| API Key | `XUNFEI_API_KEY` | 复用 TTS 的 API Key |
| Base URL | 固定 | `wss://iat-api.xfyun.cn/v2/iat` |
| Model | 固定 | `spark-asr-v2.5` |

---

## 🎯 在面试中使用讯飞

### 1. 切换到讯飞 TTS

在前端配置界面中：
1. 选择"Xunfei TTS"单选按钮
2. 点击"保存"
3. 现在面试中的语音播报将使用讯飞合成

### 2. 切换到讯飞 ASR

在前端配置界面中：
1. 选择"Xunfei ASR"单选按钮
2. 点击"保存"
3. 现在面试中的语音识别将使用讯飞

---

## 🔄 后端适配说明

**重要**: 目前前端的配置只是界面上的选择，真正调用的还是 Go 后端的 API。

### Go 后端需要支持讯飞

Go 后端需要实现讯飞的 ASR/TTS 服务，才能真正使用讯飞。

**如果你想用 Python 后端的讯飞实现**:

1. 确保 Python 后端已配置讯飞：
   ```bash
   # Python 后端 .env
   OFFERPILOT_SPEECH_PROVIDER=xunfei
   XUNFEI_APP_ID=xxx
   XUNFEI_API_KEY=xxx
   XUNFEI_API_SECRET=xxx
   ```

2. 前端连接到 Python 后端：
   ```bash
   # 前端 .env
   BACKEND_URL=http://localhost:8081  # Python 后端
   ```

---

## 📊 配置验证

### 验证前端配置

```bash
# 1. 访问配置 API
curl http://localhost:3000/api/config

# 2. 检查返回的 JSON 中是否包含 Xunfei
# 应该看到:
{
  "tts": [
    {"name": "MiMo TTS", ...},
    {"name": "OpenAI TTS", ...},
    {"name": "Xunfei TTS", "provider": "xunfei", ...}  ← 新增
  ],
  "multimodal": [
    {"name": "MiMo ASR", ...},
    {"name": "Whisper", ...},
    {"name": "Xunfei ASR", "provider": "xunfei", ...}  ← 新增
  ]
}
```

### 验证环境变量

```bash
cd /home/lsx/workplace/Interview-Projects/OfferPilot

# 检查 .env 文件
grep XUNFEI .env

# 应该看到:
# XUNFEI_APP_ID=...
# XUNFEI_API_KEY=...
# XUNFEI_API_SECRET=...
# XUNFEI_TTS_VOICE=xiaoyan
```

---

## 🎉 总结

**前端已完成配置！**

✅ **models.yml** - 添加了 Xunfei TTS 和 Xunfei ASR  
✅ **.env.example** - 添加了讯飞环境变量示例  
✅ **前端配置界面** - 自动显示讯飞选项（读取 models.yml）

**下一步**:

1. 在 `.env` 中填入真实的讯飞凭证
2. 重启 Go 后端（或使用 Python 后端）
3. 在前端配置界面中选择讯飞
4. 开始使用讯飞语音服务！

**如果使用 Python 后端**:
- Python 后端的讯飞实现已完成 ✅
- 前端切换 `BACKEND_URL=http://localhost:8081`
- 即可使用 Python 后端的讯飞服务

🎙️ **前端现在可以配置讯飞了！**
