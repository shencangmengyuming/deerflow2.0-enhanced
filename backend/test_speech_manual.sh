#!/bin/bash

# OfferPilot 语音服务测试脚本
# 用于测试 ASR (语音识别) 和 TTS (语音合成) 功能

BASE_URL="http://localhost:8081"

echo "============================================================"
echo "OfferPilot 语音服务手动测试"
echo "============================================================"
echo ""
echo "Python 后端: $BASE_URL"
echo ""

# 1. 检查后端状态
echo "=== 1. 检查后端状态 ==="
curl -s $BASE_URL/health | jq '.' || echo "后端未响应"
echo ""

# 2. 查询语音服务供应商
echo "=== 2. 查询语音服务供应商 ==="
curl -s $BASE_URL/api/speech/providers | jq '.'
echo ""

# 3. 测试 TTS (文字转语音)
echo "=== 3. 测试 TTS (文字转语音) ==="
echo "输入文本: 你好，这是 OfferPilot 语音测试"
echo "生成语音文件: test_tts_output.wav"

curl -X POST $BASE_URL/api/tts \
  -H "Content-Type: application/json" \
  -d '{
    "input": "你好，这是 OfferPilot 语音测试。我是面试助手。",
    "voice": "xiaoyan"
  }' \
  --output test_tts_output.wav 2>/dev/null

if [ -f test_tts_output.wav ]; then
  SIZE=$(stat -f%z test_tts_output.wav 2>/dev/null || stat -c%s test_tts_output.wav)
  echo "✓ TTS 成功! 文件大小: $SIZE bytes"
  echo "  播放: play test_tts_output.wav"
  echo "  或使用任何音频播放器打开"
else
  echo "❌ TTS 失败"
fi
echo ""

# 4. 测试 ASR (语音转文字)
echo "=== 4. 测试 ASR (语音转文字) ==="
if [ -f test_tts_output.wav ]; then
  echo "使用刚才生成的音频: test_tts_output.wav"

  RESULT=$(curl -s -X POST $BASE_URL/api/transcribe \
    -F "file=@test_tts_output.wav" \
    -F "language=zh")

  echo "识别结果:"
  echo "$RESULT" | jq '.'

  TEXT=$(echo "$RESULT" | jq -r '.text // empty')
  if [ -n "$TEXT" ]; then
    echo ""
    echo "✓ ASR 成功! 识别文字: $TEXT"
  else
    echo ""
    echo "❌ ASR 失败或返回空"
  fi
else
  echo "⚠️  跳过 ASR 测试（需要先成功生成音频）"
fi
echo ""

# 5. 测试端点文档
echo "=== 5. 可用的测试方式 ==="
echo ""
echo "1. API 文档:"
echo "   http://localhost:8081/docs"
echo ""
echo "2. 手动测试 TTS:"
echo '   curl -X POST http://localhost:8081/api/tts \'
echo '     -H "Content-Type: application/json" \'
echo '     -d '"'"'{"input":"测试文本","voice":"xiaoyan"}'"'"' \'
echo '     --output audio.wav'
echo ""
echo "3. 手动测试 ASR:"
echo '   curl -X POST http://localhost:8081/api/transcribe \'
echo '     -F "file=@audio.wav" \'
echo '     -F "language=zh"'
echo ""
echo "4. 切换到讯飞:"
echo "   编辑 .env 文件:"
echo "   OFFERPILOT_SPEECH_PROVIDER=xunfei"
echo "   XUNFEI_APP_ID=your-app-id"
echo "   XUNFEI_API_KEY=your-api-key"
echo "   XUNFEI_API_SECRET=your-api-secret"
echo ""
echo "   然后重启后端"
echo ""

echo "============================================================"
echo "测试完成"
echo "============================================================"
