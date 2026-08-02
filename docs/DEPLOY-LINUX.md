# Linux 本地部署

> 适合 Linux 服务器/开发机直接运行（非 Docker）。NAS 场景推荐用 Docker（见 DEPLOY-DOCKER.md）。

## 前置条件

- **Python 3.11+**
- **PostgreSQL 16 + pgvector**
- **AUTOSAR PDF 文档**

## 步骤

### 1. 克隆/复制工程

```bash
cd /path/to/projects
# 假设 knowlight 已复制到此处
cd knowlight
```

### 2. 虚拟环境 + 依赖

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
```

### 3. 配置环境变量

```bash
cp .env.example .env  # 或直接编辑 .env
```

编辑 `.env`：
```env
DEEPSEEK_API_KEY=sk-你的实际key
AUTOSAR_DOC_DIR=/path/to/autosar-pdfs
```

### 4. 恢复知识库数据（从工程内 backup/）

工程自带 `knowledge_bases/backup/migration_backup.dump`（1.6GB，跨平台数据备份）：

```bash
# 建库建用户 + pgvector 扩展（如步骤「PostgreSQL 准备」未做）
# 完整恢复（约 15-30 分钟）：migration_backup.dump 已内含 UNIQUE 约束 + 3 个 HNSW 索引，
# 完整 pg_restore 自动重建，无需手动建索引/补约束。
# 注意：不要加 --clean -j（并行+先删后建会在同名索引死锁，见 PROJECT_STATE.md 坑#2）。
pg_restore -U graphrag -d graphrag --no-owner --no-acl \
    knowledge_bases/backup/migration_backup.dump

# 兜底：补 UNIQUE 约束（旧版 dump 缺则补；新版已含，此步幂等无操作）
psql -U graphrag -d graphrag -f tools/fix_lightrag_unique_constraints.sql
```

### 5. 验证

```bash
python scripts/query_kb.py --kb autosar_r25_11 "Com 模块的作用是什么"
```

### 6. 后台运行 API（systemd 或 screen）

```bash
# screen 方式（简单）
screen -S knowlight
python -m knowlight.api.server
# Ctrl+A D 分离

# 或 nohup
nohup python -m knowlight.api.server > api.log 2>&1 &
```

### 7. 增量构建

```bash
export AUTOSAR_DOC_DIR=/path/to/autosar-pdfs
python scripts/build_kb.py --kb autosar_r25_11
```

## PostgreSQL 准备（如需新装）

```bash
# Ubuntu/Debian
sudo apt install postgresql-16 postgresql-16-pgvector
sudo -u postgres createuser graphrag -P  # 密码设为 graphrag123
sudo -u postgres createdb graphrag -O graphrag
sudo -u postgres psql graphrag -c "CREATE EXTENSION vector;"

# 验证
psql -U graphrag -h localhost graphrag -c "SELECT extversion FROM pg_extension WHERE extname='vector';"
```

## 常见问题

| 问题 | 解决 |
|---|---|
| `torch` 安装慢/失败 | requirements.txt 已配 CPU 版（`torch==2.12.0+cpu` + extra-index-url）。若仍失败，检查网络能否访问 `download.pytorch.org` |
| `asyncpg` 编译失败 | `sudo apt install python3-dev libpq-dev` |
| 权限错误 | `chown -R $USER:$USER knowledge_bases/ models/` |
| 中文乱码 | 确认 `PYTHONIOENCODING=utf-8`（.env 已设） |
