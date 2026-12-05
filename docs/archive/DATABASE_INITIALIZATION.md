# 📦 数据库初始化指南

## 📋 概述

OfferPilot 使用 SQLite 数据库存储面试数据和命令历史（Event Sourcing）。在新设备上首次运行时，需要初始化数据库。

---

## 🚀 快速初始化

### 方式 1：自动初始化（推荐）

后端启动时会**自动创建**数据库和表结构，无需手动操作。

```bash
cd backend
python run_offerpilot.py
```

后端会自动：
1. 检查 `data/` 目录是否存在，不存在则创建
2. 检查数据库文件是否存在，不存在则创建
3. 初始化所有必要的表结构

### 方式 2：手动初始化

如果需要在启动前初始化数据库：

```bash
cd backend
python init_database.py
```

**输出示例**：
```
Initializing database at: data/offerpilot.db
✅ Database schema initialized successfully!

Tables created:
  - interview_commands (Event Sourcing)
  - interview_checkpoints
  - interview_session_events
  - interview_sessions
  - interview_session_cursors
  - interview_model_invocations
  - interview_store_migrations

Current data: 0 commands stored
```

---

## 📊 数据库结构

### 核心表

| 表名 | 用途 | 说明 |
|------|------|------|
| `interview_commands` | 命令存储 | Event Sourcing 模式，记录所有操作 |
| `interview_checkpoints` | 面试快照 | 保存面试状态的快照 |
| `interview_sessions` | 会话管理 | 面试会话记录 |
| `interview_session_events` | 会话事件 | 会话相关的事件流 |
| `interview_session_cursors` | 游标位置 | 会话读取位置 |
| `interview_model_invocations` | LLM 调用 | 记录 LLM API 调用和 token 使用 |
| `interview_store_migrations` | 版本管理 | 数据库 schema 版本跟踪 |

### Event Sourcing 设计

**interview_commands 表结构**：
```sql
CREATE TABLE interview_commands (
    id TEXT PRIMARY KEY,                    -- 命令 ID
    principal_id TEXT NOT NULL DEFAULT '',  -- 用户 ID
    session_id TEXT NOT NULL,               -- 会话 ID
    action TEXT NOT NULL,                   -- 操作类型 (start/answer/report)
    idempotency_key TEXT NOT NULL,         -- 幂等性键
    subject_id TEXT NOT NULL DEFAULT '',    -- 操作主体 ID
    request_hash TEXT NOT NULL,             -- 请求哈希
    status TEXT NOT NULL,                   -- 状态 (pending/running/succeeded/failed)
    result_json BLOB,                       -- 结果 JSON
    error_json BLOB,                        -- 错误 JSON
    created_at_ms INTEGER NOT NULL,         -- 创建时间戳（毫秒）
    updated_at_ms INTEGER NOT NULL          -- 更新时间戳（毫秒）
);
```

**优势**：
- ✅ 完整的操作审计日志
- ✅ 可重放历史状态
- ✅ 幂等性保证（防重复提交）
- ✅ 便于调试和分析

---

## 🔧 配置数据库路径

### 环境变量配置

编辑 `backend/.env`：

```bash
# 数据库路径（相对于 backend/ 目录）
OFFERPILOT_DB_PATH=data/offerpilot.db
```

### 其他路径示例

```bash
# 使用绝对路径
OFFERPILOT_DB_PATH=/var/lib/offerpilot/db.sqlite

# 使用不同的数据目录
OFFERPILOT_DB_PATH=../storage/offerpilot.db

# 使用内存数据库（测试用，重启后数据丢失）
OFFERPILOT_DB_PATH=:memory:
```

---

## 📋 新设备部署检查清单

### 1. 创建数据目录

```bash
cd backend
mkdir -p data
```

### 2. 设置权限

```bash
# 确保数据目录可写
chmod 755 data
```

### 3. 初始化数据库（可选）

```bash
# 手动初始化
python init_database.py

# 或者直接启动后端（自动初始化）
python run_offerpilot.py
```

### 4. 验证数据库

```bash
# 检查数据库文件
ls -lh data/

# 查看表结构
sqlite3 data/offerpilot.db ".tables"

# 检查版本
sqlite3 data/offerpilot.db "SELECT version FROM interview_store_migrations;"
```

---

## 🔄 数据迁移

### 从 Go 版本迁移

Go 版本和 Python 版本的数据库结构**基本兼容**，但有细微差异。

#### 兼容的表
- ✅ `interview_commands` - 完全兼容
- ✅ `interview_checkpoints` - 完全兼容
- ✅ `interview_sessions` - 完全兼容

#### 迁移步骤

**方式 1：直接复制（如果结构兼容）**

```bash
# 1. 停止两边的服务
# 2. 复制数据库文件
cp OfferPilot/data/offerpilot.db \
   deerflow2.0-enhanced/backend/data/offerpilot.db

# 3. 启动 Python 后端
cd deerflow2.0-enhanced/backend
python run_offerpilot.py
```

**方式 2：导出导入（推荐）**

```bash
# 1. 从 Go 版本导出数据
sqlite3 OfferPilot/data/offerpilot.db .dump > offerpilot_export.sql

# 2. 检查并编辑 SQL（如有需要）
# 3. 导入到 Python 版本
sqlite3 deerflow2.0-enhanced/backend/data/offerpilot.db < offerpilot_export.sql
```

### 注意事项

⚠️ **迁移前建议**：
1. 备份原数据库
2. 在测试环境先验证
3. 检查数据完整性

---

## 🧹 数据库维护

### 清理测试数据

```bash
# 删除所有面试数据（保留表结构）
sqlite3 data/offerpilot.db "DELETE FROM interview_commands;"
sqlite3 data/offerpilot.db "DELETE FROM interview_checkpoints;"
sqlite3 data/offerpilot.db "DELETE FROM interview_sessions;"
```

### 重建数据库

```bash
# 删除旧数据库
rm data/offerpilot.db

# 重新初始化
python init_database.py
```

### 数据库备份

```bash
# 创建备份
sqlite3 data/offerpilot.db ".backup data/offerpilot_backup_$(date +%Y%m%d).db"

# 或使用 cp
cp data/offerpilot.db data/offerpilot_backup_$(date +%Y%m%d).db
```

### 数据库压缩

SQLite 使用 WAL 模式后，数据库文件可能变大：

```bash
# 压缩数据库（回收空间）
sqlite3 data/offerpilot.db "VACUUM;"

# 检查优化
sqlite3 data/offerpilot.db "PRAGMA optimize;"
```

---

## 📊 监控和统计

### 查看数据量

```bash
sqlite3 data/offerpilot.db <<EOF
SELECT 
  (SELECT COUNT(*) FROM interview_commands) as commands,
  (SELECT COUNT(*) FROM interview_checkpoints) as interviews,
  (SELECT COUNT(*) FROM interview_sessions) as sessions,
  (SELECT COUNT(*) FROM interview_model_invocations) as llm_calls;
EOF
```

### 查看数据库大小

```bash
# 文件大小
ls -lh data/offerpilot.db

# SQLite 内部统计
sqlite3 data/offerpilot.db "PRAGMA page_count; PRAGMA page_size;"
```

### 查看最近的面试

```bash
sqlite3 data/offerpilot.db <<EOF
SELECT 
  session_id,
  action,
  status,
  datetime(created_at_ms/1000, 'unixepoch') as created_at
FROM interview_commands
ORDER BY created_at_ms DESC
LIMIT 10;
EOF
```

---

## 🐛 故障排查

### 问题 1: 数据库文件权限错误

**错误**: `sqlite3.OperationalError: unable to open database file`

**解决**:
```bash
# 检查权限
ls -l data/offerpilot.db

# 修复权限
chmod 644 data/offerpilot.db
chmod 755 data/
```

### 问题 2: 数据库已锁定

**错误**: `database is locked`

**原因**: 另一个进程正在使用数据库

**解决**:
```bash
# 检查是否有多个后端进程
ps aux | grep run_offerpilot

# 停止旧进程
kill $(cat /tmp/offerpilot-python.pid)

# 删除 WAL 文件（确保没有进程在运行）
rm data/offerpilot.db-wal data/offerpilot.db-shm
```

### 问题 3: 表结构不存在

**错误**: `no such table: interview_commands`

**解决**:
```bash
# 重新初始化数据库
python init_database.py
```

### 问题 4: 数据损坏

**错误**: `database disk image is malformed`

**解决**:
```bash
# 1. 尝试修复
sqlite3 data/offerpilot.db "PRAGMA integrity_check;"

# 2. 如果无法修复，从备份恢复
cp data/offerpilot_backup.db data/offerpilot.db

# 3. 如果没有备份，导出可读取的数据
sqlite3 data/offerpilot.db .dump > recovery.sql
mv data/offerpilot.db data/offerpilot_corrupted.db
sqlite3 data/offerpilot.db < recovery.sql
```

---

## 📚 相关文档

- [部署指南](../DEPLOYMENT_GUIDE.md) - 完整部署流程
- [Python 技术文档](../docs/python-version.md) - 技术架构说明
- [快速开始](../README.md#快速开始) - 快速入门

---

## 🎯 总结

### 新设备部署

1. ✅ 创建 `backend/data/` 目录
2. ✅ 配置 `.env` 文件中的数据库路径
3. ✅ 启动后端（自动初始化）或手动运行 `init_database.py`
4. ✅ 验证数据库创建成功

### 数据迁移

- 可以从 Go 版本复制或导出/导入数据
- 建议先在测试环境验证
- 记得备份原数据

### 日常维护

- 定期备份数据库
- 监控数据库大小
- 必要时执行 VACUUM 压缩

---

**数据库已经准备就绪，可以开始使用 OfferPilot 了！** 🎉
