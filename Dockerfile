# =====================================================================
# knowlight — 生产镜像 Dockerfile
# ---------------------------------------------------------------------
# 多阶段构建：builder 装 CPU 版 torch（精简镜像体积），runtime 只装运行时依赖
# =====================================================================

# ---- 第一阶段：构建依赖 ----
FROM python:3.11-slim AS builder

WORKDIR /build
COPY requirements.txt .

# apt-get 加重试，pip 一次性装全部依赖（torch CPU 版）
#
# torch 的处理（关键，避免误装 2GB+ CUDA 版）：
#   requirements.txt 顶部已配 --extra-index-url 指向 PyTorch CPU index，
#   且 torch==2.12.0+cpu 显式锁定 CPU wheel（+cpu tag 只有 CPU index 有）。
#   所以一步 pip install -r requirements.txt 即可，无需分两步。
RUN for i in 1 2 3; do apt-get update && apt-get install -y --no-install-recommends gcc g++ && break || sleep 10; done && \
    pip install --no-cache-dir --prefix=/install --timeout=600 \
      -r requirements.txt

# ---- 第二阶段：运行时镜像 ----
FROM python:3.11-slim

LABEL maintainer="knowlight"
LABEL description="领域可插拔的 GraphRAG 知识库系统"

# ---- 运行时系统依赖 + PostgreSQL 16 客户端工具 ----
# libgomp1: PyMuPDF 需要
# postgresql-client-16: entrypoint.sh 用 pg_restore/psql/pg_isready 恢复 dump。
#   ⚠️ 必须锁 PG16（与 postgres 容器 pgvector/pgvector:pg16 一致）。
#   Debian trixie 默认源是 PG17（会注入 transaction_timeout，PG16 不认识），故用 PGDG 源锁 16。
#   PGDG 的 libpq5 依赖 libldap-2.5-0（trixie 改名 libldap2），显式装 libldap2 满足。
RUN apt-get update && \
    apt-get install -y --no-install-recommends curl ca-certificates gnupg libgomp1 libldap2 && \
    curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc | \
        gpg --dearmor -o /etc/apt/trusted.gpg.d/postgresql.gpg && \
    echo "deb [signed-by=/etc/apt/trusted.gpg.d/postgresql.gpg] https://apt.postgresql.org/pub/repos/apt trixie-pgdg main" \
        > /etc/apt/sources.list.d/pgdg.list && \
    apt-get update && \
    apt-get install -y --no-install-recommends postgresql-client-16 && \
    rm -rf /var/lib/apt/lists/* && \
    pg_isready --version && pg_restore --version && psql --version

# ---- 从 builder 复制 Python 包 ----
COPY --from=builder /install /usr/local

WORKDIR /app

# ---- 复制依赖清单 + 安装 knowlight 包 ----
# 顺序很重要：先 COPY 依赖清单并 pip install，再 COPY 源码。
# 这样改 .py 源码时，前两层缓存（依赖清单 / pip install）不失效，build 更快。
# --extra-index-url：pyproject.toml 含 torch==2.12.0+cpu，需 CPU index 才能找到 wheel
COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu -e .

# ---- 复制项目源码（改这里面的文件只需 restart，不需 --build 重新装依赖）----
# 这三个目录都被 docker-compose.yml 的 volume 挂载覆盖，COPY 只作 fallback
# （裸 docker run 不走 compose 时用镜像里的版本）。
COPY knowlight/ ./knowlight/
COPY scripts/ ./scripts/
# tools/ 含 PG schema 修复 SQL（entrypoint.sh dump 恢复后 -f 执行；compose 挂载，改后 restart 即生效）
COPY tools/ ./tools/

# ---- 入口脚本 ----
COPY entrypoint.sh /opt/entrypoint.sh
RUN sed -i 's/\r$//' /opt/entrypoint.sh && chmod +x /opt/entrypoint.sh

# ---- 端口 ----
EXPOSE 8000

# 以下目录通过 volume 挂载，不打入镜像：
# - models/              (约 4.3GB 嵌入模型)
# - datasets/            (领域资料 PDF)
# - knowledge_bases/     (知识库数据与配置)
# - .env                 (API 密钥)

ENTRYPOINT ["/opt/entrypoint.sh"]
CMD ["serve"]
