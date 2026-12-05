# 🎙️ OfferPilot 语音服务 - 使用指南

## ✅ 当前状态

**Python 后端**: ✅ 运行中 (http://localhost:8081)  
**语音服务**: ⚠️ 未配置 API 凭证（Mimo 和 Xunfei 都显示 `available: false`）

---

## 🔧 配置讯飞语音服务

### 步骤 1: 获取讯飞 API 凭证

1. 访问 [讯飞开放平台](https://www.xfyun.cn/)
2. 注册并登录
3. 创建应用（选择"语音听写"和"语音合成"）
4. 在"我的应用"中获取：
   - `APPID`
   - `APIKey`
   - `APISecret`

### 步骤 2: 配置环境变量

编辑 `/home/lsx/workplace/Interview-Projects/deerflow2.0-enhanced/backend/.env`:

```bash
# 语音服务供应商
OFFERPILOT_SPEECH_PROVIDER=xunfei

# 讯飞配置
XUNFEI_APP_ID=你的-app-id
XUNFEI_API_KEY=你的-api-key
XUNFEI_API_SECRET=你的-api-secret
XUNFEI_TTS_VOICE=xiaoyan
```

### 步骤 3: 重启 Python 后端

```bash
# 停止当前后端
kill $(cat /tmp/offerpilot-python.pid)

# 重新启动
cd /home/lsx/workplace/Interview-Projects/deerflow2.0-enhanced/backend
python run_offerpilot.py > /tmp/offerpilot-python.log 2>&1 &
echo $! > /tmp/offerpilot-python.pid

# 查看日志确认讯飞已启用
tail -f /tmp/offerpilot-python.log
# 应该看到: Speech service initialized: Xunfei (iFlytek)
```

### 步骤 4: 验证配置

```bash
# 查询供应商状态
curl http://localhost:8081/api/speech/providers | jq '.providers.xunfei.available'
# 应该返回: true
```

---

## 🧪 测试语音功能

### 方式 1: 使用测试脚本

```bash
cd /home/lsx/workplace/Interview-Projects/deerflow2.0-enhanced/backend
bash test_speech_manual.sh
```

### 方式 2: 手动测试 TTS

```bash
# 生成语音
curl -X POST http://localhost:8081/api/tts \
  -H "Content-Type: application/json" \
  -d '{
    "input": "你好，我是面试助手",
    "voice": "xiaoyan",
    "speed": 50,
    "volume": 50,
    "pitch": 50
  }' \
  --output test_audio.wav

# 播放（需要安装 sox 或其他播放器）
play test_audio.wav
# 或
ffplay test_audio.wav
```

### 方式 3: 手动测试 ASR

```bash
# 识别语音（使用刚才生成的音频）
curl -X POST http://localhost:8081/api/transcribe \
  -F "file=@test_audio.wav" \
  -F "language=zh"

# 预期返回:
# {"text":"你好，我是面试助手"}
```

---

## 🌐 在前端使用

### Go 版本前端

由于 Go 前端启动有些问题，你可以：

**选项 1**: 修复 Go 前端
```bash
cd /home/lsx/workplace/Interview-Projects/OfferPilot/web
rm -rf .next node_modules/.cache
# 重新启动
```

**选项 2**: 直接使用 API
前端可以直接调用 Python 后端的 `/api/transcribe` 和 `/api/tts` 端点

### Python 后端配置讯飞

在 Go 项目的 `models.yml` 中已添加：
```yaml
tts:
  - name: Xunfei TTS
    provider: xunfei
    # ...

multimodal:
  - name: Xunfei ASR
    provider: xunfei
    # ...
```

在 `.env` 中配置凭证后，前端配置界面会自动显示讯飞选项。

---

## 📊 API 端点文档

### POST /api/tts (语音合成)

**请求**:
```json
{
  "input": "要合成的文本",
  "voice": "xiaoyan",    // 音色
  "speed": 50,           // 语速 (0-100)
  "volume": 50,          // 音量 (0-100)
  "pitch": 50            // 音调 (0-100)
}
```

**响应**: 音频文件（WAV/MP3）

**音色选项**:
- `xiaoyan` - 小燕（标准女声）
- `aisjiuxu` - 许久（男声）
- `aisjinger` - 京儿（女声）
- `aisxping` - 小萍（温柔女声）

### POST /api/transcribe (语音识别)

**请求**: `multipart/form-data`
- `file`: 音频文件（WAV, MP3, etc.）
- `language`: 语言代码（`zh`, `en`, `auto`）

**响应**:
```json
{
  "text": "识别出的文字"
}
```

### GET /api/speech/providers (查询供应商)

**响应**:
```json
{
  "current": "xunfei",
  "providers": {
    "mimo": {
      "available": false,
      "asr": true,
      "tts": true
    },
    "xunfei": {
      "available": true,  // true 表示已配置
      "asr": true,
      "tts": true,
      "voices": ["xiaoyan", "aisjiuxu", ...]
    }
  }
}
```

---

## 🔄 切换语音供应商

### 切换到讯飞

```bash
# .env
OFFERPILOT_SPEECH_PROVIDER=xunfei
XUNFEI_APP_ID=xxx
XUNFEI_API_KEY=xxx
XUNFEI_API_SECRET=xxx
```

### 切换到 Mimo

```bash
# .env
OFFERPILOT_SPEECH_PROVIDER=mimo
MIMO_API_KEY=xxx
MIMO_BASE_URL=https://api.mimo.ai
```

**重启后端**后生效。

---

## 🐛 故障排查

### 问题 1: `available: false`

**原因**: 未配置 API 凭证

**解决**: 在 `.env` 中配置对应供应商的凭证并重启

### 问题 2: TTS 返回错误音频（96 bytes）

**原因**: API 凭证无效或服务未响应

**解决**: 
1. 检查 API 凭证是否正确
2. 检查网络连接
3. 查看后端日志：`tail -f /tmp/offerpilot-python.log`

### 问题 3: ASR 识别失败

**原因**: 
- 网络问题
- 音频格式不支持
- API 凭证无效

**解决**:
1. 确保音频是 PCM 16kHz WAV 格式
2. 检查网络和凭证
3. 转换音频格式：`ffmpeg -i input.mp3 -ar 16000 -ac 1 output.wav`

---

## 📝 完整配置示例

### Python 后端 `.env`

```bash
# Server
OFFERPILOT_HOST=0.0.0.0
OFFERPILOT_PORT=8081

# Speech Provider
OFFERPILOT_SPEECH_PROVIDER=xunfei

# Xunfei (讯飞)
XUNFEI_APP_ID=5f8xxxxx
XUNFEI_API_KEY=a1b2c3d4xxxxx
XUNFEI_API_SECRET=e5f6g7h8xxxxx
XUNFEI_TTS_VOICE=xiaoyan

# 或使用 Mimo
# OFFERPILOT_SPEECH_PROVIDER=mimo
# MIMO_API_KEY=sk-xxxxx
# MIMO_BASE_URL=https://api.mimo.ai
```

### Go 前端 `.env`

```bash
# 连接到 Python 后端
BACKEND_URL=http://localhost:8081

# 讯飞配置（用于前端配置界面显示）
XUNFEI_APP_ID=5f8xxxxx
XUNFEI_API_KEY=a1b2c3d4xxxxx
XUNFEI_API_SECRET=e5f6g7h8xxxxx
XUNFEI_TTS_VOICE=xiaoyan
```

---

## 🎯 下一步

1. **配置讯飞凭证** - 在 `.env` 中填入真实凭证
2. **重启 Python 后端** - 让配置生效
3. **测试 TTS 和 ASR** - 使用测试脚本或手动测试
4. **前端集成** - 修复前端启动问题，或直接调用 API

---

## 📚 相关文档

- `docs/SPEECH_SERVICE_GUIDE.md` - 完整语音服务指南
- `docs/XUNFEI_INTEGRATION_COMPLETE.md` - 讯飞集成报告
- `test_speech_manual.sh` - 手动测试脚本
- `test_speech_service.py` - Python 测试脚本

---

## 💡 提示

**当前状态**: Python 后端已运行，讯飞集成代码已完成，只需要：
1. 填入真实的讯飞 API 凭证
2. 重启后端
3. 测试即可使用

**API 文档**: http://localhost:8081/docs

🎙️ **准备好配置讯飞凭证后，立即可用！**
