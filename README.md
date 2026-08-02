# knowlight

> 领域可插拔的 GraphRAG 知识库系统 —— 基于 LightRAG，支持多知识库并存、增量构建、运行时选库。

> 🤖 **新会话的 AI agent**：先读 [`Agent.md`](Agent.md)（项目速览 + 当前状态 + 怎么动手），需要深度背景再读 [`docs/PROJECT_STATE.md`](docs/PROJECT_STATE.md)。

## 核心能力

| 能力 | 说明 |
|---|---|
| 🔌 **领域可插拔** | 每个知识库一个 `Profile`，core 层领域无关。加新领域只加一个文件 |
| 📈 **增量构建** | 在已有知识库上追加文档，自动去重，不重建 |
| 🆕 **全新构建** | 新建 workspace + profile 即可构建全新领域知识库 |
| 🔍 **运行时选库** | CLI `--kb` / API `model` 字段选择知识库，单查询、预留跨库 |
| 🐳 **三平台部署** | Win11 / Linux / Docker 统一 `.env` 驱动 |
| ♻️ **数据自带** | PG 备份随工程分发（`knowledge_bases/backup/`），各平台一键恢复 |

## 前置条件（必读）

> ⚠️ **所有数据（实体/关系/向量/文档状态）都存在 PostgreSQL 里**，必须先装好 PG。

| 组件 | 要求 | 各平台安装见 |
|---|---|---|
| **Python** | 3.11+（3.14 实测可用） | — |
| **PostgreSQL 16** | 必装，数据存储后端 | [DEPLOY-WIN11](docs/DEPLOY-WIN11.md) / [DEPLOY-LINUX](docs/DEPLOY-LINUX.md) |
| **pgvector 扩展** | 必装，向量检索依赖 | 同上（Win11 需编译，Linux/Docker 自带） |
| **DeepSeek API** | 查询/构建时调用 LLM | `.env` 填 `DEEPSEEK_API_KEY` |

> **Docker 最省事**（自带 PG + pgvector），Win11/Linux 本地部署需手动装 PG。详见 `docs/`。

## 快速开始

> **Docker 最省事**（自带 PG + pgvector，首次启动自动从 `backup/` 恢复数据）：
> ```bash
> docker compose up -d    # 首次启动 api 容器自动 pg_restore
> ```
> 本地部署（Win11/Linux）见 `docs/DEPLOY-*.md`，需先装 PG + pgvector 再手动 pg_restore。

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 配置环境变量
cp .env.example .env  # 或直接编辑 .env   # 填入 DEEPSEEK_API_KEY

# 3. 恢复数据到 PG（首次，完整恢复含索引+约束，约 15-30 分钟）
pg_restore -U graphrag -d graphrag --no-owner --no-acl \
    knowledge_bases/backup/migration_backup.dump
# 详见 docs/DEPLOY-{WIN11,LINUX}.md（含建库/建用户/兜底补约束的完整步骤）

# 4. 查询
python scripts/query_kb.py --kb autosar_r25_11 "Com 模块的作用是什么"
```

## 目录结构（概览，详细代码导航见 `Agent.md`）

```
knowlight/
├── knowlight/              # 主包
│   ├── core/               # 引擎/解析/配置（领域无关）
│   ├── profiles/           # 知识库定义（每个领域一个文件）
│   ├── api/                # Web 服务
│   └── cli.py              # 统一 CLI
├── knowledge_bases/        # 知识库数据与配置（含 backup/ 跨平台 dump + .pg_data/ 容器数据）
├── datasets/               # 各领域原始资料（PDF 等，按知识库名分子目录）
├── scripts/                # 构建/查询/验证脚本
├── tools/                  # pgvector 预编译扩展（Win11 安装用）
├── models/                 # 嵌入模型（BGE-M3, 4.3GB）
├── docs/                   # 文档
├── Dockerfile              # Docker 镜像构建
├── docker-compose.yml      # Docker Compose 编排
├── entrypoint.sh           # Docker 容器入口
└── .env / .env.example     # 环境变量（实际配置 / 模板）
```

## 添加新领域知识库

1. **定义 Profile**：新建 `knowlight/profiles/<name>.py`，在 REGISTRY 注册
2. **建知识库目录**：`knowledge_bases/<kb_name>/config.json` 指向该 profile
3. **放置资料**：`datasets/<kb_name>/` 下放 PDF 等资料，配置 `doc_dir_env`
4. **分层验证 + 正式构建**：详见 `docs/NEW-DOMAIN-GUIDE.md`（分层验证省 token，测试产物隔离）

> 接入流程、验证工具、测试隔离机制的权威说明在 `docs/NEW-DOMAIN-GUIDE.md`。

详见 `docs/` 下文档。

## Docker 日常维护（改了什么要不要重新构建）

**核心原则**：镜像里打包的是 Python 依赖 + 项目源码；通过 volume 挂载的东西改了不用重建。
实际上 `knowlight/` 和 `scripts/` 虽然被打进镜像，但被 volume **挂载覆盖**，所以改源码不用 `--build`，重启容器即可。

| 改了什么 | 要 `--build` 吗 | 怎么生效 |
|---|---|---|
| `knowlight/**/*.py`（源码） | ❌ 不用 | `restart api` |
| `scripts/*.py` | ❌ 不用 | 下次 `docker exec` 自动用新的 |
| `tools/*.sql`（PG 约束修复等） | ❌ 不用 | `restart api`（entrypoint 重新执行） |
| `knowledge_bases/*/config.json` | ❌ 不用 | `restart api` |
| `datasets/` 加/删 PDF | ❌ 不用 | 直接 `/v1/build` 构建 |
| `models/` 换模型 | ❌ 不用 | `restart api` |
| `.env`（API key 等） | ❌ 不用 | `restart api` |
| **`requirements.txt`（加/删依赖）** | ✅ **要** | `up -d --build` |
| **`Dockerfile` / `pyproject.toml`** | ✅ **要** | `up -d --build` |
| **`docker-compose.yml`** | ⚠️ 要 down/up | `down` && `up -d`（不用 --build） |

常用命令（compose 文件在工程根）：

```bash
# 改了源码/config/datasets → 重启 api（10 秒）
docker compose restart api

# 改了依赖 → 重新构建（几分钟）
docker compose up -d --build

# 改了 docker-compose.yml → down + up
docker compose down
docker compose up -d

# 看日志
docker compose logs -f api
```

## 架构

```
CLI / API
    │
    ▼
Engine (core/engine.py)  ←─ 接收 Profile + KBConfig
    │
    ├─ Profile (profiles/)     解析规则 + 实体类型 + prompt
    ├─ KBConfig (config.json)  模型参数 + 检索参数
    └─ LightRAG                PGKV + PGVector + NetworkX
```
