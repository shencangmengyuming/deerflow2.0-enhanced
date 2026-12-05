# OfferPilot Python Backend - Docker 部署指南

## 🚀 快速开始

### 一键部署

```bash
# 1. 构建镜像
./deploy-offerpilot.sh build

# 2. 启动服务
./deploy-offerpilot.sh up

# 3. 查看状态
./deploy-offerpilot.sh status

# 4. 查看日志
./deploy-offerpilot.sh logs
```

---

## 📦 部署文件

| 文件 | 说明 |
|------|------|
| `Dockerfile.offerpilot` | Python 后端 Docker 镜像 |
| `docker-compose.offerpilot.yml` | Docker Compose 配置 |
| `nginx.conf` | Nginx 反向代理配置 |
| `deploy-offerpilot.sh` | 一键部署脚本 |

---

## 🛠️ 部署方式

### 方式 1: 使用部署脚本（推荐）

```bash
# 构建镜像
./deploy-offerpilot.sh build

# 启动服务（包含 Nginx）
./deploy-offerpilot.sh up

# 查看日志
./deploy-offerpilot.sh logs

# 查看状态
./deploy-offerpilot.sh status

# 测试 API
./deploy-offerpilot.sh test

# 停止服务
./deploy-offerpilot.sh down

# 重启服务
./deploy-offerpilot.sh restart

# 清理数据
./deploy-offerpilot.sh clean

# 进入容器
./deploy-offerpilot.sh shell
```

### 方式 2: 使用 Docker Compose

```bash
# 启动服务
docker-compose -f docker-compose.offerpilot.yml up -d

# 查看日志
docker-compose -f docker-compose.offerpilot.yml logs -f

# 停止服务
docker-compose -f docker-compose.offerpilot.yml down

# 重启服务
docker-compose -f docker-compose.offerpilot.yml restart
```

### 方式 3: 使用 Docker 命令

```bash
# 构建镜像
docker build -f Dockerfile.offerpilot -t offerpilot-python:latest .

# 运行容器
docker run -d \
  --name offerpilot-python \
  -p 8081:8081 \
  -e OFFERPILOT_REQUIRE_AUTH=false \
  -e OFFERPILOT_API_KEY=your-secret-key \
  -v offerpilot-data:/app/data \
  offerpilot-python:latest

# 查看日志
docker logs -f offerpilot-python

# 停止容器
docker stop offerpilot-python

# 删除容器
docker rm offerpilot-python
```

---

## 🔧 配置

### 环境变量

在 `docker-compose.offerpilot.yml` 中配置：

```yaml
environment:
  # Server
  - OFFERPILOT_HOST=0.0.0.0
  - OFFERPILOT_PORT=8081

  # Auth (生产环境务必修改)
  - OFFERPILOT_REQUIRE_AUTH=true
  - OFFERPILOT_API_KEY=your-secret-key-here

  # Database
  - OFFERPILOT_DB_PATH=/app/data/offerpilot.db

  # LLM
  - OFFERPILOT_MODEL_PROVIDER=deerflow
  - OFFERPILOT_DEFAULT_MODEL=gpt-4

  # CORS
  - OFFERPILOT_ALLOWED_ORIGINS=["http://localhost:3000"]
```

### 数据持久化

数据存储在 Docker volume 中：

```bash
# 查看 volume
docker volume ls | grep offerpilot

# 备份数据
docker run --rm -v offerpilot-data:/data -v $(pwd):/backup alpine \
  tar czf /backup/offerpilot-backup.tar.gz -C /data .

# 恢复数据
docker run --rm -v offerpilot-data:/data -v $(pwd):/backup alpine \
  tar xzf /backup/offerpilot-backup.tar.gz -C /data
```

---

## 🌐 访问服务

### 直接访问（端口 8081）

```bash
# API 端点
http://localhost:8081/api/interview

# API 文档
http://localhost:8081/docs

# 健康检查
http://localhost:8081/health
```

### 通过 Nginx（端口 80）

```bash
# API 端点
http://localhost/api/interview

# 健康检查
http://localhost/health

# API 文档
http://localhost/docs
```

---

## 🧪 测试

### 自动化测试

```bash
./deploy-offerpilot.sh test
```

### 手动测试

```bash
# 1. Health check
curl http://localhost:8081/health

# 2. Create session
curl -X POST http://localhost:8081/api/session

# 3. Start interview
curl -X POST http://localhost:8081/api/interview \
  -H "Content-Type: application/json" \
  -d '{
    "action": "start",
    "config": {
      "focus": "mixed",
      "difficulty": "medium",
      "questionCount": 3,
      "language": "zh",
      "feedbackMode": "immediate"
    },
    "materials": {
      "jd": "Looking for backend engineer...",
      "resume": "5 years experience..."
    }
  }'

# 4. With auth (if enabled)
curl -X POST http://localhost:8081/api/interview \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your-secret-key" \
  -d '{...}'
```

---

## 🔒 生产环境配置

### 1. 启用认证

修改 `docker-compose.offerpilot.yml`:

```yaml
environment:
  - OFFERPILOT_REQUIRE_AUTH=true
  - OFFERPILOT_API_KEY=复杂的随机密钥
```

生成随机密钥：

```bash
openssl rand -hex 32
```

### 2. 配置 HTTPS

使用 Let's Encrypt + Nginx:

```bash
# 安装 certbot
sudo apt-get install certbot python3-certbot-nginx

# 获取证书
sudo certbot --nginx -d api.yourdomain.com

# 自动续期
sudo certbot renew --dry-run
```

修改 `nginx.conf` 添加 SSL 配置。

### 3. 配置日志

添加到 `docker-compose.offerpilot.yml`:

```yaml
logging:
  driver: "json-file"
  options:
    max-size: "10m"
    max-file: "3"
```

### 4. 资源限制

```yaml
deploy:
  resources:
    limits:
      cpus: '2.0'
      memory: 2G
    reservations:
      cpus: '1.0'
      memory: 1G
```

---

## 🔍 监控和维护

### 健康检查

```bash
# 自动健康检查（已配置）
docker inspect offerpilot-python | grep -A 10 Health

# 手动检查
curl http://localhost:8081/health
```

### 查看日志

```bash
# 实时日志
./deploy-offerpilot.sh logs

# 或
docker-compose -f docker-compose.offerpilot.yml logs -f

# 只看最近 100 行
docker logs --tail 100 offerpilot-python
```

### 性能监控

```bash
# 查看资源使用
docker stats offerpilot-python

# 查看详细信息
docker inspect offerpilot-python
```

---

## 🐛 故障排查

### 容器无法启动

```bash
# 查看日志
docker logs offerpilot-python

# 检查配置
docker-compose -f docker-compose.offerpilot.yml config

# 重新构建
./deploy-offerpilot.sh build
./deploy-offerpilot.sh up
```

### 端口冲突

```bash
# 检查端口占用
lsof -i :8081
netstat -tuln | grep 8081

# 修改端口
# 编辑 docker-compose.offerpilot.yml
ports:
  - "8082:8081"  # 改为 8082
```

### 数据库问题

```bash
# 进入容器
./deploy-offerpilot.sh shell

# 检查数据库
ls -lh /app/data/
sqlite3 /app/data/offerpilot.db ".tables"
```

### 权限问题

```bash
# 检查数据目录权限
docker exec offerpilot-python ls -la /app/data

# 修复权限
docker exec offerpilot-python chown -R nobody:nogroup /app/data
```

---

## 🔄 更新部署

### 更新代码

```bash
# 1. 拉取最新代码
git pull

# 2. 重新构建
./deploy-offerpilot.sh build

# 3. 重启服务
./deploy-offerpilot.sh restart
```

### 滚动更新（零停机）

```bash
# 1. 构建新镜像
docker build -f Dockerfile.offerpilot -t offerpilot-python:v2 .

# 2. 启动新容器
docker run -d --name offerpilot-python-v2 \
  -p 8082:8081 \
  -e OFFERPILOT_DB_PATH=/app/data/offerpilot.db \
  -v offerpilot-data:/app/data \
  offerpilot-python:v2

# 3. 切换 Nginx 上游
# 编辑 nginx.conf，改为 offerpilot-python-v2:8081
# 重载 Nginx: docker exec nginx nginx -s reload

# 4. 停止旧容器
docker stop offerpilot-python
docker rm offerpilot-python
```

---

## 📊 性能优化

### 1. 使用生产 WSGI 服务器

在 `Dockerfile.offerpilot` 中：

```dockerfile
# 安装 gunicorn
RUN pip install gunicorn

# 修改 CMD
CMD ["gunicorn", "app.offerpilot.api.app:app", \
     "--workers", "4", \
     "--worker-class", "uvicorn.workers.UvicornWorker", \
     "--bind", "0.0.0.0:8081", \
     "--timeout", "300"]
```

### 2. 启用缓存

修改 `nginx.conf`:

```nginx
# 添加缓存配置
proxy_cache_path /var/cache/nginx levels=1:2 keys_zone=api_cache:10m max_size=100m;

location /api/ {
    proxy_cache api_cache;
    proxy_cache_valid 200 1m;
    proxy_cache_key "$request_uri";
    # ...
}
```

### 3. 连接池优化

修改 `nginx.conf`:

```nginx
upstream offerpilot_python {
    server offerpilot-python:8081 max_fails=3 fail_timeout=30s;
    keepalive 32;
}
```

---

## 🎯 与 Go 版本对比

| 特性 | Go 版本 | Python 版本 |
|------|---------|-------------|
| Docker 镜像 | ✅ | ✅ |
| Docker Compose | ✅ | ✅ |
| Nginx 反向代理 | ✅ | ✅ |
| 健康检查 | ✅ | ✅ |
| 数据持久化 | ✅ | ✅ |
| 一键部署脚本 | ✅ | ✅ |
| 生产就绪 | ✅ | ✅ |

**部署方式完全对等！** ✅

---

## 📝 总结

Python 后端现在支持：

✅ **Dockerfile** - 生产级镜像  
✅ **Docker Compose** - 一键编排  
✅ **Nginx 反向代理** - 负载均衡 + 限流  
✅ **一键部署脚本** - 简化运维  
✅ **健康检查** - 自动重启  
✅ **数据持久化** - Volume 管理  
✅ **生产配置** - 认证 + HTTPS + 监控

**完全对标 Go 版本的 Docker 部署！** 🎉
