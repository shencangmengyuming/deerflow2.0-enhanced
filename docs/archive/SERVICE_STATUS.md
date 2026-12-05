# OfferPilot 服务状态

## ✅ 当前运行状态

### Python 后端
- **状态**: ✅ 运行中
- **地址**: http://localhost:8081
- **PID**: 40657
- **日志**: `/tmp/offerpilot-python.log`

**可用端点**:
- `GET /health` - 健康检查
- `POST /api/interview` - 面试接口
- `POST /api/transcribe` - 语音识别 (ASR)
- `POST /api/tts` - 语音合成 (TTS)
- `GET /api/speech/providers` - 查询语音供应商
- `GET /docs` - API 文档

### 前端
- **状态**: ❌ 未启动（端口 3000 冲突）
- **原因**: 端口被占用

---

## 🔧 手动启动前端

### 方式 1: 清理端口后启动

```bash
# 查找占用 3000 端口的进程
lsof -i :3000

# 手动停止该进程（替换 PID）
kill <PID>

# 启动前端
cd /home/lsx/workplace/Interview-Projects/OfferPilot/web
BACKEND_URL=http://localhost:8081 npm run dev
```

### 方式 2: 使用其他端口

```bash
cd /home/lsx/workplace/Interview-Projects/OfferPilot/web
BACKEND_URL=http://localhost:8081 PORT=3002 npm run dev
```

---

## 🧪 直接测试后端 API

不需要前端也可以测试所有功能：

### 1. API 文档
```
http://localhost:8081/docs
```

### 2. 测试语音服务
```bash
# TTS
curl -X POST http://localhost:8081/api/tts \
  -H "Content-Type: application/json" \
  -d '{"input":"你好","voice":"xiaoyan"}' \
  --output test.wav

# ASR
curl -X POST http://localhost:8081/api/transcribe \
  -F "file=@test.wav" \
  -F "language=zh"
```

### 3. 测试面试流程
```bash
curl -X POST http://localhost:8081/api/interview \
  -H "Content-Type: application/json" \
  -d '{
    "action": "start",
    "config": {"focus":"mixed","difficulty":"medium","questionCount":3,"language":"zh"},
    "materials": {"jd":"招聘后端工程师","resume":"5年经验"}
  }'
```

---

## 📊 服务管理命令

### 查看服务状态
```bash
# Python 后端
ps -p $(cat /tmp/offerpilot-python.pid)
curl http://localhost:8081/health

# 查看日志
tail -f /tmp/offerpilot-python.log
```

### 停止服务
```bash
# 停止 Python 后端
kill $(cat /tmp/offerpilot-python.pid)
```

### 重启服务
```bash
# 重启 Python 后端
kill $(cat /tmp/offerpilot-python.pid)
cd /home/lsx/workplace/Interview-Projects/deerflow2.0-enhanced/backend
python run_offerpilot.py > /tmp/offerpilot-python.log 2>&1 &
echo $! > /tmp/offerpilot-python.pid
```

---

## ⚠️ 关于重启的说明

**为什么会影响 VSCode?**

之前使用的 `kill -9` 命令会杀掉所有匹配的进程，包括 VSCode 的 Node 进程。

**正确的方式**:
- 只 kill 我们记录的 PID（通过 `/tmp/*.pid` 文件）
- 不要用 `ps aux | grep | xargs kill -9`

---

## 💡 建议

1. **后端已就绪**: Python 后端正常运行，可以直接测试 API
2. **前端启动**: 手动在终端启动，避免自动化脚本影响其他进程
3. **测试语音**: 配置讯飞凭证后，使用测试脚本验证功能

---

## 📝 快速参考

```bash
# 后端地址
http://localhost:8081

# API 文档
http://localhost:8081/docs

# 健康检查
curl http://localhost:8081/health

# 查询语音供应商
curl http://localhost:8081/api/speech/providers

# 测试脚本
bash test_speech_manual.sh
```

---

**当前状态**: Python 后端运行正常，可以直接测试 API 或手动启动前端 ✅
