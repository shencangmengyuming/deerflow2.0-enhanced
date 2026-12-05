# ✅ 讯飞 Voice 默认值配置完成

## 🔍 问题

前端配置界面中：
- **MiMo TTS**: Voice 显示 `mimo_default`（有默认值）
- **Xunfei TTS**: Voice 字段为空（缺少默认值）

## 🔧 解决方案

### 原因

Go 前端的 `.env` 文件中没有配置 `XUNFEI_TTS_VOICE`，所以前端读取不到默认值。

### 已修复

在 Go 前端的 `.env` 中添加了：

```bash
XUNFEI_API_KEY=86f9f60da8d9f65a979dec8ed4978997
XUNFEI_TTS_VOICE=xiaoyan
XUNFEI_TTS_MODEL=spark-tts-v2.5
XUNFEI_TTS_BASE_URL=wss://tts-api.xfyun.cn/v2/tts
XUNFEI_ASR_MODEL=spark-asr-v2.5
XUNFEI_ASR_BASE_URL=wss://iat-api.xfyun.cn/v2/iat
```

---

## 📸 现在前端应该显示

重启前端后，Xunfei TTS 配置应该显示：

```
○ Xunfei TTS                spark-tts-v2.5

  API Key    [86f9f60da8d9f65a979dec8ed4978997] 👁
  Base URL   wss://tts-api.xfyun.cn/v2/tts
  Model      spark-tts-v2.5
  Voice      xiaoyan                           ← 现在有默认值了！
```

和 MiMo 一样，Voice 字段现在会显示默认值 `xiaoyan`。

---

## 🎯 重启前端查看效果

```bash
bash /tmp/start_frontend.sh
```

或

```bash
cd /home/lsx/workplace/Interview-Projects/OfferPilot/web
rm -rf .next
BACKEND_URL=http://localhost:8081 PORT=3003 npm run dev
```

---

## 📋 配置文件对比

### MiMo TTS
```bash
# .env
MIMO_TTS_VOICE=mimo_default  ← 默认值

# models.yml
voice: ${MIMO_TTS_VOICE}
```

### Xunfei TTS (已修复)
```bash
# .env
XUNFEI_TTS_VOICE=xiaoyan  ← 默认值（已添加）

# models.yml
voice: ${XUNFEI_TTS_VOICE}
voice_env_key: XUNFEI_TTS_VOICE
```

---

## ✅ 完整配置清单

### Go 前端 `.env`（前端配置界面显示用）
```bash
XUNFEI_API_KEY=86f9f60da8d9f65a979dec8ed4978997
XUNFEI_TTS_VOICE=xiaoyan
XUNFEI_TTS_MODEL=spark-tts-v2.5
XUNFEI_TTS_BASE_URL=wss://tts-api.xfyun.cn/v2/tts
XUNFEI_ASR_MODEL=spark-asr-v2.5
XUNFEI_ASR_BASE_URL=wss://iat-api.xfyun.cn/v2/iat
```

### Python 后端 `.env`（实际调用用）
```bash
OFFERPILOT_SPEECH_PROVIDER=xunfei
XUNFEI_APP_ID=b00b747e
XUNFEI_API_KEY=86f9f60da8d9f65a979dec8ed4978997
XUNFEI_API_SECRET=ZjMyNTgyY2RiYmEzMWQ0NGQzYTVmMTNj
XUNFEI_TTS_VOICE=xiaoyan
```

---

## 🎉 总结

**问题**: Xunfei Voice 字段没有默认值  
**原因**: Go 前端 `.env` 未配置 `XUNFEI_TTS_VOICE`  
**解决**: 已添加配置  
**结果**: 现在和 MiMo 一样显示默认值了！

🎙️ **重启前端即可看到效果！**
