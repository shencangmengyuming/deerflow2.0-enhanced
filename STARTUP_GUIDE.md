# OfferPilot 启动指南

## 🚀 快速启动

### 1. 启动 Python 后端

```bash
cd /home/lsx/workplace/Interview-Projects/deerflow2.0-enhanced/backend
python run_offerpilot.py
```

**后端地址**: http://localhost:8081

---

### 2. 启动前端（新终端）

```bash
cd /home/lsx/workplace/Interview-Projects/deerflow2.0-enhanced/web
npm run dev
```

**前端地址**: http://localhost:3000

---

## ✅ 当前状态

### 后端
- ✅ **已启动** (PID: 3132)
- 地址: http://localhost:8081
- 版本: v0.4.2
- 健康: 正常

### 前端
- ⚠️ **需要手动启动**
- 地址: http://localhost:3000
- 配置: 默认连接 8081

---

## 🔧 故障排除

### 前端启动失败（锁文件）

```bash
cd /home/lsx/workplace/Interview-Projects/deerflow2.0-enhanced/web
rm -f .next/dev/lock
npm run dev
```

### 端口被占用

```bash
# 查看端口占用
lsof -i :3000
lsof -i :8081

# 杀掉进程
kill -9 <PID>
```

### 后端重启

```bash
# 停止
kill $(cat /tmp/offerpilot-python.pid)

# 启动
cd /home/lsx/workplace/Interview-Projects/deerflow2.0-enhanced/backend
python run_offerpilot.py
```

---

## 📝 注意事项

1. **前端默认连接 8081**（Python 后端）
2. **不需要 Docker**
3. **需要两个终端**（一个后端，一个前端）
4. **前端需要先删除锁文件** 如果之前异常退出

---

## 🎉 访问应用

打开浏览器访问: **http://localhost:3000**

测试功能：
- ✅ 简历诊断
- ✅ JD 匹配  
- ✅ 模拟面试
- ✅ 语音回答

---

**后端状态**: ✅ 运行中  
**前端状态**: ⚠️ 需要手动启动

**请在新终端运行前端启动命令！**
