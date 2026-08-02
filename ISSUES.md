# Issues 记录

> 记录工程发现的所有 issue，按发现时间倒序排列（最新在上）。
> 每条记录修复状态、发现来源、根因、修复方式，便于后续追溯。
> 状态约定：🔴 未修复 / 🟡 部分修复 / ✅ 已修复 / ⏸️ 暂不处理（含理由）

---

## Issue 模板（新增 issue 时复制此格式）

```
### YYYY-MM-DD #N [状态] 简短标题
**发现来源**：full review / 用户反馈 / 运行报错 / code review
**严重度**：🔴 严重 / 🟡 中等 / 🟢 轻微
**现象**：
**根因**：
**影响**：
**修复**：文件:行号 — 改了什么
**验证**：怎么确认修好了
```

---

## 2026-06-18 第六轮 Review（全量独立 review）

> 来源：读完 Agent.md 后对全部源码 + 文档 + 配置 + 部署文件的独立 review，交叉验证 LightRAG/DeepSeek 外部事实。
> 1 严重 + 3 中等 + 9 轻微，已全部修复。

### 严重

- **#49 ✅ docker-compose API 端口映射与文档不一致**：`docker-compose.yml:79` 是 `"8080:8000"`（宿主机 8080），但 DEPLOY-DOCKER.md / Agent.md 所有 curl 示例都写 `localhost:8000`。用户照文档操作会连接被拒。改为 `"8000:8000"`（方案 A），与文档及 Open WebUI 的 `OPENAI_API_BASE_URLS=http://api:8000/v1` 全部对齐。

### 中等

- **#50 ✅ 工程根有 `_nul` 垃圾文件**：内容 `type: Z:\knowlight\.env: not found`，疑似 cmd 误把 `2>nul` 写成 `>_nul`。删除文件 + `.gitignore` 加 `_nul` 兜底。
- **#51 ✅ BGE-M3 体积 4.6GB / 约 4.3GB 大面积冲突（#23 修复不彻底）**：ISSUES #23 声称已统一为「约 4.3GB」，但 `.env` / `.env.example` / `config.py:53` / `migrate_from_lightrag.py`（4 处）仍写 4.6GB。全部改为「约 4.3GB」，权威值在 PROJECT_STATE.md。
- **#52 ✅ `.env` 含真实 DeepSeek API key**：`sk-664f...` 看起来是真实 key。`.gitignore` / `.dockerignore` 已正确忽略，但仍有泄露风险（打包分发、截图、日志）。**已改回 `sk-your-key-here` 占位**。⚠️ 原 key 建议在 DeepSeek 控制台手动吊销重发。

### 轻微

- **#53 ✅ ISSUES.md #3 状态过时**：#3 说 iso26262 "profile 不存在、REGISTRY 被注释"，实际已完整实现并注册，现为可用知识库。在 #3 末尾追加「2026-06-18 更新」说明。
- **#54 ✅ NEW-DOMAIN-GUIDE §7.2 的 config.json 范例与实际结构不符**：范例是 `{"extraction": "deepseek-chat"}` 扁平字符串，实际 `KBConfig.models` 是嵌套 `{"extraction": {"model":..., "temperature":..., "max_tokens":...}}`。且用了旧模型名 `deepseek-chat`/`deepseek-reasoner`（2026/07/24 弃用）和不存在的 `raw_docs_dir` 字段。范例改为完整嵌套结构 + 新模型名 `deepseek-v4-*`。
- **#55 ✅ test_extraction.py 模型名 fallback 用旧名**：`test_extraction.py:135` 的 fallback 是 `deepseek-chat`（旧名），engine.py 的 fallback 是 `deepseek-v4-flash`（新名）。对齐为 `deepseek-v4-flash`。
- **#56 ✅ clean_test.py docstring 说"11 张表"但实现是动态扫描**：ISSUES #1 已删硬编码 ALL_TABLES 改为 information_schema 动态扫描，但 docstring 和 NEW-DOMAIN-GUIDE 两处仍写 "11 张"。改为「所有含 workspace 列的表（动态扫描）」。
- **#57 ✅ Agent.md / DEPLOY-WIN11.md "7 张表" 表述**：工作流注释和迁移说明写 "7 张表"，但 clean_test/PROJECT_STATE 都说 11 张，两个数字都不精确。统一为「所有含 workspace 列的表」。
- **#58 ✅ docker-compose.yml 代理硬编码开发者局域网地址**：`x-proxy-args` 写死 `http://192.168.5.2:7890`，他人构建镜像会走死代理失败。改为 `${HTTP_PROXY:-}` 从 .env 读，留空不走代理。
- **#59 ✅ server.py get_engine 的 embedder 注入条件**：原逻辑（`if for_build or _shared_embedder is not None`）正确但隐晦。**不简化为查询路径不注入**——那会让首次查询走 engine 私有加载，破坏「多知识库只加载一份 BGE-M3」核心设计。改为加详尽注释说明注入条件的设计意图。
- **#60 ✅ extraction_report.py --test/--prod 互斥但未校验**：`--test` 有 `default=True`，同时传 `--test --prod` 时 `--test` 被静默吞掉。改用 `add_mutually_exclusive_group()`，三选项（--test/--prod/--workspace）互斥。
- **#61 ✅ PROJECT_STATE.md 未决事项状态过时**：2 条已完成的仍标 `[ ]`（API server 已实测、.env 已自动加载）。逐条更新为 `[x]` 并注明完成位置。

---

## 2026-06-18 删除原始 lightrag 迁移相关内容

> 来源：用户决策——原始 lightrag 工程的迁移过程已不需要，数据备份已自带在工程内，
> 后续部署只需从 `migration_backup.dump` 恢复。

- **#62 ✅ 删除所有 lightrag 迁移相关代码/文档**：
  - 删除 `scripts/migrate_from_lightrag.py`（从 lightrag 复制文件+模型+PG 改名的脚本）
  - 删除 `knowlight/cli.py` 的 `migrate` 子命令 + `cmd_migrate`
  - 删除 `.env` / `.env.example` 的 `LIGHTRAG_SOURCE` 环境变量
  - `migration_backup.dump` 从 `knowledge_bases/.pg_data/` 移到 `knowledge_bases/backup/`
    （原因：`.pg_data/` 是 Docker PG 容器的运行时数据目录，恢复前必须为空，dump 不能放里面）
  - README/Agent/DEPLOY-WIN11/DEPLOY-LINUX/DEPLOY-DOCKER/PROJECT_STATE 全部更新：
    「从 lightrag 迁移」→「从 backup/migration_backup.dump 恢复」
- **#63 ✅ Docker 首次启动自动恢复 dump**（新增功能）：
  - `entrypoint.sh` 加入空库检测 + 自动 pg_restore 逻辑（探测 `lightrag_doc_status` 表是否存在，
    空库才恢复，绝不覆盖已有数据）
  - `Dockerfile` runtime 阶段加装 `postgresql-client`（提供 pg_restore/psql/pg_isready）
  - `docker-compose.yml` api 容器挂载 `./knowledge_bases/backup:/backup:ro`
  - 恢复后自动补建 `lightrag_llm_cache(workspace,id)` 唯一约束（已知坑#3）
  - HNSW 索引不自动建（避免死锁），DEPLOY-DOCKER 加「手动建索引」章节

---

## 2026-06-18 自动恢复逻辑回归修复（#63 引入的 3 个严重 bug）

> 来源：#63 引入的 entrypoint.sh 自动恢复逻辑深度审查，发现 3 个会导致「Docker 首次部署
> 自动恢复功能完全不可用」的严重 bug，叠加生效。已全部修复。

- **#64 ✅ entrypoint.sh `set -euo pipefail` 导致 PG 慢启动时容器崩溃**：
  L42 `[ "$i" = "60" ] && {...}` 在 `set -e` 下，前 59 次循环条件为假 → 整个 `&&` 表达式返回非 0 →
  `set -e` 误退出脚本 → 容器崩溃 → restart 循环。**修复**：移除 `set -e`（本脚本有大量探测性命令，
  非正常返回是控制流不是错误），改用显式 `|| true` / `if` 控制流。
- **#65 ✅ entrypoint.sh 探测「库为空」逻辑有漏洞**：
  原实现探测「表是否存在」，但表存在且数据残缺（pg_restore 部分失败）时会误跳过恢复，用户拿到残缺库无告警。
  docstring 写「探测表存在且非空」但代码只探测了「存在」，文档与实现不符。**修复**：改用
  `pg_class.reltuples` 探测行数（=0 才恢复），恢复后再查 `COUNT(*)` 校验，<1000 行告警「恢复可能不完整」。
- **#66 ✅ entrypoint.sh `psql -tA` 输出带前导空格，判断永远为假**：
  `psql -tAc "SELECT..."` 输出形如 `" 1\n"`，命令替换后 `ROW_COUNT=" 1"`（带前导空格），
  `[ "$ROW_COUNT" = "0" ]` 对 `" 0"` 也为假 → 自动恢复**永远不触发**。**修复**：
  `| tr -d '[:space:]'` 去掉所有空白，并对查询失败（空值）用 `${VAR:-0}` 兜底为 0。

> ⚠️ **#63 的自动恢复功能在修复前从未实际生效过**。修复后建议执行一次
> `docker compose down && rm -rf knowledge_bases/.pg_data/* && docker compose up -d`，
> 观察 `docker compose logs api | grep entrypoint` 是否出现「✅ 数据恢复完成」。

- **#67 ✅ Dockerfile COPY 顺序导致源码变更重跑 pip install**：
  原 `COPY knowlight/` 在 `COPY requirements.txt` 之前，改任何 .py 都会让 pip install 缓存失效。
  **修复**：调整为 `COPY requirements.txt pyproject.toml` → `RUN pip install -e .` → `COPY knowlight/ scripts/`，
  改源码只失效最后两层缓存。
- **#68 ✅ entrypoint 等待循环与 healthcheck 冗余**：compose 已配 `depends_on: service_healthy`，
  entrypoint 又等 60s。保留 entrypoint 的等待（兜底：本地 docker run 不走 compose 时仍需要），
  在注释说明「compose 已等 healthcheck，这里是兜底」。
- **#69 ✅ DEPLOY-DOCKER 方案 B 强制删 dump**：原写「删除 migration_backup.dump 让 entrypoint 跳过」，
  但 dump 是 1.6GB 唯一备份。**修复**：补充「移到 backup/ 外的临时位置，构建完放回」的选项。
- **#70 ✅ DEPLOY-DOCKER 数据备份恢复命令误用 docker volume rm**：当前是 bind mount
  （`./knowledge_bases/.pg_data`），`docker volume rm` 对 bind mount 无效。**修复**：改为
  `rm -rf knowledge_bases/.pg_data/*`（含 Windows PowerShell 对应命令）。

---

## 2026-06-18 dump 重新导出 + iso26262 调优 + review 修复

> 来源：iso26262 领域 profile 经层1/2/3 验证后的最终调优 + dump 根本性修复 + 回归 review。
> 含另一 agent 的功能改动 + 本轮 review 的 4 个修复。

### 功能改动（另一 agent）

- **#71 ✅ extraction_report.py 适配 LightRAG 1.4.16 的数据存储变化**：
  LightRAG 1.4.16 的 `vdb_entity.content` 是纯文本 `"<name>\n<desc>"`（非 JSON），
  `entity_type` 只写到 GraphML 节点属性（PG 不存）。原代码用 `content::jsonb->>'entity_type'` 解析报错。
  **修复**：改为混合查询——PG 读实体名/描述/关系 + GraphML（`graphml_path()` +
  `load_entity_types_from_graphml()`）读 entity_type。新增 `xml.etree.ElementTree` 解析 GraphML。
- **#72 ✅ 重新导出 migration_backup.dump（含约束+索引）+ 恢复策略改完整恢复**：
  原 dump 缺 `(workspace,id)` UNIQUE 约束 + HNSW 索引定义（迁移自旧 lightrag schema）。
  **修复**：① 2026-06-18 重新 `pg_dump -Fc` 导出，新 dump 内含 11 个 UNIQUE 约束 + 3 个 HNSW 索引定义；
  ② entrypoint.sh 恢复策略从「`--section=pre-data --section=data`（只导数据）+ 手动建索引/补约束」
  改为「完整 `pg_restore`（不限制 section、不并行），自动重建索引+约束」；
  ③ 新增 `tools/fix_lightrag_unique_constraints.sql`（动态扫描补 UNIQUE 约束，幂等）作兜底，
  新 dump 下无操作，旧 dump 下补约束。
- **#73 ✅ iso26262 profile 调优（4 轮层3 mixed-30 实测迭代）**：
  - ENTITY_TYPES 新增「安全对象」类（Item/Element/System/Component/Sensor 等客体），
    其他类型补充命中规则（FTA/UML/CRC/Customer/Supplier 等）
  - EXTRACTION_SYSTEM_PROMPT 大幅强化：加「归类铁律」+ 每类「命中规则」+ `★ 务必归此类` 标注
  - glossary.json 补 HSI 术语
  - 实测效果：英文自创类型占比从 ~30% 降到 ~5%（见 NEW-DOMAIN-GUIDE §8.7 的调优对照表）
- **#74 ✅ build_kb.py 加 `--sample mixed` 分层抽样**：
  原 `--benchmark N` 默认取前 N 个 chunk，常全是同一 content_type（如 ISO 前 30 全是术语）。
  新增 `_stratified_sample()` 按 content_type 分层抽样，各类型按真实占比分配名额。
- **#75 ✅ test_extraction.py 加 `--model` 参数**：
  支持覆盖 config 的 extraction 模型（如 `--model deepseek-v4-pro`），用于 flash/pro A/B 对比。
- **#76 ✅ config.py glossary_path 测试回退**：
  `--test-workspace` 把 kb_name 改成 `<kb>_test`，glossary_path 找不到测试目录的 glossary 时
  回退到生产目录。glossary 是领域定义，测试和生产共享合理。

### review 修复（本轮）

- **#77 ✅ entrypoint.sh 恢复期间无进度反馈**：完整恢复耗时 15-30 分钟（HNSW 构建是大头），
  期间 pg_restore 无输出，用户可能误判卡死而中断。**修复**：恢复前打印 3 行明确提示
  （预计耗时 + 无输出属正常 + 另开终端查行数的方法），恢复后打印实际耗时 `${RESTORE_MIN} 分钟`。
- **#78 ✅ PROJECT_STATE.md 坑#2 描述与新 dump 不符**：原写「dump 有同名索引两套定义」，
  但 2026-06 重新导出已清理。**修复**：坑#2 标题加「（历史，新 dump 已无此问题）」，
  补「现状（已彻底解决）」说明新 dump 只剩一套正确索引定义。
- **#79 ✅ .gitignore 缺 `_tmp_*` 兜底**：调试时产生的 `_tmp_audit.py`/`_tmp_report.py`/`_tmp_schema.py`
  无 gitignore 规则，误 `git add -A` 会入库。**修复**：加 `_tmp_*` 和 `_*.py` 规则。
- **#80 ✅ docker-compose 未挂载 tools/（改 SQL 需 rebuild）**：Dockerfile `COPY tools/` 进镜像，
  但 compose 无对应 volume 挂载，与「改源码 restart 即生效」的承诺矛盾。**修复**：
  compose 补 `./tools:/app/tools:ro`，Dockerfile 注释说明「三目录 COPY+挂载对称」，
  README「改了什么要不要重建」表补 tools 行。
- **#81 ✅ 全局「新版 LightRAG」措辞统一为「LightRAG 1.4.16」**：
  Agent.md + extraction_report.py（3 处）的「新版 LightRAG」改为明确版本号，消除歧义。
  「新版 dump」/「旧版 dump」（指 dump 文件版本）不改。

---

## 2026-06-18 Docker 部署实战修复（initdb 失败 + transaction_timeout）

> 来源：首次 Docker 部署实测暴露的两个阻塞问题，均导致 postgres 容器无法正常初始化/恢复。

- **#82 ✅ `.pg_data/.gitkeep` 导致 PG initdb 反复失败**：
  为让空目录 `.pg_data/` 进 git 而创建的 `.gitkeep`，被 docker bind mount 挂进容器的
  `/var/lib/postgresql/data`，PG 的 initdb 检测到「directory exists but is not empty」拒绝初始化，
  容器反复重启（restart: unless-stopped）。**修复**：删除 `.gitkeep`，`.gitignore` 改为整体
  忽略 `.pg_data/`（Docker bind mount 会自动创建目录，无需 git 保留）。
  **教训**：PG data 目录必须真空，任何占位文件（.gitkeep/.keep）都不能放。
- **#83 ✅ api 容器的 pg_restore 是 PG17+ 版本，连 PG16 报 `transaction_timeout`**：
  `python:3.11-slim` 基础镜像已升级到 **Debian 13 (trixie)**，默认 `postgresql-client` 元包解析为 PG17。
  PG17 的 pg_restore 连 PG16 服务端时会 `SET transaction_timeout = 0`（PG17+ 参数，PG16 不认识），
  报 `unrecognized configuration parameter`。虽非致命（恢复继续），但污染日志。
  **修复**（经历 4 轮迭代）：
  1. ❌ `bookworm-pgdg` 源 + `postgresql-client-16` → 源与 trixie 系统不匹配
  2. ❌ 从 `pgvector/pgvector:pg16` 镜像复制二进制 → `pg_isready` 是 Perl 脚本，缺 `PgCommon.pm`
  3. ❌ `for` 重试循环吞错误 → 装失败但镜像带病流出（`pg_isready: command not found`）
  4. ✅ **最终解法**：`trixie-pgdg` 源 + 显式装 `libldap2`（trixie 里 `libldap-2.5-0` 改名）+
     `postgresql-client-16`，去掉重试循环改为线性 `&&` 链 + 构建期验证 `pg_isready --version`。
- **#84 ✅ `chunk_metadata.json` 末尾有 `\x00` padding 导致 JSON 解析失败**：
  `knowledge_bases/autosar_r25_11/rag_storage/chunk_metadata.json`（9.4MB）末尾被 `\x00` 空字节填充到
  块大小对齐（实际 JSON 内容 8.4MB，padding 1MB），导致 `json.load()` 报 `Extra data: line 260682`。
  查询时 `engine.load_chunk_metadata()` 解析失败，API 报 `Query failed: Extra data`。
  **修复**：读取二进制，`rstrip(b'\x00')` 去掉末尾填充后写回。根因不明（可能是 btrfs 或文件复制时的块对齐）。
  **影响范围**：`rag_storage/` 不进 git（`.gitignore` 忽略），各部署点需独立修复。
  `parsed_chunks_cache.json` 检查无此问题。

### 待处理（后续优化）

- **#85 ✅ WebUI 追问不生效（API 只取最后一条消息，忽略历史）**：
  `server.py` 的 `chat_completions` 路由只取 `messages` 最后一条 user 消息发给 `engine.aquery()`，
  忽略对话历史。导致 WebUI 多轮追问时代词（"它"/"这个"）不被替换，检索质量下降。
  `engine.rewrite_query()` 有改写能力但 API 层没调用。
  **修复**：`server.py` 从 `messages` 提取历史 Q+A 配对，有历史时先调 `engine.rewrite_query()`
  改写（`asyncio.to_thread` 包裹避免阻塞 event loop），改写后的问题用于检索。日志记录改写过程。
- **#86 ✅ BGE-M3 可能被重复加载（查询 + 构建同时存在时 2 份 ≈ 8.6GB）**：
  `server.py` 的 `get_engine(for_build=False)` 首次查询时不注入共享 embedder（条件：
  `if for_build or _shared_embedder is not None`），导致 engine 自己加载私有 BGE-M3。
  之后触发构建时 `for_build=True` 加载共享实例 → 两份同时在内存。
  **触发场景**：先查询 autosar → 后构建 iso26262（正好是部署验证的操作顺序）。
  **修复**：去掉 for_build 条件判断，`get_engine` 总是注入共享 embedder（`engine._embedder = _get_shared_embedder()`）。
  `for_build` 参数保留兼容现有调用方但不再影响 embedder 注入逻辑。

> 历史说明：第五轮记录里的「便携版 PG（pgsql_win）纳入工程」方案已在第六轮删除（便携版 PG 不再使用，
> 5434 现仅指 Docker 容器宿主机映射端口）。第五轮记录保留作历史存档。

---

## 2026-06-18 第五轮 Review（删便携版 PG + deploy 移根目录后）

> 来源：便携版 PG 删除 + deploy/ 目录移到根目录后的全面回归 review。
> 1 严重 + 2 中等 + 5 轻微，已全部修复。

- **#42 ✅ docker-compose.yml postgres volume `../../` 路径残留**：移 deploy/ 到根目录后遗漏，PG data 会挂到错误位置。改为 `./`。
- **#43 ✅ DEPLOY-WIN11.md `deploy\.env.example` 路径残留**：改为 `.env.example`。
- **#44 ✅ README.md tools/ 注释过时**：从"系统 PostgreSQL"改为"pgvector 预编译扩展"。
- **#45 ✅ README/datasets-README 空反引号占位符**：移 deploy/ 后残留的空 ``，修复。
- **#46 ✅ DEPLOY-DOCKER.md 缺 `--env-file .env`**：统一为 `docker compose --env-file .env`。
- **#47 ✅ .gitignore pgsql 死规则**：删除 pgsql_win/pgsql_linux 相关规则。
- **#48 ✅ .env EMBEDDING_VDB_SUFFIX 注释**：说明此值由代码生成，不可由 env 覆盖。

---

## 2026-06-18 API 查询报错 asyncio.run() cannot be called from a running event loop

> 来源：Docker 部署后通过 API 查询报错。根因是 query 的异步调用方式。已修复。

### 2026-06-18 #41 ✅ engine.query() 同步方法在 API 异步路由中冲突
**发现来源**：Docker 部署验证
**严重度**：🔴 严重（API 查询完全不可用）
**现象**：`curl /v1/chat/completions` 返回 `asyncio.run() cannot be called from a running event loop`。
**根因**：`engine.query()` 是同步方法，内部用 `_run_async()`（检测到 running loop 时调 `loop.run_until_complete`）。FastAPI 的 async 路由已经在 event loop 内，不能再 `run_until_complete`。与 abuild 同样的问题模式——同步方法被 async 路由直接调用。
**影响**：API 查询端点完全不可用（所有 /v1/chat/completions 请求失败）。
**修复**：`knowlight/core/engine.py` — 抽出 `async def aquery()`（异步查询核心，供 API await），`query()` 改为同步版本（CLI 用，内部 `_run_async(aquery())`）。`knowlight/api/server.py` — 路由从 `engine.query()` 改为 `await engine.aquery()`。与 abuild/build 的改造模式一致。
**验证**：`aquery` 和 `query` 方法都存在；server.py 用 `await engine.aquery`。

---

## 2026-06-17 删除 dev 模式（SSH + MCP）

> 来源：Dockerfile/entrypoint.sh 含未完成的 dev 模式代码（sshd/gosu/dev用户/MCP），
> 但 docker-compose.dev.yml 从未创建，照操作会失败。用户要求直接删掉。
> 已完成。

- **#37 ✅ 删除 Dockerfile 的 dev 内容**：移除 sshd/gosu 安装、dev 用户创建、sshd 配置、DEV_UID/GID、开发工具（git/curl/vim/less/jq/tree）、EXPOSE 2222/9000、dual-mode 标注。
- **#38 ✅ 简化 entrypoint.sh**：从 72 行 dev/prod 双分支简化为 20 行单一入口（直接 exec command，无 ROLE 判断/gosu 降权/ssh 刷新）。
- **#39 ✅ 删除 DEPLOY-DOCKER.md 开发模式章节**。
- **#40 ✅ 删除 .env / .env.example 的 DEV_SSH_PORT/DEV_MCP_PORT/DEV_MCP_TOKEN**。
- 验证：全局扫描 11 个关键词（DEV_SSH/openssh/gosu/ROLE=dev/dual-mode 等）在 +docs/ 下零残留。

---

## 2026-06-17 第四轮 Review（逻辑 + 文档专项）

> 来源：workspace 隔离修复后，聚焦逻辑正确性 + 全部 md 的重复/过时/一致性审查。
> 逻辑层干净（无问题），全部是文档问题。已全部修复。

### 严重
- **#21 ✅ DEPLOY-DOCKER.md 代码块破坏**：L90-94 残留旧 docker compose 命令落在代码块外。修复：删除残留。
- **#22 ✅ DEPLOY-DOCKER.md 开发模式引用不存在的 compose.dev.yml**：该文件缺失，照文档操作失败。修复：该节顶部标注 WIP + 移除会直接执行的命令。
- **#23 ✅ BGE-M3 模型体积多文档冲突（4.3/4.59/约 4.3GB）**：实测 4.27GB。修复：统一为"约 4.3GB"，权威定义在 PROJECT_STATE.md。

### 中等（文档去重）
- **#24 ✅ 分层验证流程 3 处重复**（Agent/README/NEW-DOMAIN-GUIDE）。修复：Agent/README 精简为入口+链接，权威在 NEW-DOMAIN-GUIDE §8。
- **#25 ✅ PG 管理说明 5 处重复**（端口避让/网络盘/跨平台）。修复：权威在 Agent.md PG 章节，pgsql_linux/README 和 .env.example 改指向。
- **#26 ✅ doc_dir_env 机制 3 处重复**。修复：权威在 NEW-DOMAIN-GUIDE §7.4，.env.example/datasets README 精简。
- **#27 ✅ PG 端口语义混乱未讲清**（本地 5434 vs Docker 容器内 5432）。修复：Agent.md 加说明。
- **#28 ✅ Agent.md 与 README.md 目录树未说明分工**。修复：各自首行注明定位。
- **#29 ✅ 数据快照表标题"核对用"但多行未核对**。修复：改标题为"部分已核对"。

### 轻微
- **#30 ✅** Agent.md 示例路径（E:\code\LightRAG）标注"以实际为准"
- **#31 ✅** Agent.md migrate 描述不准（不从 dump 导入，是 dump→restore）+ 两个 migrate 脚本区别
- **#32 ✅** DEPLOY-WIN11 增量构建加"build_kb 不自动读 .env"提示
- **#33 ✅** DEPLOY-LINUX 标题"NAS"改为"Linux 本地"
- **#34 ✅** datasets/README DATA_DIR 相对路径补说明
- **#35 ✅** Agent.md build_kb 参数补 --benchmark/--full
- **#36 ✅** DEPLOY-WIN11 pgvector 编译步骤改指向 tools/pgvector/README

---

## 2026-06-17 第三轮 Review（API 构建接口 + 多知识库 PDF 挂载改造后）

> 来源：engine.abuild + /v1/build 接口 + compose DATA_DIR 大改动后的回归 review。
> 全部已修复。

### 2026-06-17 #18 ✅ server.py /v1/build 有两个冗余 import
**发现来源**：full review（第三轮）
**严重度**：🟡 中等（死代码）
**现象**：`server.py:265-266` 有 `from knowlight.core.config import EMBEDDING_VDB_SUFFIX` 和 `import re as _re`，两者在 /v1/build 中均未使用（从 engine.py 抄过来的残留）。
**根因**：写 /v1/build 时复制了 engine.py 的 import，但实际没用到。
**影响**：无功能影响，纯死代码。
**修复**：`knowlight/api/server.py` — 删除两个冗余 import。
**验证**：`'EMBEDDING_VDB_SUFFIX' not in server.py` 且 `'_re' not in server.py`。

### 2026-06-17 #19 ✅ docker-compose.yml 注释端口 5433 未更新
**发现来源**：full review（第三轮）
**严重度**：🟢 轻微
**现象**：compose 顶部注释 `#   5433 → PostgreSQL` 是旧值，实际配置已是 `"5434:5432"`。
**根因**：端口从 5433 改 5434 时只改了配置行，漏改注释。
**影响**：文档不一致，可能误导。
**修复**：`docker-compose.yml` 注释 5433→5434。
**验证**：compose 中无 5433 残留。

### 2026-06-17 #20 ✅ build_status 的 total 语义有歧义
**发现来源**：full review（第三轮）
**严重度**：🟢 轻微
**现象**：`_build_status["total"]` 初始设为 len(chunks)（含将被 skip 的），但 `processing` 是过滤后的实际处理数。total ≠ skipped + processing，用户看进度困惑。
**根因**：进度字段语义未区分"总数"和"待处理数"。
**影响**：进度显示不精确。
**修复**：`knowlight/core/engine.py` abuild 里，total 初始设为 len(chunks) 后，在过滤完成后更新 total 为实际目标数（target_chunks），使 total = skipped + processing 成立。
**验证**：逻辑上 total >= skipped 且 total - skipped = processing。

---

## 2026-06-17 PG 自包含架构改造（便携版 PG 纳入工程）

> 来源：用户需求——让 PG 二进制和数据都纳入工程目录，整体迁移到 NAS 即可用。
> 已完成：便携版 PG 复制、数据导出迁移、pg_manager.py 工具、文档更新。

### 改造内容
1. **便携版 PG（Windows）**：从 `E:\code\LightRAG` 复制 PG 16.8 + pgvector 0.8.2 → `tools/pgsql_win/`（bin/lib/share，排除 data/pgAdmin）
2. **数据迁移**：系统 PG（5432）pg_dump -Fc → `knowledge_bases/.pg_data/migration_backup.dump`（1.6GB，跨平台通用）→ pg_restore 到便携版 PG（5434）。6 张关键表行数与 Agent.md 原始记录完全一致。
3. **scripts/pg_manager.py**：新建，管理便携版 PG 生命周期（init/start/stop/status/migrate），跨平台
4. **config.py**：加 `PGDATA_DIR` 常量 + `get_pg_bin_dir()` 函数（自动选 pgsql_win/pgsql_linux）
5. **docker-compose.yml**：postgres volume 改绑定挂载到 `knowledge_bases/.pg_data/`
6. **文档**：Agent.md 加 PG 管理章节、tools/pgsql_linux/README.md（Linux 获取指南）

### 关键约束（实施中发现，已写入护栏/文档）
- **PG bin 不能放网络盘**：postgres.exe 从 WebDAV 加载 DLL 失败（exception 0xC0000142）。pg_manager 有 `_warn_network_bin` 检测。
- **PG data 不能放网络盘**：mmap/fsync 不可靠。pg_manager 有 `_check_network_drive` 护栏。
- **PG data 不跨平台**：物理二进制，Win→Linux 直接复制会损坏。跨平台用 `migration_backup.dump`（pg_dump -Fc 逻辑格式）。
- **Z: 盘限制**：当前工程在 WebDAV 上，PG bin/data 都需复制到本地盘运行。迁到 NAS 本地盘后自然解除。

### 验证状态
- ✅ 便携版 PG 可执行（postgres --version = 16.8）
- ✅ pgvector 安装成功（CREATE EXTENSION vector → 0.8.2）
- ✅ 数据迁移完整（6 张表行数与原始记录一致）
- ✅ pg_manager.py init/start/stop/migrate 全流程跑通（在 C: 本地盘）
- ⚠️ Z: 盘上无法运行 PG（网络盘约束），需迁本地盘或用 POSTGRES_BIN 指向本地盘

---

## 2026-06-17 配置审计发现的 3 个 issue

> 来源：配置入口审计——核查"哪些配置走 ENV，哪些不走"。
> 全部已修复。

### 2026-06-17 #15 ✅ .env.example 缺 5 个 ENV
**发现来源**：配置审计
**严重度**：🟡 中等
**现象**：`.env.example` 只列了 DEEPSEEK_API_KEY / DEFAULT_KB / AUTOSAR_DOC_DIR / PG 连接，缺 `KNOWLEDGE_BASES_DIR` / `EMBEDDING_MODEL_NAME` / `EMBEDDING_MODEL_SHORT_NAME` / `LIGHTRAG_SOURCE` / `EMBEDDING_VDB_SUFFIX` / `DOC_DIR` 等。
**根因**：.env.example 编写时只覆盖了必填项，可选项（有代码默认值）被遗漏。
**影响**：用户想改这些配置时不知道有 ENV 可用。
**修复**：`.env.example` — 补全所有 ENV，按"必填/路径/PG/高级"分组，注释说明默认值。
**验证**：所有 config.py 里的 os.getenv 变量都在 .env.example 有对应条目。

### 2026-06-17 #16 ✅ 文档没说明 ENV vs config.json 的配置原则
**发现来源**：配置审计
**严重度**：🟢 轻微
**现象**：用户不知道 temperature/top_k 该改 ENV 还是 config.json。
**根因**：缺少分层配置原则的说明。
**影响**：配置时困惑。
**修复**：`docs/NEW-DOMAIN-GUIDE.md` + `Agent.md` — 补充"ENV 管部署、config.json 管领域调优"的配置原则。
**验证**：文档含配置分层说明。

### 2026-06-17 #17 ✅ doc_dir_env 动态机制未在文档说明
**发现来源**：配置审计
**严重度**：🟢 轻微
**现象**：`doc_dir_env` 是 config.json 的字段，决定从哪个 ENV 读 PDF 路径（autosar 读 AUTOSAR_DOC_DIR，iso26262 读 ISO26262_DOC_DIR）。这个间接层文档没讲清，用户不知道新领域的 ENV 名怎么定。
**根因**：方案 A（动态 ENV 名）的认知负担未被文档缓解。
**影响**：新领域接入时，用户不知道要在 config.json 设 doc_dir_env + 部署时设对应 ENV。
**决策**：保持方案 A（每库独立 ENV 名，多库并存不冲突）。
**修复**：文档明确说明 doc_dir_env 的机制和"为什么这样设计"。
**验证**：文档含 doc_dir_env 说明 + 示例。

---

## 2026-06-17 第二轮 Review 发现的 4 个 issue

> 来源：一轮修复后的全面回归 review。重点核查修复副作用 + 换角度（错误处理/边界/效率/文档）。
> 全部已修复。

### 2026-06-17 #11 ✅ test_extraction.py 静默吞异常 + 未处理无书签文档
**发现来源**：full review（第二轮）
**严重度**：🟡 中等
**现象**：`load_chunks_for_test` 调 `parse_pdf` 未传 `toc_strategy`（默认 skip），无书签 PDF 返回空列表；且 `except Exception: pass` 静默吞掉所有解析错误。
**根因**：层2脚本开发时未考虑 TOC 降级场景，异常处理过于宽泛。
**影响**：层2验证在无书签文档上会神秘失败（"无 chunks"但不知为何），诊断困难。
**修复**：`scripts/test_extraction.py` — `parse_pdf` 传 `toc_strategy="fallback"`（层2应能处理各种文档）；异常改为打 warning 并记录失败文件名。
**验证**：`'toc_strategy' in test_extraction.py`；`'pass  # 单个' not in test_extraction.py`。

### 2026-06-17 #12 ✅ dryrun_profile.py 对无书签 PDF 重复打开两次
**发现来源**：full review（第二轮）
**严重度**：🟢 轻微
**现象**：检测 TOC 时 `fitz.open` 一次，无书签预览降级时又 `fitz.open` 一次，对大 PDF 浪费 IO。
**根因**：预览逻辑独立打开 doc，未复用检测时的 doc 对象。
**影响**：dryrun 对大 PDF 变慢。
**修复**：`scripts/dryrun_profile.py` — 合并为一次打开，检测和预览共用同一个 doc 对象。
**验证**：无书签预览分支内不再有第二次 `fitz.open`。

### 2026-06-17 #13 ✅ build_kb.py 缓存命中时不提示 TOC 预扫描被跳过
**发现来源**：full review（第二轮）
**严重度**：🟢 轻微
**现象**：TOC 预扫描只在"重新解析"分支执行；缓存命中时直接加载，用户不知道 TOC 检查被跳过。
**根因**：设计权衡（缓存=已解析过=TOC已处理），但未向用户说明。
**影响**：新增无书签 PDF 后用缓存构建，TOC 问题不会被发现的困惑。
**修复**：`scripts/build_kb.py` — 缓存命中时打印提示"（跳过 TOC 预扫描，加 --no-cache 重新检查）"。
**验证**：缓存分支有跳过提示。

### 2026-06-17 #14 ✅ 文档未提及 --toc 和 --test-workspace 参数
**发现来源**：full review（第二轮）
**严重度**：🟢 轻微
**现象**：`build_kb.py` 新增的 `--toc`（TOC 降级策略）和 `--test-workspace`（测试隔离）两个重要参数，Agent.md 和 README 都没提到。
**根因**：功能新增后文档未同步。
**影响**：新会话 LLM 或用户不知道有这些功能。
**修复**：`Agent.md`「怎么动手」章节补充两个参数说明 + TOC 降级机制说明；`README.md` 快速开始补充测试工作流入口。
**验证**：两个文档均含 `--toc` 和 `--test-workspace` 字样。

---

## 2026-06-17 全量 Review 发现的 10 个 issue

> 来源：对全部 21 个源文件 + 文档的系统 review，交叉验证 LightRAG 1.4.16 源码。
> 全部已修复。

### 2026-06-17 #1 ✅ clean_test.py 表名常量错误（死代码）
**发现来源**：full review
**严重度**：🔴 严重（误导性错误，但实际功能未受影响）
**现象**：`scripts/clean_test.py` 顶部 `ALL_TABLES` 常量列了 `lightrag_doc_full_entities` / `lightrag_doc_full_relations`，但 LightRAG 1.4.16 真实表名是 `lightrag_full_entities` / `lightrag_full_relations`（不带 `doc_` 前缀）。
**根因**：编写 clean_test.py 时参考了 Explore agent 的误报（把表名搞混），未交叉验证 LightRAG 源码（`postgres_impl.py:6572`）。
**影响**：`ALL_TABLES` 常量从未被引用（实际清理靠 `information_schema` 动态扫描），所以清理功能本身正确。但常量是冗余且错误的死代码，会误导读者。
**修复**：`scripts/clean_test.py` — 删除整个 `ALL_TABLES` 常量，保留 information_schema 动态扫描逻辑，更新注释说明设计意图。
**验证**：`'ALL_TABLES' not in open('clean_test.py').read()` 为 True。

### 2026-06-17 #2 ✅ nest_asyncio 死依赖残留
**发现来源**：full review
**严重度**：🟡 中等
**现象**：`requirements.txt` 和 `pyproject.toml` 都列着 `nest-asyncio==1.6.0`，但全项目无任何 `.py` 文件 import 它。
**根因**：engine.py 早期用 nest_asyncio 解决 Jupyter 嵌套 loop，Python 3.14 上发现它破坏 asyncpg 后移除（见 PROJECT_STATE.md 已知坑#1），但依赖清单忘了清理。
**影响**：多余依赖，增加安装体积。
**修复**：`requirements.txt` + `pyproject.toml` — 删除 `nest-asyncio==1.6.0`。
**验证**：`pip show lightrag-hku` 确认 lightrag 不间接依赖它；两份清单均无 `nest` 字样。

### 2026-06-17 #3 ✅ iso26262 占位知识库误导用户
**发现来源**：full review
**严重度**：🟡 中等
**现象**：`knowledge_bases/iso26262/config.json` 存在但 `profiles/iso26262.py` 不存在、REGISTRY 里 iso26262 被注释。`list_knowledge_bases()` 只看 config.json 是否存在，会把 iso26262 列为"可用"，但用户 `--kb iso26262` 时 `load_profile` 抛 KeyError。
**根因**：占位模板与 profile 注册状态不同步；list 函数不校验 profile 可用性。
**影响**：CLI/API 列出不可用的知识库，用户困惑（虽 query_kb.py 有 KeyError 兜底提示）。
**修复**：`knowlight/core/config.py` — 新增 `list_knowledge_bases_with_status()`，校验 profile 是否注册（延迟 import 避免循环依赖）。`cli.py` / `query_kb.py` / `server.py` 三处展示调用方改用新函数，区分"可用"vs"未启用"。API `/v1/models` 只暴露可用知识库。
**验证**：`list_knowledge_bases_with_status()` 对 autosar_r25_11 返回 available=True，对 iso26262 返回 available=False 并给出原因。

> **2026-06-18 更新**：iso26262 profile 已完整实现并注册（`knowlight/profiles/iso26262.py` + REGISTRY），现为**可用**知识库。
> `datasets/iso26262/` 已放 12 个 ISO 26262 PDF，`knowledge_bases/iso26262/config.json` 已配置完整。
> 本条 issue 描述的"占位不可用"状态已成为历史，保留作为知识沉淀。

### 2026-06-17 #4 ✅ engine token 统计用 ensure_future 有静默失败风险
**发现来源**：full review
**严重度**：🟡 中等
**现象**：`engine.py:217` 用 `asyncio.ensure_future(_save_token_usage(...))` 发射后不管，若协程抛异常（文件权限/磁盘满）会被 asyncio 默认吞掉。
**根因**：fire-and-forget 模式缺乏错误观测。
**影响**：token 统计可能静默失败，不影响主流程但观测性差。
**修复**：`knowlight/core/engine.py` — 改用 `asyncio.create_task` + `add_done_callback`（记录异步异常）；`_save_token_usage` 内部加 try/except + warning 日志。双重防护。
**验证**：`'ensure_future(_save_token' not in engine.py`；`'add_done_callback' in engine.py`。

### 2026-06-17 #5 ✅ cli.py cmd_build 是摆设
**发现来源**：full review
**严重度**：🟡 中等
**现象**：`knowlight build` 子命令只打印"建议用 scripts/build_kb.py"就 `sys.exit(0)`，不实际构建。
**根因**：CLI 子命令作为快速入口，但实际逻辑全在独立脚本里，子命令成了空壳。
**影响**：用户以为 `knowlight build` 能用，实际啥也没干。
**修复**：`knowlight/cli.py` — cmd_build 改用 subprocess 调用 build_kb.py（类似 cmd_migrate 的做法），传递 --kb/--full/--parallel 参数。
**验证**：`'subprocess.run' in cli.py`；`'sys.exit(0)' not in cli.py`。

### 2026-06-17 #6 ✅ list_pdfs 在三个脚本重复定义
**发现来源**：full review
**严重度**：🟢 轻微
**现象**：`list_pdfs` 在 `build_kb.py` / `dryrun_profile.py` / `test_extraction.py` 各自定义，逻辑几乎相同。
**根因**：测试脚本开发时各自内联，未提取公共函数。
**影响**：代码重复，维护负担。
**修复**：`scripts/_testkit.py` — 新增共享 `list_pdfs` / `list_unmatched_pdfs`。`dryrun_profile.py` / `test_extraction.py` 改为 import 复用（build_kb.py 保留本地版本，因其有差异化的 WARNING 逻辑且非测试脚本）。
**验证**：dryrun/test_extraction 的本地 `def list_pdfs` 计数为 0。

### 2026-06-17 #7 ✅ migrate_from_lightrag.py PG_TABLES 表名不完整
**发现来源**：full review
**严重度**：🟢 轻微
**现象**：`PG_TABLES` 缺 `lightrag_doc_full`（文档全文）和 `lightrag_doc_chunks`（文档分块），workspace 改名时这两张表不会跟着改。
**根因**：编写时未对照 LightRAG 完整表清单。
**影响**：一次性迁移脚本，且已执行过，影响极小。但若重跑会遗漏。
**修复**：`scripts/migrate_from_lightrag.py` — 补全两张表，注释标注"与 LightRAG 1.4.16 一致"。
**验证**：`'lightrag_doc_full' in migrate` && `'lightrag_doc_chunks' in migrate`。

### 2026-06-17 #8 ✅ Agent.md 数据快照表名不完整
**发现来源**：full review
**严重度**：🟢 轻微
**现象**：数据快照表列了 7 张表，缺 `lightrag_doc_full` 和 `lightrag_doc_chunks`，且未说明 `full_entities` 不带 `doc_` 前缀的约定。
**根因**：文档编写时遗漏。
**影响**：文档完整性，不影响功能。
**修复**：`Agent.md` — 补全两张表（行数标"—"未单独核对），加注表名前缀约定说明。
**验证**：人工核对。

### 2026-06-17 #9 ✅ extraction_report.py 孤立实体检测是 TODO
**发现来源**：full review
**严重度**：🟢 轻微
**现象**：`detect_quality_issues` 注释声称检测孤立实体，但实际只用 `rel_sample`（前 20 条关系）粗略估计，没有真正计算。
**根因**：实现与文档描述不符。
**影响**：质量报告的孤立实体指标不准。
**修复**：`scripts/extraction_report.py` — `fetch_entity_quality` 增加查全量关系的 source/target 集合；`detect_quality_issues` 用真实 `connected_names` 计算孤立实体占比，超 50% 才告警。
**验证**：`'connected_names' in fetch返回值`；检测逻辑用全量集合。

### 2026-06-17 #10 ✅ server.py 用了已废弃的 @app.on_event
**发现来源**：full review
**严重度**：🟢 轻微
**现象**：`@app.on_event("startup")` 在 FastAPI 0.115 已废弃，会告警，推荐用 lifespan。
**根因**：代码用旧 API。
**影响**：启动告警，未来版本可能不兼容。
**修复**：`knowlight/api/server.py` — 改用 `@asynccontextmanager` 的 lifespan，在 `FastAPI(lifespan=lifespan)` 构造时传入；加 `contextlib.asynccontextmanager` import。
**验证**：`'lifespan=lifespan' in server.py`；`'on_event' not in server.py`；`from knowlight.api.server import app` 导入成功。

---

## 使用说明

- **发现新 issue 时**：在"最新 issue"上方按模板新增一条，编号递增。
- **修复后**：把状态改成 ✅，补全"修复"和"验证"字段。
- **暂不处理**：状态标 ⏸️ 并说明理由（如"一次性脚本已执行过"、"依赖上游修复"）。
- **不要删除历史记录**：即使已修复，保留作为知识沉淀，避免同类问题复发。
- **定期回顾**：🔴 严重 issue 应优先处理；⏸️ 的 issue 定期评估是否可以处理。
