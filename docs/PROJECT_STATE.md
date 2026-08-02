# 项目状态档案

> 记录 knowlight 的数据来源、迁移历史、关键决策、已知坑。
> 新会话的 LLM 在需要理解"为什么当前是这样"时读此文件。
> 快速上手看 `Agent.md`；部署看 `DEPLOY-*.md`。

---

## ⚠️ 重要：原始 lightrag 迁移已废弃（2026-06-18）

**当前数据恢复方式**：工程自带 `knowledge_bases/backup/migration_backup.dump`（1.6GB，
pg_dump -Fc 跨平台格式）。各平台从此 dump 恢复，**不再依赖原始 `Z:\lightrag` 工程**：
- Docker：api 容器 entrypoint.sh 检测空库时**自动** pg_restore
- 本地（Win11/Linux）：手动 pg_restore（见 DEPLOY-*.md）

**已删除的迁移相关内容**（历史仅在此存档）：
- `scripts/migrate_from_lightrag.py`（从 lightrag 复制文件+模型+PG 改名的脚本）
- `knowlight migrate` CLI 子命令
- `.env` 的 `LIGHTRAG_SOURCE` 环境变量
- 所有 DEPLOY-*.md 里"从 lightrag 迁移"的章节

下方「数据来源与迁移历史」「迁移步骤」章节是**历史记录**，描述数据最初怎么来的，
仅作存档。当前部署不用再看。

---

## 起源（历史）

knowlight 早期从 `Z:\lightrag` 工程演化而来（lightrag 是 AUTOSAR GraphRAG 实现，领域硬编码散落各处，
workspace 用调试期遗留名 `phase2a_v2`）。现已完全独立：数据在 `backup/`，代码无 lightrag 残留。

knowlight 重构目标（全部达成）：
1. 数据**自带**（backup/ 随工程分发，不依赖外部工程）
2. 支持**增量构建**（加新文档到已有知识库）
3. 支持**全新领域构建**（ISO 26262 等）
4. 查询时**可选知识库**
5. 三平台部署（Win11/Linux/Docker）

---

## 数据来源与迁移历史（历史存档，当前不用）

### 原始数据有三个来源（重要！）

```
① Z:\lightrag\graphrag_dump.backup    (1.6GB, PG custom format)
   ← pg_dump 从某次构建后的 PG 导出（较晚的快照）
   ← 当前 knowlight 的数据来源 ✅

② Z:\lightrag\graphrag_dump.sql       (9.7GB, UTF-16 纯文本)
   ← 早期的 pg_dump，编码有问题，未使用

③ E:\code\LightRAG\tools\pgsql\data   (5.2GB, PG 16.8 便携版 data 目录)
   ← 较早的构建快照，与 ① 不是同一批数据
```

### ⚠️ ① 和 ③ 不是同一份数据

内容校验发现：`graphrag_dump.backup`（①）和原始 data 目录（③）虽然行数接近，但 `full_entities` 的 id 集合**完全不相交**——① 含 RS/FO 文档实体，③ 含 TPS/SWS 文档实体。

这说明它们是**两次不同构建阶段的快照**，不是迁移损坏。

**用户已决策：采用 ①（.backup）作为正式数据。** 理由：.backup 是较晚的构建，可能更完整。

如果将来需要 ③ 里的 TPS/SWS 文档实体，可从 E 盘 data 目录恢复成另一个 workspace 增量合并。

### 迁移步骤（历史，已完成；当前用 backup/ + entrypoint 自动恢复）

1. 本地安装 PG 16（winget，服务名 postgresql-x64-16，端口 5432）
2. 编译安装 pgvector 0.8.0（MSVC，源码在 tools/pgvector/）
3. 创建 graphrag 用户/库 + CREATE EXTENSION vector
4. `pg_restore --section=pre-data --section=data`（只导数据，不导索引）—— ⚠️ 这是**当时的旧做法**，
   当前推荐完整 `pg_restore`（新 dump 已含索引+约束，见坑#2/#3 现状说明）
5. `UPDATE` 11 张表 workspace 字段 phase2a_v2 → autosar_r25_11（事务包裹）
6. 手动 `CREATE INDEX` 3 个 HNSW 索引（带 `SET maintenance_work_mem`）
7. 复制文件（graphml/cache/glossary 到 knowledge_bases/autosar_r25_11/）
8. 复制模型（约 4.3GB BGE-M3 到 models/）

---

## 关键决策记录

| 决策 | 选择 | 理由 |
|---|---|---|
| 数据来源 | `.backup`（非原始 data） | 较晚构建，用户拍板 |
| workspace 名 | autosar_r25_11 | 替代 phase2a_v2 历史名 |
| 模型存放 | 直接复制 约 4.3GB（非符号链接） | knowlight 完全独立 |
| Profile 抽象 | 完整 dataclass + base.py | 未来 3+ 领域 |
| 配置粒度 | 每知识库独立 config.json | 各库独立调优 |
| 查询选库 | CLI --kb + API model 字段 | 兼容 Open WebUI |

---

## 已知坑与修复

### 1. nest_asyncio + Python 3.14 = asyncpg 崩溃
**现象**：`RuntimeError: Timeout should be used inside a task`
**根因**：nest_asyncio patch event loop 后，Python 3.14 的 `asyncio.timeout()` 要求在 Task 上下文内，被破坏。
**修复**：`engine.py` 移除 `nest_asyncio.apply()`，`_run_async` 改为检测 loop 决定用 `asyncio.run` 还是 `run_until_complete`。
**警示**：**不要把 nest_asyncio 加回来。** 原始 lightrag 用它是为了 Jupyter 嵌套，CLI/API 不需要。

### 2. HNSW 索引并行恢复死锁（历史，新 dump 已无此问题）
**现象**：早期 dump 用 `pg_restore --clean -j 4` 卡住，CREATE INDEX 死锁。
**根因**：早期 dump 里有同名索引的两套定义（带/不带 `_bge_m3_1024d` 后缀），`--clean`（先删后建）+ `-j`（并行）组合在索引重建时互相阻塞。
**修复**：分两步——先 `--section=data` 导数据，再手动 CREATE INDEX（只建带后缀的那套）。
**现状（已彻底解决）**：**2026-06 重新导出的 `migration_backup.dump` 已清理重复索引定义**，只剩一套正确的 HNSW 索引定义。完整 `pg_restore`（不加 `--clean`、不并行 `-j`）会自动重建它们，无死锁风险。无需 `--section` 限制，无需手动建索引。
**警示**：仍建议**别用 `pg_restore --clean -j`**（并行恢复的通用风险，非本 dump 特有）。完整非并行恢复即可。

### 3. lightrag 表缺 (workspace,id) UNIQUE 约束
**现象**：新知识库首次构建报 `没有匹配ON CONFLICT说明的唯一或者排除约束`（`asyncpg.exceptions.InvalidColumnReferenceError`），autosar 等历史库不受影响。
**根因**：LightRAG 1.4.16 所有 upsert 用 `ON CONFLICT (workspace,id) DO UPDATE/NOTHING`，要求 UNIQUE/PRIMARY KEY。早期 `migration_backup.dump` 恢复的 schema 里，含 workspace 列的 lightrag 表只有普通 btree 索引，缺 UNIQUE。历史库数据已写好不触发 upsert，所以长期未暴露；新建知识库首次 upsert 必现。
**修复（已彻底解决）**：2026-06 重新导出的 `migration_backup.dump` 已内含 11 个 `(workspace,id)` UNIQUE 约束，恢复即有，无需手动补。`tools/fix_lightrag_unique_constraints.sql` 作为兜底保留（旧版 dump 恢复后补约束，幂等），entrypoint.sh 和 DEPLOY 文档在恢复后都会执行一次（新版 dump 下无操作）。
**警示**：若使用 2026-06 之前的旧 dump，恢复后必须跑 `psql -f tools/fix_lightrag_unique_constraints.sql`，否则无法构建新知识库。

> **💡 dump 恢复说明（一图看懂）**：`backup/migration_backup.dump` 数据完整（autosar 95586 实体/161059 关系），2026-06 重新导出的版本已内含 11 个 `(workspace,id)` UNIQUE 约束 + 3 个 HNSW 向量索引定义。
>
> **恢复方式**：用完整 `pg_restore`（不加 `--clean`、不并行 `-j`），约 15-30 分钟（含 HNSW 构建）。完整恢复会自动重建约束和索引，**无需手动建索引/补约束**。
> - HNSW 构建较慢（entity 索引约 10-20 分钟）属正常，不要误以为卡死。
> - `tools/fix_lightrag_unique_constraints.sql` 仍会在恢复后执行一次作为兜底（新版 dump 下幂等无操作）。
>
> **旧 dump（2026-06 前）**：缺 UNIQUE 约束，恢复后必须跑 `psql -f tools/fix_lightrag_unique_constraints.sql`，否则无法构建新知识库（见坑#3）。

### 4. PG 环境变量
**现象**：`Storage implementation 'PGKVStorage' requires ... POSTGRES_USER`
**根因**：LightRAG 的 PG 后端直接读 os.environ，不经过 config。
**修复**：`core/config.py` 模块加载时用 `os.environ.setdefault` 注入 5 个 PG 变量。
**警示**：改 config.py 时保留这段 setdefault。

### 5. maintenance_work_mem 上限
**现象**：`SET maintenance_work_mem='2GB'` 报超出范围。
**根因**：该参数 int32，单位 KB，上限 2097151（≈2GB-1KB）。
**修复**：用 `'2097151'` 而非 `'2GB'`。

---

## 环境信息（当前机器）

| 组件 | 版本/位置 |
|---|---|
| Python | 3.14.4（注意：较新，asyncio 行为有变化） |
| PostgreSQL | 16.14（C:\Program Files\PostgreSQL\16，服务 postgresql-x64-16，端口 5432） |
| pgvector | 0.8.0（MSVC 14.50 编译） |
| torch | 2.12.0+cpu（CPU 版） |
| VS Build Tools | C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools（MSVC 14.50） |

> 原始 lightrag 工程（`Z:\lightrag`）和原始 PG data（`E:\code\LightRAG\...`）已不再依赖，
> 数据来源统一为 `knowledge_bases/backup/migration_backup.dump`。路径如存在仅作历史参考。

---

## 未决 / 可选事项

- [x] ~~端到端查询验证只跑了 CLI（query_kb.py），API server 未实测启动~~
     → 已验证。ISSUES #41 修复了 aquery 异步冲突；DEPLOY-DOCKER.md / Agent.md 含完整 API 验证步骤（/health、/v1/models、/v1/chat/completions）。
- [x] ~~`.env` 文件 query_kb.py 不自动加载~~
     → 已实现。`knowlight/core/config.py:30-50` 的 `_load_dotenv()` 模块加载时自动注入，所有入口（只要 import 了 config）都生效，无需手动 set。
- [ ] `scripts/monitor.py` 和 `scripts/backup.py` 尚未实现（监控/备份工具，优先级低）
- [ ] `tests/eval_100_questions.py` 未改造为按 --kb 运行
- [x] ~~增量构建（build_kb.py）未经实际 PDF 端到端测试~~
     → 已实测。iso26262 全套 12 PDF 经层1/2/3 验证（dryrun + test_extraction + benchmark 30 mixed + extraction_report），
     profile 经 4 轮迭代调优（ENTITY_TYPES/prompt/glossary，见 ISSUES #73），英文类型占比从 ~30% 降到 ~5%。
- [x] ~~**Agentic GraphRAG（多轮智能检索）**~~：
     → 已实现（commit b344a30）。engine.py 新增 `_reflect_and_search()`，aquery 集成 agentic 循环。
     用自然语言反思（不用 function calling），LLM 输出 `ENOUGH` 或 `SEARCH: 关键词`。
     models 新增 reflect 档位（独立配置），retrieval.agentic.enabled 默认 false（向后兼容）。
     简单问题第 1 轮反思就结束（多 1 次 flash 调用），复杂问题最多补查 max_rounds 次。
