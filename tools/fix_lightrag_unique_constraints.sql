-- =====================================================================
-- 补建 LightRAG 表的 (workspace, id) UNIQUE 约束
-- ---------------------------------------------------------------------
-- 背景：migration_backup.dump 恢复的 schema 里，含 workspace 列的 lightrag
-- 表只有普通 btree 索引（非 UNIQUE）。但 LightRAG 1.4.16 所有 upsert 都用
--   ON CONFLICT (workspace, id) DO UPDATE/NOTHING
-- 这要求目标列有 UNIQUE 或 PRIMARY KEY 约束。普通索引不够，否则报错：
--   "没有匹配ON CONFLICT说明的唯一或者排除约束"
--   (asyncpg.exceptions.InvalidColumnReferenceError)
--
-- 影响：autosar_r25_11 等历史库不受影响（数据已写好，不触发新 upsert）；
--   但任何新知识库（如 iso26262）首次构建会必现此错误。
--
-- 修复：动态扫描所有同时含 workspace 和 id 列的 lightrag 表，补 UNIQUE 索引。
--   动态扫表的好处：自动覆盖 vdb_*_<embedding_suffix> 这类动态表名
--   （换嵌入模型时后缀变化，不必维护硬编码表名列表）。
--
-- 幂等：CREATE UNIQUE INDEX IF NOT EXISTS，重复执行安全。
--      已有同名索引跳过；已有不同名 UNIQUE 约束的表会因列相同而跳过创建（报 NOTICE）。
--
-- 调用方：
--   - Docker entrypoint.sh：dump 恢复后自动执行（psql -f 本文件）
--   - 本地部署：DEPLOY-WIN11.md / DEPLOY-LINUX.md 的手动恢复步骤
-- =====================================================================

DO $$
DECLARE
    t text;
BEGIN
    FOR t IN
        SELECT DISTINCT c.table_name
        FROM information_schema.columns c
        JOIN information_schema.columns c2
          ON c.table_name = c2.table_name AND c2.column_name = 'id'
        WHERE c.column_name = 'workspace'
          AND c.table_name LIKE 'lightrag_%'
        ORDER BY c.table_name
    LOOP
        BEGIN
            EXECUTE format(
                'CREATE UNIQUE INDEX IF NOT EXISTS %I ON %I (workspace, id)',
                'uniq_' || t || '_ws_id', t
            );
            RAISE NOTICE 'Created unique index on %', t;
        EXCEPTION
            -- 该表已有 (workspace,id) UNIQUE 约束（可能不同名）时跳过
            WHEN OTHERS THEN
                RAISE NOTICE 'Skipped %: %', t, SQLERRM;
        END;
    END LOOP;
END $$;
