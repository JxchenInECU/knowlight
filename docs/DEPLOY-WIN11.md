# Win11 本地部署

> 适合开发调试，直接在 Windows 上运行，不需要 Docker。

## 前置条件

- **Python 3.11+**（`python --version` 确认；实测 Python 3.14 也可用）
- **PostgreSQL 16 + pgvector 扩展**（**必须**，数据全存在 PG 里）
- **AUTOSAR PDF 文档**（从原 lightrag 工程复用）

> ⚠️ **必须先装好 PG + pgvector 再跑迁移/查询**，否则 LightRAG 无法初始化存储。

---

## 步骤 0：安装 PostgreSQL 16 + pgvector（如尚未安装）

> 如果已有 lightrag 工程的 PG（`localhost:5432`），可跳过本步直接复用。

### 0a. 安装 PostgreSQL 16

用 winget 静默安装（推荐）：
```cmd
:: 下载安装包（约 348MB）
curl -L -o "%USERPROFILE%\Downloads\postgresql-16-installer.exe" "https://get.enterprisedb.com/postgresql/postgresql-16.14-2-windows-x64.exe"

:: 以【管理员身份】运行安装（静默，密码 graphrag123，端口 5432）
"%USERPROFILE%\Downloads\postgresql-16-installer.exe" --mode unattended --unattendedmodeui none --superpassword graphrag123 --servicename postgresql-16 --serverport 5432 --enable-components server,commandlinetools --disable-components stackbuilder,pgadmin
```
或双击安装包走图形界面（密码设 `graphrag123`、端口 `5432`）。

验证：
```cmd
set PGPASSWORD=graphrag123
"C:\Program Files\PostgreSQL\16\bin\psql.exe" -U postgres -c "SELECT version();"
```

### 0b. pgvector 扩展

> 推荐用工程内预编译版本（`tools/pgvector/prebuilt/`），秒级安装，无需编译。
> 详细步骤见 `tools/pgvector/README.md`（方式 A 预编译 / 方式 B 源码编译）。

**方式 A（推荐，秒级）**：以管理员身份执行，见 `tools/pgvector/README.md`。

**方式 B（从源码编译）**：需要 Visual Studio Build Tools，步骤见 `tools/pgvector/README.md`。

### 0c. 创建 graphrag 用户/库 + 启用扩展

```cmd
set PGPASSWORD=graphrag123
"C:\Program Files\PostgreSQL\16\bin\psql.exe" -U postgres -c "CREATE USER graphrag WITH PASSWORD 'graphrag123';"
"C:\Program Files\PostgreSQL\16\bin\psql.exe" -U postgres -c "CREATE DATABASE graphrag OWNER graphrag;"
"C:\Program Files\PostgreSQL\16\bin\psql.exe" -U postgres -d graphrag -c "CREATE EXTENSION IF NOT EXISTS vector;"
"C:\Program Files\PostgreSQL\16\bin\psql.exe" -U postgres -c "GRANT ALL PRIVILEGES ON DATABASE graphrag TO graphrag;"
```

验证 pgvector：
```cmd
"C:\Program Files\PostgreSQL\16\bin\psql.exe" -U graphrag -d graphrag -c "SELECT extname, extversion FROM pg_extension WHERE name='vector';"
:: 应显示: vector | 0.8.0
```

### 0d. 恢复知识库数据（从工程内 backup/）

```cmd
:: 从工程自带的 migration_backup.dump 完整恢复（1.6GB，约 15-30 分钟）
:: migration_backup.dump 已内含 (workspace,id) UNIQUE 约束 + 3 个 HNSW 向量索引，
:: 完整 pg_restore 会自动重建它们，无需后续手动建索引/补约束。
:: 注意：不要加 --clean -j（并行+先删后建会在同名索引死锁，见 PROJECT_STATE.md 坑#2）。
:: HNSW 索引在大数据集上构建较慢（entity 索引约 10-20 分钟），属正常现象。
set PGPASSWORD=graphrag123
"C:\Program Files\PostgreSQL\16\bin\pg_restore.exe" -U graphrag -d graphrag --no-owner --no-acl "knowledge_bases\backup\migration_backup.dump"

:: 兜底：补 UNIQUE 约束（旧版 dump 缺约束则补上；新版 dump 已含，此步幂等无操作）
"C:\Program Files\PostgreSQL\16\bin\psql.exe" -U graphrag -d graphrag -f "tools\fix_lightrag_unique_constraints.sql"
```

---

## 步骤 1：创建虚拟环境 + 安装依赖

```cmd
cd Z:\knowlight
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pip install -e .
```

### 2. 配置环境变量

```cmd
copy .env.example .env
```

编辑 `.env`，填入：
```env
DEEPSEEK_API_KEY=sk-你的实际key
AUTOSAR_DOC_DIR=E:\知识库\R25-11
```

> 工程自带 `knowledge_bases/backup/migration_backup.dump`（1.6GB 跨平台数据备份），
> 数据恢复已在步骤 0d 完成，无需额外迁移。

### 3. 验证查询

```cmd
python scripts\query_kb.py --kb autosar_r25_11 "Com 模块的作用是什么"
```

应返回正常的 AUTOSAR 知识库回答。

### 4. 启动 API 服务（可选）

```cmd
python -m knowlight.api.server
:: 或
knowlight serve
```

访问 `http://localhost:8000/docs` 查看 API 文档。

### 5. 增量构建（可选，加新文档时）

```cmd
:: 把新 PDF 放到 .env 里 AUTOSAR_DOC_DIR 指向的目录
python scripts\build_kb.py --kb autosar_r25_11
```

所有入口（query/build/serve）启动时都会自动加载项目根的 `.env`，
无需在命令行手动 `set` 环境变量；命令行显式 `set` 的值优先级更高。
增量模式自动跳过已处理 chunk，只处理新增的。

## 常见问题

| 问题 | 解决 |
|---|---|
| `asyncpg` 安装失败 | 确保 Visual C++ Build Tools 已安装 |
| PG 连接失败 | 检查 `.env` 或环境变量里的 `POSTGRES_*` |
| 模型加载失败 | 确认 `models\bge-m3\BAAI\bge-m3\` 下有 `pytorch_model.bin` |
| DLL 加载失败 | 以管理员权限重试，或关闭杀毒软件 |

## 日常使用

```cmd
:: 查询（交互模式）
python scripts\query_kb.py --kb autosar_r25_11

:: 查询（单次，pro 模型）
python scripts\query_kb.py --kb autosar_r25_11 -m pro "解释 PduR 的路由架构"

:: 列出所有知识库
python scripts\query_kb.py --list

:: 统一 CLI
knowlight list
knowlight query --kb autosar_r25_11 "问题"
```
