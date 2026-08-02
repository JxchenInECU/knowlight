r"""清理测试产物 —— 交互式，一键删除某 KB 的所有测试数据。

删除内容：
  1. PG：所有含 workspace 列的表中 workspace='<kb>_test' 的行
     （动态扫描 information_schema，不依赖硬编码表清单——LightRAG 升级新增表也自动覆盖）
  2. 文件：knowledge_bases/<kb>_test/ 整个目录

安全机制：
  - workspace 必须以 _test 结尾（护栏，拒绝误删生产）
  - 删除前逐项展示（PG 各表行数 + 文件清单 + 大小），交互式 y/n 确认
  - 删除后校验生产 workspace 行数未变
  - --yes 跳过确认（脚本化场景）

用法：
  python scripts\clean_test.py --kb autosar_r25_11
  python scripts\clean_test.py --kb autosar_r25_11 --yes
"""
from __future__ import annotations

import argparse
import asyncio
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from knowlight.core.config import get_pg_config, load_kb_config


# 注：clean_test 不依赖硬编码表清单——scan_pg 用 information_schema 动态发现
# 所有含 workspace 列的表，确保 LightRAG 版本升级新增表时也能正确清理。



# ====================================================================
# 扫描阶段（只读，不动数据）
# ====================================================================

async def scan_pg(workspace: str) -> dict:
    """扫描测试 workspace 在各表的行数 + 生产 workspace 行数（校验用）。"""
    import asyncpg
    pg = get_pg_config()
    conn = await asyncpg.connect(
        host=pg["host"], port=pg["port"],
        user=pg["user"], password=pg["password"],
        database=pg["database"],
    )
    try:
        # 动态发现所有含 workspace 列的表（确保 LightRAG 新增表也能正确清理）
        table_names = await conn.fetch("""
            SELECT table_name FROM information_schema.columns
            WHERE column_name = 'workspace' AND table_schema = 'public'
            ORDER BY table_name
        """)
        tables = [r["table_name"] for r in table_names]

        test_counts = {}
        for tbl in tables:
            n = await conn.fetchval(
                f'SELECT COUNT(*) FROM "{tbl}" WHERE workspace=$1', workspace
            )
            if n > 0:  # 只列有数据的表
                test_counts[tbl] = n

        # 生产 workspace 行数快照（删除后对比）
        prod_workspace = None
        prod_counts = {}
        # 从 kb_name 推生产 workspace（去掉 _test）
        if workspace.endswith("_test"):
            prod_workspace = workspace[:-len("_test")]
            for tbl in tables:
                n = await conn.fetchval(
                    f'SELECT COUNT(*) FROM "{tbl}" WHERE workspace=$1', prod_workspace
                )
                prod_counts[tbl] = n

        return {
            "tables": tables,
            "test_counts": test_counts,
            "prod_workspace": prod_workspace,
            "prod_counts": prod_counts,
            "total_test_rows": sum(test_counts.values()),
        }
    finally:
        await conn.close()


def scan_files(test_dir: Path) -> list:
    """扫描测试目录的文件清单（带大小）。"""
    if not test_dir.exists():
        return []
    files = []
    for f in sorted(test_dir.rglob("*")):
        if f.is_file():
            size = f.stat().st_size
            files.append({
                "path": str(f.relative_to(test_dir)),
                "size": size,
            })
    return files


def human_size(n: int) -> str:
    """字节 → 人类可读。"""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


# ====================================================================
# 删除阶段
# ====================================================================

async def delete_pg(workspace: str, tables: list) -> dict:
    """删除测试 workspace 在各表的行。"""
    import asyncpg
    pg = get_pg_config()
    conn = await asyncpg.connect(
        host=pg["host"], port=pg["port"],
        user=pg["user"], password=pg["password"],
        database=pg["database"],
    )
    try:
        deleted = {}
        for tbl in tables:
            result = await conn.execute(
                f'DELETE FROM "{tbl}" WHERE workspace=$1', workspace
            )
            # result 形如 "DELETE 30"
            n = int(result.split()[-1]) if result.startswith("DELETE") else 0
            if n > 0:
                deleted[tbl] = n
        return deleted
    finally:
        await conn.close()


async def verify_prod_unchanged(prod_workspace: str, before_counts: dict) -> bool:
    """校验生产 workspace 行数未变。"""
    import asyncpg
    pg = get_pg_config()
    conn = await asyncpg.connect(
        host=pg["host"], port=pg["port"],
        user=pg["user"], password=pg["password"],
        database=pg["database"],
    )
    try:
        for tbl, before_n in before_counts.items():
            after_n = await conn.fetchval(
                f'SELECT COUNT(*) FROM "{tbl}" WHERE workspace=$1', prod_workspace
            )
            if after_n != before_n:
                print(f"❌ 生产数据变化！{tbl}: {before_n} → {after_n}")
                return False
        return True
    finally:
        await conn.close()


# ====================================================================
# 主流程
# ====================================================================

def main():
    parser = argparse.ArgumentParser(
        description="清理测试产物（PG + 文件）。交互式确认，默认不删生产。"
    )
    parser.add_argument("--kb", required=True, help="知识库名（生产名，不带 _test）")
    parser.add_argument("--yes", action="store_true",
                        help="跳过交互确认（脚本化场景）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只扫描不删除（查看会删什么）")
    args = parser.parse_args()

    from _testkit import test_workspace_name, test_kb_dir, assert_test_workspace
    workspace = test_workspace_name(args.kb)
    test_dir = test_kb_dir(args.kb)

    # 安全护栏
    assert_test_workspace(workspace)

    print("=" * 70)
    print("[清理测试产物] clean_test.py")
    print("=" * 70)
    print(f"  测试 workspace: {workspace}")
    print(f"  测试目录:      {test_dir}")
    print(f"  生产数据:      {args.kb}（不碰 ✅）")
    print("=" * 70)

    # ---- 扫描 ----
    print("\n扫描 PG...")
    pg_scan = asyncio.run(scan_pg(workspace))

    print(f"扫描文件... {test_dir}")
    files = scan_files(test_dir)
    total_file_size = sum(f["size"] for f in files)

    # ---- 展示将要删除的内容 ----
    print(f"\n{'─' * 70}")
    print("即将删除：")
    print(f"{'─' * 70}")

    if pg_scan["test_counts"]:
        print(f"\n[PG] workspace='{workspace}'（{pg_scan['total_test_rows']} 行）")
        for tbl, n in pg_scan["test_counts"].items():
            print(f"  {tbl:<45} {n:>6} 行")
    else:
        print(f"\n[PG] workspace='{workspace}' 无数据")

    if files:
        print(f"\n[文件] {test_dir}（{len(files)} 个文件，{human_size(total_file_size)}）")
        for f in files[:15]:
            print(f"  {human_size(f['size']):>10}  {f['path']}")
        if len(files) > 15:
            print(f"  ... 共 {len(files)} 个文件")
    else:
        print(f"\n[文件] {test_dir} 不存在")

    if not pg_scan["test_counts"] and not files:
        print("\n✅ 无测试产物需要清理。")
        return

    if args.dry_run:
        print(f"\n[--dry-run] 仅扫描，未删除。")
        return

    # ---- 交互确认 ----
    if not args.yes:
        print(f"\n{'─' * 70}")
        print(f"⚠️  以上操作不可恢复。生产数据 {args.kb} 不会受影响。")
        answer = input(f"确认删除测试产物？[y/N]: ").strip().lower()
        if answer not in ("y", "yes"):
            print("已取消。")
            return

    # ---- 执行删除 ----
    print(f"\n删除 PG 数据...")
    deleted = asyncio.run(delete_pg(workspace, list(pg_scan["test_counts"].keys())))
    for tbl, n in deleted.items():
        print(f"  ✓ {tbl}: 删除 {n} 行")

    print(f"\n删除文件...")
    if test_dir.exists():
        shutil.rmtree(test_dir)
        print(f"  ✓ {test_dir}")
    else:
        print(f"  （目录不存在，跳过）")

    # ---- 生产完整性校验 ----
    if pg_scan["prod_workspace"] and pg_scan["prod_counts"]:
        print(f"\n校验生产数据完整性（{pg_scan['prod_workspace']}）...")
        ok = asyncio.run(verify_prod_unchanged(
            pg_scan["prod_workspace"], pg_scan["prod_counts"]
        ))
        if ok:
            print(f"  ✅ 生产数据 {pg_scan['prod_workspace']} 行数未变")
        else:
            print(f"  ❌ 生产数据发生变化！请立即检查！")
            sys.exit(1)

    print(f"\n✅ 清理完成。")


if __name__ == "__main__":
    main()
