# OfferPilot 混合部署指南

## 🎯 部署方案说明

Python 版本**完全兼容 Go 版本的 SQLite 数据库**，可以直接共享同一个数据库文件。

### 部署架构

```
                    ┌─────────────┐
                    │   Nginx     │ :80
                    │  (灰度路由)  │
                    └──────┬──────┘
                           │
              ┌────────────┴────────────┐
              │                         │
       10% 流量 ↓                  90% 流量 ↓
    ┌──────────────┐          ┌──────────────┐
    │ Python API   │          │   Go API     │
    │   :8081      │          │   :3001      │
    └──────┬───────┘          └──────┬───────┘
           │                         │
           └─────────┬───────────────┘
                     ↓
            ┌─────────────────┐
            │  Shared SQLite  │
            │ offerpilot.db   │
            └─────────────────┘
```

---

## 🚀 快速开始

### 方式 1: 混合部署（推荐用于灰度上线）

```bash
# 启动 Go + Python 混合环境
docker-compose -f docker-compose.hybrid.yml up -d

# 查看日志
docker-compose -f docker-compose.hybrid.yml logs -f

# 停止
docker-compose -f docker-compose.hybrid.yml down
```

**特点**:
- ✅ Go 和 Python 同时运行
- ✅ 共享同一个数据库
- ✅ Nginx 灰度路由（10% Python, 90% Go）
- ✅ 可以 A/B 测试

### 方式 2: 使用现有 Go 数据库启动 Python

```bash
# 1. 确保 Go 版本已运行并创建了数据库
cd /home/lsx/workplace/Interview-Projects/OfferPilot
docker-compose up -d

# 2. 启动 Python 版本，挂载 Go 的数据 volume
cd /home/lsx/workplace/Interview-Projects/deerflow2.0-enhanced
docker run -d \
  --name offerpilot-python \
  -p 8081:8081 \
  -e OFFERPILOT_DB_PATH=/app/data/offerpilot.db \
  -v offerpilot_app-data:/app/data \
  offerpilot-python:latest

# 3. 验证 Python 可以读取 Go 创建的数据
curl http://localhost:8081/health
```

### 方式 3: 完全替代 Go 版本

```bash
# 停止 Go 版本
docker stop offerpilot-api

# 启动 Python 版本，使用相同的 volume
docker run -d \
  --name offerpilot-python \
  -p 3001:8081 \
  -e OFFERPILOT_PORT=8081 \
  -e OFFERPILOT_DB_PATH=/app/data/offerpilot.db \
  -v offerpilot_app-data:/app/data \
  offerpilot-python:latest
```

---

## 📊 兼容性说明

### ✅ 完全兼容的部分

| 项目 | 说明 |
|------|------|
| **SQLite Schema** | Python 和 Go 使用完全相同的表结构 |
| **时间戳格式** | 都使用毫秒（milliseconds since epoch）|
| **JSON 序列化** | 字段名完全一致（camelCase）|
| **数据读写** | 可以互相读取对方创建的数据 |
| **并发安全** | 都使用 SQLite WAL 模式 + 乐观锁 |

### 🔄 数据共享测试

```bash
# 1. Go 版本创建面试
curl -X POST http://localhost:3001/api/interview \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${OFFERPILOT_API_KEY}" \
  -d '{
    "action": "start",
    "config": {...},
    "materials": {...}
  }'

# 返回: {"interviewId": "int_abc123", ...}

# 2. Python 版本读取相同的面试
curl http://localhost:8081/api/v1/interviews/int_abc123 \
  -H "Authorization: Bearer ${OFFERPILOT_API_KEY}"

# ✅ 可以成功读取！
```

---

## 🎛️ Nginx 灰度路由

### 当前配置（10% Python）

```nginx
split_clients "${remote_addr}${request_id}" $backend_name {
    10%     "python";  # 10% 流量到 Python
    *       "go";      # 90% 流量到 Go
}
```

### 调整灰度比例

编辑 `nginx-hybrid.conf`:

```nginx
# 50% Python, 50% Go
split_clients "${remote_addr}${request_id}" $backend_name {
    50%     "python";
    *       "go";
}

# 100% Python（全面切换）
split_clients "${remote_addr}${request_id}" $backend_name {
    *       "python";
}
```

重载配置:
```bash
docker-compose -f docker-compose.hybrid.yml exec nginx nginx -s reload
```

### 强制使用特定后端

```bash
# 强制使用 Python 后端
curl http://localhost/api-python/interview

# 强制使用 Go 后端
curl http://localhost/api-go/interview

# 查看使用的后端
curl -I http://localhost/api/interview | grep X-Backend
# X-Backend: python  或  X-Backend: go
```

---

## 📋 环境变量配置

### 共享配置（Go 和 Python 都需要）

```bash
# .env 文件
OFFERPILOT_API_KEY=your-secret-key
OPENAI_API_KEY=your-openai-key
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=gpt-4
ANTHROPIC_API_KEY=your-anthropic-key
```

### Python 特定配置

```bash
# Python 后端端口
OFFERPILOT_PORT=8081

# 数据库路径（必须与 Go 版本相同）
OFFERPILOT_DB_PATH=/app/data/offerpilot.db

# LLM 提供商
OFFERPILOT_MODEL_PROVIDER=deerflow
```

---

## 🔍 监控和对比

### 健康检查

```bash
# Go 后端
curl http://localhost/health?backend=go

# Python 后端
curl http://localhost/health?backend=python
```

### 性能对比

```bash
# 测试 Go 版本
time curl -X POST http://localhost/api-go/interview \
  -H "Content-Type: application/json" \
  -d '{...}'

# 测试 Python 版本
time curl -X POST http://localhost/api-python/interview \
  -H "Content-Type: application/json" \
  -d '{...}'
```

### 查看后端分布

```bash
# 发送 100 个请求，统计后端分布
for i in {1..100}; do
  curl -s -I http://localhost/api/health | grep X-Backend
done | sort | uniq -c

# 预期输出（10% Python, 90% Go）:
#   10 X-Backend: python
#   90 X-Backend: go
```

---

## 🔧 数据迁移

### 从 Go 迁移到 Python

```bash
# 1. 备份 Go 版本数据
docker run --rm \
  -v offerpilot_app-data:/data \
  -v $(pwd):/backup \
  alpine tar czf /backup/go-data-backup.tar.gz -C /data .

# 2. 停止 Go 版本
docker-compose down

# 3. 启动 Python 版本（挂载相同 volume）
docker-compose -f docker-compose.offerpilot.yml up -d

# 4. 验证数据
curl http://localhost:8081/api/v1/interviews/{id}
```

### 从 Python 回滚到 Go

```bash
# 直接切换，数据库兼容
docker stop offerpilot-python
docker start offerpilot-go
```

---

## ⚠️ 注意事项

### 1. 并发写入

虽然 SQLite 支持并发读，但**同时写入可能导致锁竞争**。

**建议**:
- 灰度期间：观察 `database is locked` 错误
- 高并发场景：考虑只运行一个后端
- 生产环境：使用 Nginx 粘性会话（同一用户固定后端）

### 2. Schema 变更

如果需要升级 schema:

```bash
# 1. 停止所有服务
docker-compose -f docker-compose.hybrid.yml down

# 2. 备份数据库
docker run --rm \
  -v offerpilot-shared-data:/data \
  -v $(pwd):/backup \
  alpine cp /data/offerpilot.db /backup/offerpilot.db.backup

# 3. 运行迁移（Python 或 Go）
# 4. 重新启动服务
```

### 3. 事务隔离

Go 和 Python 都使用乐观锁（version 字段），可以安全并发：

```python
# Python
await store.save(session, expected_version=1)  # 如果 version != 1，抛出冲突错误

// Go
err := store.Save(ctx, session, 1)  // 如果 version != 1，返回 ErrConflict
```

---

## 📊 灰度上线计划

### Phase 1: 10% 流量（观察期 1 周）

```nginx
split_clients "${remote_addr}${request_id}" $backend_name {
    10%     "python";
    *       "go";
}
```

**监控指标**:
- 错误率
- 响应时间（P50, P99）
- 数据库锁冲突

### Phase 2: 50% 流量（观察期 3 天）

```nginx
split_clients "${remote_addr}${request_id}" $backend_name {
    50%     "python";
    *       "go";
}
```

### Phase 3: 100% 切换

```nginx
split_clients "${remote_addr}${request_id}" $backend_name {
    *       "python";
}
```

### Phase 4: 下线 Go 版本

```bash
docker-compose -f docker-compose.hybrid.yml stop api-go
docker-compose -f docker-compose.hybrid.yml rm -f api-go
```

---

## 🎯 最佳实践

### 1. 使用相同的配置

确保 `.env` 文件中的配置一致：
```bash
# 相同的 API Key
OFFERPILOT_API_KEY=same-key-for-both

# 相同的 LLM 配置
OPENAI_API_KEY=same-key
OPENAI_MODEL=gpt-4
```

### 2. 监控数据库访问

```bash
# 查看数据库锁等待
docker exec offerpilot-python python -c "
import sqlite3
conn = sqlite3.connect('/app/data/offerpilot.db')
cursor = conn.execute('PRAGMA busy_timeout')
print('Busy timeout:', cursor.fetchone())
"
```

### 3. 健康检查

在 Nginx 中配置健康检查：

```nginx
upstream offerpilot_python {
    server api-python:8081 max_fails=3 fail_timeout=30s;
}

upstream offerpilot_go {
    server api-go:3001 max_fails=3 fail_timeout=30s;
}
```

---

## 🎉 总结

### ✅ 数据库兼容性

| 特性 | 兼容性 | 说明 |
|------|-------|------|
| Schema | ✅ 100% | 完全相同的表结构 |
| 时间戳 | ✅ 100% | 都用毫秒 |
| JSON | ✅ 100% | 字段名一致 |
| 读取 | ✅ 100% | 可互相读取 |
| 写入 | ✅ 100% | 乐观锁保证一致性 |
| 并发 | ⚠️ 注意 | 避免高并发写入 |

### 🚀 部署优势

- ✅ **零停机迁移**: 灰度切换，无需停服
- ✅ **数据共享**: 无需迁移数据库
- ✅ **A/B 测试**: 实时对比性能
- ✅ **快速回滚**: 切回 Go 版本只需秒级
- ✅ **渐进式**: 10% → 50% → 100%

**Python 版本可以直接使用 Go 版本的数据库，完全兼容！** 🎉
