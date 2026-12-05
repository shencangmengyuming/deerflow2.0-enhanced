# 🚀 OfferPilot 服务启动指南

## ✅ 当前状态

### Python 后端
- **状态**: ✅ 运行中
- **地址**: http://localhost:8081
- **PID**: 43185
- **配置**: 讯飞语音服务已启用
- **日志**: `/tmp/offerpilot-python.log`

**测试结果**:
- ✅ TTS (语音合成): 正常
- ✅ ASR (语音识别): 正常
- ✅ 供应商: Xunfei (available: true)

### Web 前端
- **状态**: ❌ 需要手动启动
- **原因**: Next.js 缓存冲突

---

## 🔧 手动启动前端（推荐）

### 方式 1: 使用启动脚本

在你的**终端**中执行（不要让 AI 执行）：

```bash
bash /tmp/start_frontend.sh
```

这会：
1. 清理 Next.js 缓存
2. 连接到 Python 后端 (8081)
3. 在 3003 端口启动
4. 显示实时日志

### 方式 2: 手动命令

```bash
cd /home/lsx/workplace/Interview-Projects/OfferPilot/web
rm -rf .next
BACKEND_URL=http://localhost:8081 PORT=3003 npm run dev
```

---

## 📋 配置文件已更新

### 1. `models.yml` - 讯飞配置

```yaml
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

multimodal:
  - name: Xunfei ASR
    provider: xunfei
    model: spark-asr-v2.5
    env_key: XUNFEI_API_KEY
    model_env_key: XUNFEI_ASR_MODEL        # ← 新增
    base_url: wss://iat-api.xfyun.cn/v2/iat
    base_url_env_key: XUNFEI_ASR_BASE_URL  # ← 新增
```

### 2. Python 后端 `.env` - 讯飞凭证

```bash
OFFERPILOT_SPEECH_PROVIDER=xunfei
XUNFEI_APP_ID=b00b747e
XUNFEI_API_KEY=86f9f60da8d9f65a979dec8ed4978997
XUNFEI_API_SECRET=ZjMyNTgyY2RiYmEzMWQ0NGQzYTVmMTNj
XUNFEI_TTS_VOICE=xiaoyan
```

---

## 🎯 启动后做什么

### 1. 访问前端配置页面

```
http://localhost:3003
```

点击右上角设置图标 → 模型配置

### 2. 查看讯飞配置

**TTS 语音合成标签页**:
```
○ Xunfei TTS                spark-tts-v2.5

  API Key    [XUNFEI_API_KEY]            👁
  Base URL   wss://tts-api.xfyun.cn/v2/tts
  Model      spark-tts-v2.5
  Voice      xiaoyan
```

**语音识别 / 多模态标签页**:
```
○ Xunfei ASR                spark-asr-v2.5

  API Key    [XUNFEI_API_KEY]            👁
  Base URL   wss://iat-api.xfyun.cn/v2/iat
  Model      spark-asr-v2.5
```

现在应该显示和 MiMo、Whisper 一样多的字段了！

### 3. 测试语音功能

1. 在配置页面选择 "Xunfei TTS" 或 "Xunfei ASR"
2. 保存配置
3. 开始模拟面试
4. 选择语音模式
5. 听到的语音应该是讯飞合成的

---

## 🧪 直接测试后端（不需要前端）

### TTS 测试
```bash
curl -X POST http://localhost:8081/api/tts \
  -H "Content-Type: application/json" \
  -d '{"input":"你好，我是讯飞语音","voice":"xiaoyan"}' \
  --output test.wav

# 播放
play test.wav  # 或 ffplay test.wav
```

### ASR 测试
```bash
curl -X POST http://localhost:8081/api/transcribe \
  -F "file=@test.wav" \
  -F "language=zh"

# 应该返回: {"text":"你好，我是讯飞语音"}
```

### 查询供应商状态
```bash
curl http://localhost:8081/api/speech/providers | jq '.'

# 应该看到:
# {
#   "current": "xunfei",
#   "providers": {
#     "xunfei": {
#       "available": true  ← 配置成功
#     }
#   }
# }
```

---

## 📊 服务管理

### 查看后端状态
```bash
# 检查进程
ps -p $(cat /tmp/offerpilot-python.pid)

# 查看日志
tail -f /tmp/offerpilot-python.log

# 健康检查
curl http://localhost:8081/health
```

### 重启后端
```bash
# 停止
kill $(cat /tmp/offerpilot-python.pid)

# 启动
cd /home/lsx/workplace/Interview-Projects/deerflow2.0-enhanced/backend
python run_offerpilot.py > /tmp/offerpilot-python.log 2>&1 &
echo $! > /tmp/offerpilot-python.pid
```

### 停止前端（如果需要）
```bash
# 在前台运行的前端，直接 Ctrl+C 停止
# 或者找到进程并停止
ps aux | grep "next dev" | grep -v grep
kill <PID>
```

---

## ⚠️ 为什么自动启动失败？

**原因**: Next.js 的 Turbopack 缓存机制在某些情况下会产生锁文件冲突。

**解决**:
1. 手动启动（推荐）- 更稳定，能看到实时日志
2. 完全清理缓存: `rm -rf .next`

**不要**:
- 让 AI 用后台方式启动前端
- 使用 `kill -9` 杀死所有 Node 进程

---

## 📚 相关文档

- `XUNFEI_FRONTEND_FIELDS_CLARIFICATION.md` - 前端字段说明
- `XUNFEI_CONFIG_EXPLANATION.md` - 配置说明
- `QUICK_START_SPEECH.md` - 语音服务快速开始
- `docs/SPEECH_SERVICE_GUIDE.md` - 完整指南

---

## 🎉 总结

**当前状态**:
- ✅ Python 后端运行正常
- ✅ 讯飞语音服务已配置
- ✅ TTS/ASR 测试通过
- ✅ 配置文件已更新
- ⚠️ 前端需要手动启动

**下一步**:
1. 在你的终端运行: `bash /tmp/start_frontend.sh`
2. 访问: http://localhost:3003
3. 查看讯飞配置是否显示更多字段
4. 测试语音面试功能

**如果不想启动前端**:
- 可以直接用 curl 测试后端 API
- 查看 API 文档: http://localhost:8081/docs

🎙️ **后端已就绪，可以直接测试或手动启动前端！**
