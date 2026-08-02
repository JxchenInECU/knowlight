r"""层3：提取质量报告 —— 评估小批量构建的实体质量。

配合 build_kb.py --benchmark N --test-workspace 使用：
  1. python scripts\build_kb.py --kb autosar_r25_11 --benchmark 30 --test-workspace
  2. python scripts\extraction_report.py --kb autosar_r25_11 --test

纯只读查询，零 token。

数据来源（混合查询，因为 entity_type 不在 PG）：
  - PG LIGHTRAG_VDB_ENTITY：entity_name + content(纯文本 "<name>\n<desc>") + chunk_ids
  - PG LIGHTRAG_VDB_RELATION：source_id + target_id + content(纯文本)
  - GraphML 图文件：entity_type（节点 d1 属性，PG 不存此字段）

报告内容：
  - 实体类型分布（核心指标："Other" 占比高 = ENTITY_TYPES 设计不足）
  - 每类抽样 3 个实体（看实体名 + description 质量）
  - 关系统计（数量、动词分布）
  - 质量异常检测（垃圾实体名、孤立实体、过度/不足提取）

⚠️ 注意：LightRAG 1.4.16 的 vdb_entity.content 是纯文本 "<name>\n<desc>"，**不是 JSON**，
entity_type 只写到 GraphML 节点的 entity_type 属性，PG 不存。所以类型分布必须从
GraphML 读取（见 load_entity_types_from_graphml）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from knowlight.core.config import get_pg_config, EMBEDDING_VDB_SUFFIX


# 向量表名（与 LightRAG 一致：lightrag_vdb_<kind>_<suffix>）
def vdb_entity_table() -> str:
    return f"lightrag_vdb_entity_{EMBEDDING_VDB_SUFFIX}"

def vdb_relation_table() -> str:
    return f"lightrag_vdb_relation_{EMBEDDING_VDB_SUFFIX}"

def vdb_chunks_table() -> str:
    return f"lightrag_vdb_chunks_{EMBEDDING_VDB_SUFFIX}"


def graphml_path(workspace: str) -> Path:
    """GraphML 图文件路径。位于 knowledge_bases/<workspace>/rag_storage/<workspace>/。

    生产 workspace（autosar_r25_11）→ knowledge_bases/autosar_r25_11/rag_storage/autosar_r25_11/
    测试 workspace（iso26262_test）  → knowledge_bases/iso26262_test/rag_storage/iso26262_test/

    目录名与 workspace 一致（生产 workspace=目录名；测试 workspace=<kb>_test 也是目录名）。
    """
    storage_dir = Path(__file__).resolve().parent.parent / "knowledge_bases" / workspace / "rag_storage"
    return storage_dir / workspace / "graph_chunk_entity_relation.graphml"


def load_entity_types_from_graphml(workspace: str) -> dict:
    """从 GraphML 图文件读 {entity_name: entity_type} 映射。

    LightRAG 1.4.16 把 entity_type 写到 GraphML 节点的 entity_type 属性（key=d1），
    PG 表不存此字段。本函数解析 GraphML 提取类型，供类型分布统计用。

    GraphML key 定义（节点属性）：
        d0=entity_id, d1=entity_type, d2=description, d3=source_id, ...

    Returns:
        {entity_name: entity_type} 映射。图文件缺失时返回 {}（上层降级为不报类型分布）。
    """
    path = graphml_path(workspace)
    if not path.exists():
        return {}

    # GraphML 用默认命名空间
    tree = ET.parse(path)
    root = tree.getroot()
    ns = {"g": "http://graphml.graphdrawing.org/xmlns"}

    # 找 entity_type 对应的 key id（节点属性）
    type_key_id = None
    for key in root.findall("g:key", ns):
        if key.get("attr.name") == "entity_type" and key.get("for") == "node":
            type_key_id = key.get("id")
            break

    if type_key_id is None:
        return {}

    # node id 通常就是 entity_name（LightRAG 用实体名作节点 id）
    result = {}
    for node in root.findall(".//g:node", ns):
        name = node.get("id", "")
        etype = ""
        for d in node.findall("g:data", ns):
            if d.get("key") == type_key_id:
                etype = (d.text or "").strip()
                break
        if name:
            result[name] = etype or "(空)"
    return result


# ====================================================================
# PG 查询
# ====================================================================

async def fetch_entity_quality(workspace: str) -> dict:
    """查 workspace 的实体质量。混合 PG（实体名/描述/关系）+ GraphML（entity_type）。

    entity_type 不在 PG 表（LightRAG 1.4.16 只写 GraphML），故从图文件读取类型映射。
    """
    import asyncpg
    pg = get_pg_config()
    conn = await asyncpg.connect(
        host=pg["host"], port=pg["port"],
        user=pg["user"], password=pg["password"],
        database=pg["database"],
    )
    try:
        ent_tbl = vdb_entity_table()
        rel_tbl = vdb_relation_table()
        chk_tbl = vdb_chunks_table()

        # 实体总数
        total_entities = await conn.fetchval(
            f"SELECT COUNT(*) FROM {ent_tbl} WHERE workspace=$1", workspace
        )

        if total_entities == 0:
            return {"total_entities": 0, "empty": True}

        # 全部实体：entity_name + content(纯文本 "<name>\n<desc>")
        ent_rows = await conn.fetch(
            f"SELECT entity_name, content FROM {ent_tbl} WHERE workspace=$1",
            workspace,
        )
        # 解析 content 为 (name, description)
        all_names = []
        name_to_desc = {}
        for r in ent_rows:
            nm = r["entity_name"] or ""
            ct = r["content"] or ""
            desc = ct.split("\n", 1)[1].strip() if "\n" in ct else ""
            all_names.append(nm)
            name_to_desc[nm] = desc

        # entity_type 从 GraphML 读取（PG 不存此字段）
        type_map = load_entity_types_from_graphml(workspace)
        if not type_map:
            print(f"⚠️ GraphML 未找到 entity_type（{graphml_path(workspace)}）。"
                  f"类型分布将不可用。可能 build 未生成图，或 LightRAG 版本变了。")

        # 类型分布：{type: count}，未在图中的实体记为 "(未知)"
        type_dist = Counter()
        samples = {}  # type -> [(name, desc)]
        for nm in all_names:
            t = type_map.get(nm, "(未知)")
            type_dist[t] += 1
            samples.setdefault(t, [])
            if len(samples[t]) < 3:
                samples[t].append({"name": nm, "desc": name_to_desc.get(nm, "")[:100]})

        # 关系（content 纯文本 "<keywords>\n<desc>"，取描述部分）
        total_relations = await conn.fetchval(
            f"SELECT COUNT(*) FROM {rel_tbl} WHERE workspace=$1", workspace
        )
        rel_rows = await conn.fetch(
            f"SELECT source_id, target_id, content FROM {rel_tbl} WHERE workspace=$1 LIMIT 20",
            workspace,
        )
        rel_sample = []
        for r in rel_rows:
            ct = r["content"] or ""
            desc = ct.split("\n", 1)[1].strip()[:80] if "\n" in ct else ""
            rel_sample.append({"src": r["source_id"], "tgt": r["target_id"], "desc": desc})

        # chunk 总数（用于计算平均实体密度）
        total_chunks = await conn.fetchval(
            f"SELECT COUNT(*) FROM {chk_tbl} WHERE workspace=$1", workspace
        )

        # 全量关系的 source/target 集合（用于孤立实体检测）
        connected_rows = await conn.fetch(
            f"SELECT source_id, target_id FROM {rel_tbl} WHERE workspace=$1",
            workspace,
        )
        connected_names = set()
        for r in connected_rows:
            connected_names.add(r["source_id"])
            connected_names.add(r["target_id"])

        return {
            "total_entities": total_entities,
            "type_dist": dict(type_dist),
            "samples": samples,
            "all_names": all_names,
            "total_relations": total_relations,
            "rel_sample": rel_sample,
            "connected_names": connected_names,
            "total_chunks": total_chunks,
            "empty": False,
        }
    finally:
        await conn.close()


# ====================================================================
# 质量分析
# ====================================================================

def detect_quality_issues(data: dict) -> list:
    """检测质量问题。"""
    issues = []
    if data.get("empty"):
        issues.append("❌ 实体表为空。build 是否成功？是否查错了 workspace？")
        return issues

    type_dist = data["type_dist"]
    total = data["total_entities"]

    # 1. "Other" 占比
    other_count = type_dist.get("Other", 0)
    if other_count / total > 0.3:
        issues.append(
            f"⚠️ 'Other' 类型占 {other_count}/{total} ({other_count/total:.0%})。"
            f"ENTITY_TYPES 覆盖不足，考虑增加类型或调整命名特征描述。"
        )

    # 2. 垃圾实体名
    garbage_patterns = [
        (r"^\d+(\.\d+)*$", "章节号"),
        (r"^R\d+-\d+$", "版本号"),
        (r"^(the|this|a|an)\s", "泛指短语"),
    ]
    garbage = []
    for name in data["all_names"]:
        for pat, reason in garbage_patterns:
            if re.match(pat, name, re.IGNORECASE):
                garbage.append({"name": name, "reason": reason})
                break
    if garbage:
        issues.append(
            f"⚠️ 发现 {len(garbage)} 个垃圾实体（章节号/版本号/泛指）。"
            f"EXTRACTION_SYSTEM_PROMPT 的'不应提取'指引需加强。"
        )
        for g in garbage[:5]:
            issues.append(f"     - {g['name']}（{g['reason']}）")

    # 3. 实体密度（每 chunk 平均实体数）
    chunks = data["total_chunks"]
    if chunks > 0:
        density = total / chunks
        if density > 15:
            issues.append(f"⚠️ 实体密度 {density:.1f}/chunk 过高，可能过度提取。")
        elif density < 2:
            issues.append(f"⚠️ 实体密度 {density:.1f}/chunk 过低，可能提取不足或分块过大。")

    # 4. 孤立实体（无任何关系连接）—— 用全量关系的 source/target 集合比对
    if data["total_relations"] == 0:
        issues.append("⚠️ 无关系提取。RELATION_TYPES 或 prompt 的关系指引可能有问题。")
    else:
        connected = data.get("connected_names", set())
        all_names = set(data["all_names"])
        isolated = all_names - connected
        if all_names:
            iso_ratio = len(isolated) / len(all_names)
            if iso_ratio > 0.5:
                issues.append(
                    f"⚠️ {len(isolated)}/{len(all_names)} ({iso_ratio:.0%}) 实体是孤立的"
                    f"（无关系连接）。关系提取覆盖不足，检查 prompt 的关系指引。"
                )

    return issues


# ====================================================================
# 打印
# ====================================================================

def print_report(workspace: str, data: dict):
    print(f"\n{'=' * 70}")
    print(f"提取质量报告")
    print(f"{'=' * 70}")
    print(f"  Workspace: {workspace}")

    if data.get("empty"):
        print(f"\n❌ 该 workspace 无实体数据。")
        print(f"  检查：build_kb.py --test-workspace 是否成功？")
        return

    print(f"  实体总数: {data['total_entities']}")
    print(f"  关系总数: {data['total_relations']}")
    print(f"  chunk 数: {data['total_chunks']}")
    if data["total_chunks"]:
        print(f"  实体密度: {data['total_entities']/data['total_chunks']:.1f} 实体/chunk")

    print(f"\n[实体类型分布]")
    total = data["total_entities"]
    for t, n in data["type_dist"].items():
        pct = n / total * 100
        bar = "█" * min(int(pct / 2), 30)
        flag = " ⚠️" if t == "Other" and pct > 30 else ""
        print(f"  {t:<20} {n:>5} ({pct:>5.1f}%) {bar}{flag}")

    print(f"\n[每类抽样]")
    for t, samples in data["samples"].items():
        print(f"  [{t}]")
        for s in samples:
            desc = s["desc"][:60] + ("..." if len(s["desc"]) > 60 else "")
            print(f"    {s['name']}")
            if desc:
                print(f"      → {desc}")

    if data["rel_sample"]:
        print(f"\n[关系抽样]（前 {len(data['rel_sample'])} 条）")
        for r in data["rel_sample"][:10]:
            print(f"  {r['src']} → {r['tgt']}")
            if r["desc"]:
                print(f"      {r['desc'][:60]}")

    issues = detect_quality_issues(data)
    if issues:
        print(f"\n[质量诊断]")
        for i in issues:
            print(f"  {i}")
    else:
        print(f"\n[质量诊断] ✅ 未发现明显问题")


# ====================================================================
# 主入口
# ====================================================================

def main():
    parser = argparse.ArgumentParser(
        description="层3：提取质量报告。查测试 workspace 的 PG VDB 表。"
    )
    parser.add_argument("--kb", required=True, help="知识库名（生产名，不带 _test）")
    # workspace 选择：--test（默认）/--prod/--workspace 三选一。
    # 用互斥组避免同时传 --test --prod 时行为反直觉（原实现 --test 有 default=True
    # 会吞掉 --prod）。--workspace 与前两者也互斥。
    ws_group = parser.add_mutually_exclusive_group()
    ws_group.add_argument("--test", action="store_true", default=True,
                        help="查测试 workspace（默认，推荐）")
    ws_group.add_argument("--prod", action="store_true",
                        help="查生产 workspace（只读，慎用——通常不需要）")
    ws_group.add_argument("--workspace", default="",
                        help="直接指定 workspace 名（覆盖 --test/--prod）")
    args = parser.parse_args()

    # 确定 workspace
    if args.workspace:
        workspace = args.workspace
    elif args.prod:
        from knowlight.core.config import load_kb_config
        workspace = load_kb_config(args.kb).workspace
        print(f"⚠️ 查生产 workspace '{workspace}'（只读）")
    else:
        from _testkit import test_workspace_name, assert_test_workspace
        workspace = test_workspace_name(args.kb)
        assert_test_workspace(workspace)

    print(f"查询 workspace: {workspace}")
    data = asyncio.run(fetch_entity_quality(workspace))
    print_report(workspace, data)


if __name__ == "__main__":
    main()
