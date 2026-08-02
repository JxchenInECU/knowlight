# Docker 部署

> 最省心的部署方式，一键启动 PostgreSQL + API + WebUI。

## 架构

```
Docker Compose 启动 3 个服务：
┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐
│  postgres:pg16  │◄────│  knowlight API  │◄────│  Open WebUI     │
│  + pgvector     │     │  (FastAPI:8000) │     │  (浏览器:3000)  │
└─────────────────┘     └─────────────────┘     └─────────────────┘
                              │
                              ├─ knowledge_bases/ (数据 + PG data)
                              ├─ models/ (BGE-M3, 约 4.3GB)
                              └─ /data/ = datasets/ (所有知识库的资料)
                                    ├─ autosar_r25_11/*.pdf
                                    ├─ iso26262/*.pdf
                                    └─ <kb_name>/*
```

## 端口

| 端口 | 服务 | 说明 |
|---|---|---|
| 8000 | knowlight API | OpenAI 兼容接口 |
| 3000 | Open WebUI | 浏览器访问 |
| 5434 | PostgreSQL | 宿主机调试用（映射到 PG 5432） |

## 步骤

### 1. 配置环境变量

```bash
cd knowlight
cp .env.example .env  # 或直接编辑 .env
```

编辑 `.env`，**至少填 `DEEPSEEK_API_KEY`**：
```env
DEEPSEEK_API_KEY=sk-你的实际key
DEFAULT_KB=autosar_r25_11
# DATA_DIR 留空则用工程内 datasets/ 目录；也可指向外部路径：
# DATA_DIR=/vol1/data/knowlight-datasets
# MODELS_DIR=/path/to/models         # 模型路径（留空用默认）
```

资料放在 `datasets/` 下按知识库名分子目录：
```bash
mkdir -p datasets/autosar_r25_11 datasets/iso26262
# 把资料放到对应子目录（PDF 或其它格式）
cp /path/to/autosar-pdfs/*.pdf datasets/autosar_r25_11/
```
compose 会把 `datasets/` 挂载到容器 `/data`，各库的 `XXX_DOC_DIR` 指向 `/data/<kb_name>`。

### 2. 准备数据（首次，二选一）

**方案 A：自动从 backup 恢复（推荐，零操作）**

工程自带 `knowledge_bases/backup/migration_backup.dump`（1.6GB 跨平台数据备份）。
直接启动即可，api 容器 entrypoint.sh 会自动：

1. 等 postgres 健康
2. 探测 `lightrag_doc_status` 表 → 不存在（空库）才恢复
3. `pg_restore`（完整恢复，含数据 + 索引 + 约束；不限制 section、不并行，避免死锁）
4. 兜底补 UNIQUE 约束（`tools/fix_lightrag_unique_constraints.sql`；新版 dump 已含约束，此步幂等无操作）

→ **已有数据时绝不覆盖**，可安全反复 `docker compose up -d`。
→ migration_backup.dump 已内含 UNIQUE 约束 + 3 个 HNSW 索引，完整恢复自动重建，**无需手动建索引/补约束**（HNSW 构建约 15-30 分钟，属正常）。

**方案 B：全新构建（不恢复历史数据）**

把 PDF 放到 `DATA_DIR/<kb_name>/` 子目录，让 entrypoint 跳过自动恢复（两种方式任选）：
- 把 dump 移到 `backup/` 外的临时位置（如 `knowledge_bases/migration_backup.dump.bak`），构建完可放回
- 或直接删除 `knowledge_bases/backup/migration_backup.dump`（不可逆，谨慎）

然后通过 API 构建：
```bash
# 确保 PDF 在正确位置
ls $DATA_DIR/autosar_r25_11/*.pdf

# 启动服务
docker compose up -d

# 通过 API 触发构建（推荐，BGE-M3 复用，不额外占内存）
curl -X POST http://localhost:8000/v1/build \
    -H "Content-Type: application/json" \
    -d '{"kb":"autosar_r25_11"}'

# 或用 docker exec 构建
docker compose exec api \
    python scripts/build_kb.py --kb autosar_r25_11
```

### 3. 启动服务

```bash
docker compose up -d --build
```

首次构建镜像约 10 分钟（装 torch CPU 版较慢）。
启动后看日志可确认数据是否自动恢复：`docker compose logs api | grep entrypoint`。

### 4. 验证

```bash
# API 健康
curl http://localhost:8000/health

# 列出知识库
curl http://localhost:8000/v1/models

# 查询
curl -X POST http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"autosar_r25_11","messages":[{"role":"user","content":"Com模块的作用"}]}'
```

浏览器访问 `http://localhost:3000` → Open WebUI。
首次注册的用户自动成为管理员。在设置里添加 OpenAI 连接：
- URL: `http://api:8000/v1`
- Key: 任意（填 `not-needed`）

### 5. 日常操作

```bash
# 查看日志
docker compose logs -f api

# 进入容器
docker compose exec api bash

# 容器内查询
docker compose exec api \
    python scripts/query_kb.py --kb autosar_r25_11 "问题"

# 增量构建（加新 PDF 后）—— 方式 A：docker exec（会额外加载一份 BGE-M3）
docker compose exec api \
    python scripts/build_kb.py --kb autosar_r25_11

# 增量构建 —— 方式 B（推荐）：通过 API 构建（BGE-M3 复用，不额外占内存）
# 构建在后台异步进行，不阻塞已有知识库的查询
curl -X POST http://localhost:8000/v1/build \
    -H "Content-Type: application/json" \
    -d '{"kb":"autosar_r25_11"}'
# 查进度
curl "http://localhost:8000/v1/build/status?kb=autosar_r25_11"

# 构建新知识库（查询 autosar 的同时构建 iso26262，互不干扰）
curl -X POST http://localhost:8000/v1/build \
    -H "Content-Type: application/json" \
    -d '{"kb":"iso26262"}'

# 重启 API（改了代码后）
docker compose restart api
```

> **方式 A vs B**：方式 B（API 构建）复用已加载的 BGE-M3，不额外占 4.3GB 内存，
> 且构建期间其它知识库查询不受影响。方式 A 会启动独立进程，加载第二份 BGE-M3。


## HNSW 索引（可选，仅兜底用）

entrypoint.sh 用完整 `pg_restore` 恢复，**会自动重建 3 个 HNSW 向量索引**（dump 内已含），无需手动建。

仅在以下情况手动建（兜底）：用的是旧版 dump（缺索引定义），或完整恢复时索引构建被中断。判断是否需要：查 `pg_indexes`，若无 `hnsw` 索引则补建：

```bash
# 检查是否已有 HNSW 索引
docker exec knowlight-postgres psql -U graphrag -d graphrag -tAc \
    "SELECT count(*) FROM pg_indexes WHERE indexdef LIKE '%hnsw%';"
# 输出 3 = 已有，无需建；输出 0 = 需手动建：

docker exec knowlight-postgres psql -U graphrag -d graphrag -c "SET maintenance_work_mem='2097151'; \
    CREATE INDEX IF NOT EXISTS idx_lightrag_vdb_chunks_bge_m3_1024d_hnsw_cosine ON lightrag_vdb_chunks_bge_m3_1024d USING hnsw (content_vector vector_cosine_ops) WITH (m=16, ef_construction=64); \
    CREATE INDEX IF NOT EXISTS idx_lightrag_vdb_entity_bge_m3_1024d_hnsw_cosine ON lightrag_vdb_entity_bge_m3_1024d USING hnsw (content_vector vector_cosine_ops) WITH (m=16, ef_construction=64); \
    CREATE INDEX IF NOT EXISTS idx_lightrag_vdb_relation_bge_m3_1024d_hnsw_cosine ON lightrag_vdb_relation_bge_m3_1024d USING hnsw (content_vector vector_cosine_ops) WITH (m=16, ef_construction=64);"
```

## 数据备份

```bash
# PG dump（更新工程内的 backup/migration_backup.dump）
docker exec knowlight-postgres pg_dump -U graphrag -Fc graphrag \
    > knowledge_bases/backup/migration_backup.dump.new

# 恢复（清空 PG data 后重启，entrypoint 会自动从 backup/ 恢复）
# 注意：当前用 bind mount（./knowledge_bases/.pg_data），不是 named volume，
# 所以用 rm 清空目录，docker volume rm 对 bind mount 无效。
docker compose down
rm -rf knowledge_bases/.pg_data/*                 # Linux
# Windows PowerShell: Remove-Item knowledge_bases/.pg_data/* -Recurse -Force
docker compose up -d
```

## 常见问题

| 问题 | 解决 |
|---|---|
| 镜像构建失败（网络） | 配置代理：compose 的 build args 加 `HTTP_PROXY` |
| PG 扩展缺失 | `docker exec knowlight-postgres psql -U graphrag -c "CREATE EXTENSION vector;"` |
| API 首次请求慢 | 正常，加载 BGE-M3 约 30s；设置 `DEFAULT_KB` 预加载 |
| 查询慢（恢复后） | 完整恢复已自动建 HNSW 索引；若慢，查 `pg_indexes` 确认 hnsw 索引数=3，缺失则手动补（见上方 HNSW 章节） |
| WebUI 连不上 API | 检查 `OPENAI_API_BASE_URLS` 指向 `http://api:8000/v1` |
| 磁盘不足 | `docker system prune`；PG 数据在 `knowledge_bases/.pg_data/` |
