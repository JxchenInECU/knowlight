# Agent.md

> **给下一个会话的 LLM 读的第一个文件。** 一页纸讲清这项目是什么、当前到哪了、怎么动手。
> 人看的文档在 `README.md`；深度背景在 `docs/PROJECT_STATE.md`。

## 这是什么项目

**knowlight** — 领域可插拔的 GraphRAG 知识库系统。基于 LightRAG，把领域文档（AUTOSAR 规范 PDF 等）解析成知识图谱，支持多知识库并存、增量构建、运行时选库。

- **数据全存在 PostgreSQL + pgvector**（不是文件存储）→ 没装 PG 就跑不了
- PG 数据备份在 `knowledge_bases/backup/migration_backup.dump`（1.6GB，跨平台通用，各平台恢复源）
- 当前唯一已构建的知识库：`autosar_r25_11`（AUTOSAR R25-11 CP+FO 规范）
- 技术栈：Python + LightRAG + DeepSeek API + BGE-M3 嵌入 + NetworkX 图

## 当前状态（截至上次会话）

```
✅ 已完成且验证通过
   - 工程代码全部就位（core/profiles/api/scripts/docs）
   - PostgreSQL 16 本地已装（localhost:5432，库名 graphrag）
   - pgvector 0.8.0 已编译安装（预编译副本在 tools/pgvector/prebuilt/）
   - 数据已恢复到本地 PG（autosar_r25_11：11/11 表，workspace=autosar_r25_11）
   - migration_backup.dump 2026-06 重新导出（内含 11 个 UNIQUE 约束 + 3 个 HNSW 索引定义）
   - 3 个 HNSW 向量索引已建（chunks/entity/relation）
   - 文件已就位（graphml 145MB + cache 54MB + glossary）
   - BGE-M3 模型已就位（约 4.3GB，knowlight/models/）
   - autosar_r25_11 端到端查询验证通过（"Com 模块的作用"返回专业答案）
   - iso26262 profile 已实现并经层1/2/3 验证调优（4 轮迭代，英文类型占比 ~30%→~5%，见 ISSUES #73）
   - iso26262 全套 12 PDF + glossary.json（103 条术语）已就位

⚠️ 关键事实（别踩坑）
   1. 本机 Python 是 3.14。engine.py 已移除 nest_asyncio（它在 3.14 破坏 asyncpg）。
      → 不要把 nest_asyncio 加回来，不要用 asyncio 嵌套 loop。
   2. 含 workspace 列的 11 张 lightrag 表都需 (workspace,id) UNIQUE 约束，否则 LightRAG 1.4.16
      upsert 报 "没有匹配ON CONFLICT说明的唯一约束"。**2026-06 重新导出的 migration_backup.dump
      已内含这些约束**，恢复即有，无需手动补。`tools/fix_lightrag_unique_constraints.sql` 作兜底
      （旧 dump 恢复后补约束，幂等），entrypoint.sh/DEPLOY 文档恢复后都会执行一次。
   3. HNSW 索引别用 pg_restore --clean -j 并行恢复（死锁）。
      用完整 pg_restore（不并行）即可，migration_backup.dump 已含 3 个 HNSW 索引定义，自动重建。
```

## 数据快照（部分已核对）

> 表名与 LightRAG 1.4.16 postgres_impl.py 一致。注意 full_entities/full_relations **不带 doc_ 前缀**。
> 行数标"—"的表未单独核对，从 LightRAG 表结构推断存在。

| 表 | 行数 | 说明 |
|---|---|---|
| lightrag_doc_status | 32585 | 文档处理状态（全 processed） |
| lightrag_doc_full | — | 文档全文 |
| lightrag_doc_chunks | — | 文档分块 |
| lightrag_full_entities | 32582 | 实体分组 |
| lightrag_full_relations | 21567 | 关系分组 |
| lightrag_vdb_entity_bge_m3_1024d | 95586 | 实体向量 |
| lightrag_vdb_relation_bge_m3_1024d | 161059 | 关系向量 |
| lightrag_vdb_chunks_bge_m3_1024d | 34572 | chunk 向量 |
| GraphML 节点/边 | 95586 / 161060 | NetworkX 图 |

workspace 字段全为 `autosar_r25_11`（无 phase2a_v2 残留）。"—" 表示未单独核对行数。

## 怎么动手

```cmd
:: 查询（会加载模型 ~30s + 调 API）
python scripts\query_kb.py --kb autosar_r25_11 "你的问题"
python scripts\query_kb.py --kb autosar_r25_11 --plain "..."      :: 纯文本输出
python scripts\query_kb.py --list                                  :: 列出知识库

:: 需要环境变量（query_kb.py 不自动读 .env）
set DEEPSEEK_API_KEY=sk-...    :: 见 .env 文件

:: 启动 API 服务
python -m knowlight.api.server   :: http://localhost:8000

:: 通过 API 构建新知识库（后台异步，不阻塞已有库查询，BGE-M3 复用不重复加载）
curl -X POST http://localhost:8000/v1/build -H "Content-Type: application/json" -d "{\"kb\":\"iso26262\"}"
curl "http://localhost:8000/v1/build/status?kb=iso26262"         :: 查构建进度
curl -X POST "http://localhost:8000/v1/build/cancel?kb=iso26262" :: 取消构建

:: 增量构建（加新 PDF 后，CLI 方式）
python scripts\build_kb.py --kb autosar_r25_11

:: build_kb 高级参数
python scripts\build_kb.py --kb autosar_r25_11 --toc fallback       :: 无书签PDF按页码降级
python scripts\build_kb.py --kb autosar_r25_11 --toc skip            :: 无书签PDF跳过（默认 auto 交互提示）
python scripts\build_kb.py --kb autosar_r25_11 --test-workspace      :: 构建到 <kb>_test 隔离空间（不污染生产）
python scripts\build_kb.py --kb autosar_r25_11 --benchmark 30        :: 小批量构建（层3 验证用）
python scripts\build_kb.py --kb autosar_r25_11 --full                :: 全量重建（清空 doc_status）

:: 新领域接入：分层验证 + 测试隔离详见 docs/NEW-DOMAIN-GUIDE.md §8（权威文档）
python scripts\dryrun_profile.py --kb autosar_r25_11                 :: 层1 纯解析（零成本）
python scripts\clean_test.py --kb autosar_r25_11                     :: 清理测试产物
```

**无书签 PDF 的处理**：AUTOSAR 官方 PDF 都带书签（`doc.get_toc()` 自动提取）。
扫描件/PPT 导出可能无书签——build 时 `--toc auto`（默认）会交互提示选择降级/跳过/中止。

**多知识库并发**：查询和构建可同时进行（workspace 隔离 + BGE-M3 复用），
详见下方「多知识库并发」章节和 `docs/NEW-DOMAIN-GUIDE.md §8`。

## PG 数据库管理

数据备份在 `knowledge_bases/backup/migration_backup.dump`（1.6GB，pg_dump -Fc 格式，跨平台通用）。
这是各平台恢复数据的**唯一来源**（不再依赖原始 lightrag 工程）。

**各平台 PG 来源 + 数据恢复**：
| 平台 | PG 来源 | 如何恢复数据 |
|---|---|---|
| Docker | `pgvector/pgvector:pg16` 镜像 | **自动**：api 容器 entrypoint.sh 检测空库时自动 pg_restore |
| Windows 本地 | 系统安装 PostgreSQL 16 + pgvector | 手动 pg_restore（见 DEPLOY-WIN11.md） |
| Linux 本地 | `apt install postgresql-16 postgresql-16-pgvector` | 手动 pg_restore（见 DEPLOY-LINUX.md） |

**Docker 部署（推荐，零操作恢复）**：
直接 `docker compose up -d`，api 容器首次启动时自动：
1. 等 postgres 健康
2. 探测 `lightrag_doc_status` 表是否存在 → 不存在（空库）才恢复
3. `pg_restore`（完整恢复，含数据+索引+约束；不并行避免死锁，约 15-30 分钟含 HNSW 构建）
4. 兜底补 UNIQUE 约束（`tools/fix_lightrag_unique_constraints.sql`；新 dump 已含，此步幂等无操作）
→ 已有数据时**绝不覆盖**，安全。

**本地部署手动恢复**（装好系统 PG + pgvector 后）：
```bash
# 建库建用户 + pgvector 扩展
psql -U postgres -c "CREATE USER graphrag WITH PASSWORD 'graphrag123';"
psql -U postgres -c "CREATE DATABASE graphrag OWNER graphrag;"
psql -U postgres -d graphrag -c "CREATE EXTENSION IF NOT EXISTS vector;"
# 完整恢复（migration_backup.dump 已含 UNIQUE 约束 + HNSW 索引，自动重建，无需手动建）
# 注意：不要加 --clean -j（并行死锁，见 PROJECT_STATE.md 坑#2）
pg_restore -U graphrag -d graphrag --no-owner --no-acl \
    knowledge_bases/backup/migration_backup.dump
# 兜底补 UNIQUE 约束（旧 dump 缺则补；新 dump 已含，幂等无操作）
psql -U graphrag -d graphrag -f tools/fix_lightrag_unique_constraints.sql
```

**⚠️ 关键约束**：
1. PG data（`.pg_data/`）**不跨平台直接复制**（物理二进制）。跨平台用 `backup/migration_backup.dump`：
   `pg_dump -Fc`（custom format）是逻辑格式，Win/Linux/Docker 通用。
2. 端口语义：本地系统 PG 默认 5432；Docker 容器内固定 5432、宿主机映射 5434。
   `.env` 的 `POSTGRES_PORT` 按实际 PG 端口配置。
3. `.pg_data/` 是 Docker PG 容器的运行时数据目录，恢复前必须为空（PG 初始化要求），
   所以 dump 放在 `backup/` 而非 `.pg_data/`。


## 多知识库并发（查询 + 构建同时进行）

API server 支持查询和构建并发：BGE-M3 跨知识库复用（只加载一份 4.3GB），
各知识库通过 workspace 隔离数据，互不干扰。

```
POST /v1/build          启动构建（后台异步，不阻塞查询）
GET  /v1/build/status   查构建进度（state/total/skipped/elapsed）
POST /v1/build/cancel   取消构建
```

构建通过 API 触发时（而非 docker exec 开第二个进程），BGE-M3 复用 API 已加载的实例，
不额外占内存。这是 Docker 部署下同时查询+构建的推荐方式。
engine.py 的 `abuild()` 是异步构建核心；`build()` 是 CLI 同步版本（内部调 abuild）。

详见 `docs/NEW-DOMAIN-GUIDE.md` §8 分层验证流程。

## 代码导航（改东西时看这里）

> 带注释的代码树（给 LLM 看）。人看的概览树见 `README.md`。
>
> ⚠️ **`docs_to_me/` 目录不需要阅读**。那是项目 owner 的个人查阅笔记（运行机制问答等），
> 与代码开发和 issue 修复无关。改代码时不要参考它。

```
knowlight/
├── knowlight/core/config.py      ← 全局配置 + PG 环境变量注入 + KBConfig
│   └─ 加载顺序：环境变量 > KB config.json > 默认值
├── knowlight/core/engine.py      ← Engine 类：build()/query()/_run_async()
│   └─ _run_async: 兼容 CLI(无loop→asyncio.run) 和 API(有loop→run_until_complete)
├── knowlight/core/parser.py      ← 通用 PDF 解析（接收 profile，领域无关）
├── knowlight/core/chunk.py       ← Chunk 数据类 + chunk_text
├── knowlight/profiles/base.py    ← Profile 抽象基类（接口契约）
├── knowlight/profiles/autosar.py ← AUTOSAR 实现（实体类型/prompt/正则全在这）
├── knowlight/profiles/__init__.py← REGISTRY + load_profile()
├── knowlight/api/server.py       ← FastAPI，model 字段选知识库
├── knowlight/cli.py              ← 统一 CLI 入口
├── knowledge_bases/<kb>/config.json  ← 每知识库的模型/检索参数
├── knowledge_bases/<kb>/rag_storage/ ← GraphML + 缓存（不在 PG 的部分）
├── knowledge_bases/backup/           ← migration_backup.dump（数据备份，各平台恢复源）
├── knowledge_bases/.pg_data/         ← Docker PG 容器运行时数据（恢复目标，需为空）
├── datasets/<kb>/                    ← 各领域原始资料（PDF 等，按知识库名分子目录）
├── tools/pgvector/                   ← pgvector 预编译文件（Win11 安装用）
├── models/bge-m3/                    ← BGE-M3 嵌入模型（4.3GB）
├── scripts/                      ← build_kb / query_kb / 验证工具
├── Dockerfile / docker-compose.yml / entrypoint.sh  ← Docker 部署（工程根）
└── .env / .env.example               ← 环境变量（实际配置 / 模板）
```

**加新领域**：新建 `knowlight/profiles/<name>.py` + 注册到 REGISTRY + 建 `knowledge_bases/<kb>/config.json`。core 层零改动。

**改查询行为**：`engine.py:query()` 和 `_select_model()`（flash/pro 分档逻辑）。

**改实体提取**：`profiles/autosar.py` 的 `EXTRACTION_SYSTEM_PROMPT` + `ENTITY_TYPES`。

## core 层工作流（数据怎么流）

core 的 4 个文件不是平级工具，而是一条**有向数据流**：`config → chunk → parser → engine`。
单独看每个文件没感觉，看数据怎么流过它们才理解设计。

### 分层与职责

```
config.py   配置层（无状态）   "用什么"：KBConfig / PG连接 / LLM API / 嵌入模型常量
chunk.py    数据结构层（无状态）"数据长什么样"：Chunk 类 + chunk_text 切分函数
parser.py   解析管线层（纯函数）"PDF怎么变chunk"：parse_pdf 主力，只参与构建
engine.py   引擎调度层（有状态）"chunk怎么变图谱/怎么查图谱"：唯一同时服务构建+查询
```

铁律：config 不 import 任何人；chunk 不 import 任何人；parser import chunk+profiles.base；
engine import config+chunk+profiles.base。**干净的有向无环图，无循环依赖。**

### 工作流 A：离线构建（PDF → 知识图谱）

```
build_kb.py --kb autosar_r25_11
  │
  ① config.load_kb_config()      → KBConfig（profile名/workspace/version/models）
  ② profiles.load_profile()      → Profile 实例（正则+实体类型+prompt）
  ③ parser.parse_pdf(每PDF, profile, version)    ← chunk.py 协作
       ├─ profile.parse_filename()      文件名识别（不匹配跳过）
       ├─ profile.is_special_layout()   特殊版式分支（如 PPT 导出）
       ├─ extract_sections_from_toc()   ★ TOC 自动提取（doc.get_toc()，无需预处理）
       ├─ 逐章节: clean_page_text → classify_content → chunk.chunk_text()
       └─ 产出 list[Chunk]   ← 整个系统的数据契约边界
  ④ engine.Engine(profile,kb_config).build(chunks)
       ├─ _ensure_rag()  创建 LightRAG 实例（注入 llm_func + embed_func）
       ├─ 增量检查：查 lightrag_doc_status 跳过已处理 chunk
       └─ rag.ainsert()   LLM提取实体 → BGE-M3向量化 → 写所有含 workspace 列的 PG 表
```

### 工作流 B：在线查询（问题 → 答案）

```
query_kb.py --kb autosar_r25_11 "Com 模块的作用"
  │
  ① config.load_kb_config() + profiles.load_profile()   （同构建）
  ② engine.Engine.aquery(question)        ★ 不经过 parser.py / chunk.py
       ├─ _preprocess_question()  实体链接（模块名/API名/别名归一，正则匹配）
       ├─ rag.aquery(only_need_context=True)   LightRAG 检索（向量+图谱），只要 context
       ├─ [Agentic] 若 retrieval.agentic.enabled=true:
       │    └─ _reflect_and_search() 循环（最多 max_rounds 次）
       │         LLM 反思(context+问题) → ENOUGH 结束 / SEARCH:关键词 补查
       ├─ _select_model(question, model_choice)  按 model_selection.default 选档
       └─ OpenAI 调用（profile.answer_system_prompt + context + question）
  → {answer, sources, model_used, context}
```

**models 档位**（config.json，4 个平级独立配置）：

| 档位 | 用途 | 默认模型 |
|---|---|---|
| `extraction` | 构建：实体提取 | deepseek-v4-flash |
| `answer_flash` | 查询：快速回答 | deepseek-v4-flash |
| `answer_pro` | 查询：深度回答 | deepseek-v4-pro |
| `reflect` | Agentic：反思是否补查 | deepseek-v4-flash |

每档可独立配 model/temperature/max_tokens/extra_kwargs（如 reasoning_effort）。
model_selection.default：`flash`/`pro`/`auto`（auto=问题>50字或含推理关键词→pro）。

### 跨文件的关键约定（易忽略但重要）

1. **Chunk 是唯一数据契约**：parser 填满 Chunk 所有字段，engine.build() 只用其中
   `content_for_rag` 和 `chunk_id` 两个字段。这就是 dryrun_profile.py 能成立的依据。
2. **Profile 是唯一领域注入点**：core 4 个文件无一个 import profiles.autosar，只依赖
   `profiles.base.Profile` 抽象。加新领域 core 零改动的根本原因。
3. **config.py 的环境变量注入是隐藏副作用**：模块加载时 setdefault 5 个 PG 变量
   （config.py:69-77），因为 LightRAG 后端直接读 os.environ。改 config.py 别删这段。
4. **engine._run_async() 是 Python 3.14 关键适配**：检测 loop 决定 asyncio.run 还是
   run_until_complete。刻意不用 nest_asyncio（3.14 上破坏 asyncpg）。
5. **engine.py 是唯一有状态的文件**：持有 _rag/_embedder/_chunk_metadata。其余 3 个
   都是无状态工具。改"查询行为/提取行为"的入口都在 engine.py。

### PDF 的 TOC 哪来的？

`doc.get_toc()`（PyMuPDF）直接读 PDF 内部书签（PDF 规范的原生 /Outlines 结构）。
AUTOSAR 官方 PDF 都带书签，**无需预处理**。仅扫描件/PPT 导出可能无书签——
这正是 `is_special_layout()`（Folie 检测）存在的意义，走按页码分块降级路径。

## 跨平台注意

- **Win11**：PG 要手装，pgvector 要编译（或用 tools/pgvector/prebuilt/ 复制）。见 docs/DEPLOY-WIN11.md
- **Linux**：`apt install postgresql-16 postgresql-16-pgvector`（pgvector 自带）
- **Docker**：docker-compose 自带 PG+pgvector，api 容器自动从 backup/ 恢复数据。见 docs/DEPLOY-DOCKER.md
- `backup/migration_backup.dump` 是跨平台的，本地部署各 pg_restore 一次即可

## 深度信息索引

| 想知道 | 去哪看 |
|---|---|
| **历史 issue 记录（改代码前先查，避免踩老坑）** | **`ISSUES.md`** |
| **core 4 个文件如何协作（数据怎么流）** | **本文档「core 层工作流」章节** |
| 数据备份在哪、怎么恢复、已知坑 | `docs/PROJECT_STATE.md` |
| 怎么部署到新机器 | `docs/DEPLOY-{WIN11,LINUX,DOCKER}.md` |
| **接入新领域知识库（写新 profile / 新 parser）** | **`docs/NEW-DOMAIN-GUIDE.md`** |
