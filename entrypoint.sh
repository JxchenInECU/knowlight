#!/usr/bin/env bash
# =====================================================================
# knowlight 容器入口
# ---------------------------------------------------------------------
# 职责：
#   1. 等 postgres 服务就绪
#   2. 首次启动（目标库为空）时自动从 /backup/migration_backup.dump 恢复
#   3. 按 command 运行项目命令：
#        serve  → python -m knowlight.api.server
#        build  → python scripts/build_kb.py ...
#        query  → python scripts/query_kb.py ...
#        或直接 APP_CMD
#
# 自动恢复规则（只在库为空或无数据时触发，绝不覆盖已有数据）：
#   - 探测 lightrag_doc_status 表是否存在且行数 > 0
#   - 已有数据（行数 > 0）→ 跳过恢复
#   - 库为空（表不存在或行数=0）+ dump 存在 → pg_restore
#   - 恢复后校验行数，残缺（<1000）则告警
#
# 注意：故意不用 `set -e`。原因：本脚本有大量「探测性」命令（pg_isready / psql 查询），
# 它们在 PG 未就绪时返回非 0 是正常的控制流，不是错误。set -e 会让 `[ "$i" = "60" ] && {...}`
# 这种短路表达式在条件为假时误退出脚本。改用显式 `|| true` / `if` 控制流。
# =====================================================================

echo "[entrypoint] user=$(whoami)"

# ---- PG 连接参数（从环境变量读，与 docker-compose 对齐）----
PGHOST="${POSTGRES_HOST:-postgres}"
PGPORT="${POSTGRES_PORT:-5432}"
PGUSER="${POSTGRES_USER:-graphrag}"
PGDATABASE="${POSTGRES_DATABASE:-graphrag}"
export PGPASSWORD="${POSTGRES_PASSWORD:-graphrag123}"

DUMP_PATH="/backup/migration_backup.dump"

# ---------------------------------------------------------------------
# 1. 等 postgres 服务就绪（最长 60s）
#    compose 已配 depends_on: service_healthy，这里是兜底：
#    本地 docker run（不走 compose）或 healthcheck 配置变更时仍能正确等待。
# ---------------------------------------------------------------------
echo "[entrypoint] waiting for postgres at ${PGHOST}:${PGPORT} ..."
PG_READY=0
for i in $(seq 1 60); do
    if pg_isready -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -q; then
        echo "[entrypoint] postgres ready (after ${i}s)"
        PG_READY=1
        break
    fi
    sleep 1
done
if [ "$PG_READY" = "0" ]; then
    echo "[entrypoint] ⚠️ postgres 60s 内未就绪，继续启动（恢复/查询可能失败）"
fi

# ---------------------------------------------------------------------
# 2. 首次启动自动恢复 dump（仅在库为空时）
# ---------------------------------------------------------------------
if [ -f "$DUMP_PATH" ]; then
    # 探测 lightrag_doc_status 表是否存在 + 行数。
    # 用 to_regclass() 安全判断表是否存在（不存在返回 NULL，不报错）；
    # 存在则查行数。整个查询输出单个数字（0 = 空库或无表），tr 去掉 psql -tA 的前导空格。
    DOC_STATUS_ROWS=$(psql -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$PGDATABASE" -tAc \
        "SELECT COALESCE((SELECT reltuples::bigint FROM pg_class WHERE relname='lightrag_doc_status' AND relkind='r'), 0);" \
        2>/dev/null | tr -d '[:space:]')

    # 兜底：查询失败（PG 未就绪等）时 DOC_STATUS_ROWS 为空，按 0 处理（后续 pg_restore 会再失败一次）
    DOC_STATUS_ROWS="${DOC_STATUS_ROWS:-0}"

    if [ "$DOC_STATUS_ROWS" = "0" ]; then
        echo "[entrypoint] 🔧 开始完整恢复（含数据 + 索引 + 约束）..."
        echo "[entrypoint]    预计 15-30 分钟（HNSW 索引构建是大头，entity 索引约 10-20 分钟）。"
        echo "[entrypoint]    ⏳ 恢复期间 pg_restore 无进度输出，属正常，请勿中断（Ctrl+C 会导致恢复不完整）。"
        echo "[entrypoint]    可另开终端查 PG 行数看进度：docker exec knowlight-postgres psql -U graphrag -d graphrag -c 'SELECT count(*) FROM lightrag_doc_status;'"
        RESTORE_START=$(date +%s)
        # 先确保 pgvector 扩展存在（dump 里含扩展依赖，但 CREATE EXTENSION 需超级用户权限）
        # graphrag 用户是 graphrag 库的 owner，可创建 trusted 扩展；失败也不阻断（dump 自带扩展声明）
        psql -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$PGDATABASE" \
            -c "CREATE EXTENSION IF NOT EXISTS vector;" 2>/dev/null || true
        # 完整恢复：不限 section（数据 + 索引 + 约束一起恢复）。
        # migration_backup.dump 已内含 (workspace,id) UNIQUE 约束 + 3 个 HNSW 向量索引，
        # 完整 pg_restore 会自动重建它们，无需后续手动建索引/补约束。
        # 注意：不要加 --clean -j（并行+先删后建会在同名索引上死锁，见 PROJECT_STATE.md 坑#2）。
        # HNSW 索引在大数据集上构建较慢（entity 索引约 10-20 分钟），属正常现象。
        if pg_restore -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$PGDATABASE" \
            --no-owner --no-acl "$DUMP_PATH"; then
            RESTORE_END=$(date +%s)
            RESTORE_MIN=$(( (RESTORE_END - RESTORE_START) / 60 ))
            echo "[entrypoint] ✅ pg_restore 完成（耗时 ${RESTORE_MIN} 分钟），校验数据完整性..."
            # 兜底：补 UNIQUE 约束（万一用的是旧版 dump，缺约束则补上；已含则幂等跳过）。
            # 见 PROJECT_STATE.md 坑#3。新版 dump 已内含约束，此步通常无操作。
            psql -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$PGDATABASE" \
                -f /app/tools/fix_lightrag_unique_constraints.sql 2>/dev/null || true
            # 校验：恢复后 lightrag_doc_status 应有数万行，<1000 说明恢复不完整
            AFTER_ROWS=$(psql -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$PGDATABASE" -tAc \
                "SELECT COUNT(*) FROM lightrag_doc_status;" 2>/dev/null | tr -d '[:space:]')
            AFTER_ROWS="${AFTER_ROWS:-0}"
            if [ "$AFTER_ROWS" -lt 1000 ] 2>/dev/null; then
                echo "[entrypoint] ⚠️ 恢复后 lightrag_doc_status 仅 ${AFTER_ROWS} 行（预期 3 万+），恢复可能不完整！请检查 dump 文件和日志。"
            else
                echo "[entrypoint] ✅ 数据恢复完成（lightrag_doc_status: ${AFTER_ROWS} 行，含 HNSW 索引 + UNIQUE 约束）"
            fi
        else
            echo "[entrypoint] ⚠️ pg_restore 失败（退出码 $?）。可能 dump 损坏或 PG 不可用，请查日志。"
        fi
    else
        echo "[entrypoint] 库已有数据（lightrag_doc_status: ${DOC_STATUS_ROWS} 行），跳过恢复"
    fi
else
    echo "[entrypoint] $DUMP_PATH 不存在，跳过自动恢复（首次部署需把 dump 放到 knowledge_bases/backup/）"
fi

# ---------------------------------------------------------------------
# 3. 运行项目命令
# ---------------------------------------------------------------------
if [ -n "${APP_CMD:-}" ]; then
    echo "[entrypoint] APP_CMD=${APP_CMD}"
    exec bash -lc "${APP_CMD}"
fi

exec "$@"
