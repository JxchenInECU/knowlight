"""层1：纯解析验证 —— 零 token、零 PG、零 API。

拦住 80% 的 profile 问题（正则/skip/分块/分类），几秒出结果。
不初始化 LightRAG、不连 PG、不调 API。

用法：
  python scripts/dryrun_profile.py --kb autosar_r25_11
  python scripts/dryrun_profile.py --kb autosar_r25_11 --limit 2          :: 只解析前2个PDF
  python scripts/dryrun_profile.py --kb autosar_r25_11 --sample-chunks 5  :: 抽样打印5个chunk全文

报告输出（终端 + JSON 双输出）：
  - 统计概览：PDF 匹配数 / chunk 总数 / 大小分布 / content_type 分布
  - 按文件明细：每个 PDF 的 doc_type/module/chunk 数/跳过章节
  - 抽样 chunk 全文：肉眼检查页眉清洗、章节边界、分块质量
  - 异常高亮：0 chunk 文件、classify 未生效等

测试隔离：报告写到 knowledge_bases/<kb>_test/rag_storage/dryrun_report.json
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

# bootstrap：确保能 import knowlight 和 _testkit（同目录脚本）
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from knowlight.core.config import load_kb_config
from knowlight.core.parser import parse_pdf, analyze_toc, chunk_by_page
from knowlight.profiles import load_profile
from _testkit import list_pdfs, list_unmatched_pdfs


def chunk_size_bucket(length: int) -> str:
    """chunk 大小分桶。"""
    if length < 500:
        return "<500"
    elif length < 1200:
        return "500-1200"
    elif length <= 2000:
        return "1200-2000"
    else:
        return ">2000"


def run_dryrun(kb_name: str, limit: int, sample_chunks: int) -> dict:
    """执行纯解析验证，返回报告 dict。"""
    # 生产 config（只读 profile + doc_dir）
    prod_cfg = load_kb_config(kb_name)
    profile = load_profile(prod_cfg.profile)
    doc_dir = prod_cfg.doc_dir

    # ---- 扫描 PDF ----
    matched = list_pdfs(doc_dir, profile)
    unmatched = list_unmatched_pdfs(doc_dir, profile)
    pdfs_to_parse = matched[:limit] if limit > 0 else matched

    print(f"\n扫描 PDF 目录: {doc_dir}")
    print(f"  匹配 FILENAME_REGEX: {len(matched)} 个")
    if unmatched:
        print(f"  ⚠️ 未匹配（FILENAME_REGEX 漏判）: {len(unmatched)} 个")
        for f in unmatched[:10]:
            print(f"     - {f.name}")
        if len(unmatched) > 10:
            print(f"     ... 共 {len(unmatched)} 个")
    if limit > 0 and len(matched) > limit:
        print(f"  --limit {limit}：只解析前 {limit} 个")

    # ---- 逐文件解析（零 LLM/PG） ----
    all_chunks = []
    file_details = []
    t0 = time.perf_counter()

    for i, pdf_path in enumerate(pdfs_to_parse):
        print(f"  [{i + 1}/{len(pdfs_to_parse)}] {pdf_path.name}", end=" ", flush=True)
        try:
            ts = time.perf_counter()
            chunks = parse_pdf(pdf_path, profile, prod_cfg.version)
            elapsed = time.perf_counter() - ts

            # 同步检测 TOC 状况 + 无书签时预览降级（一次打开，复用 doc）
            import fitz
            doc = fitz.open(str(pdf_path))
            try:
                toc_info = analyze_toc(doc, profile)
                toc_status = toc_info["status"]

                # 无书签时预览降级效果（复用同一个 doc，不重复打开）
                fallback_preview = None
                if toc_status == "no_bookmark":
                    fb_meta = profile.parse_filename(pdf_path, prod_cfg.version)
                    if fb_meta:
                        fb_chunks = chunk_by_page(doc, fb_meta, profile, prod_cfg.version)
                        fallback_preview = len(fb_chunks)
            finally:
                doc.close()

            if toc_status == "no_bookmark":
                print(f"→ {len(chunks)} chunks ({elapsed:.1f}s) [⚠️ 无书签，降级可产 {fallback_preview} chunks]")
            elif toc_status == "regex_mismatch":
                sample = toc_info["sample_titles"][0] if toc_info["sample_titles"] else ""
                print(f"→ {len(chunks)} chunks ({elapsed:.1f}s) [⚠️ 书签不匹配正则: '{sample}']")
            else:
                print(f"→ {len(chunks)} chunks ({elapsed:.1f}s)")

            # 提取文件元信息（来自第一个 chunk，所有 chunk 同源）
            meta = {
                "pdf_path": str(pdf_path),
                "pdf_name": pdf_path.name,
                "doc_type": chunks[0].doc_type if chunks else "",
                "module": chunks[0].module if chunks else "",
                "platform": chunks[0].platform if chunks else "",
                "chunk_count": len(chunks),
                "section_range": "",
                "toc_status": toc_status,
                "fallback_chunk_count": fallback_preview,
            }
            if chunks:
                sections = [c.section for c in chunks if not c.section.startswith("p")]
                if sections:
                    meta["section_range"] = f"{sections[0]} ~ {sections[-1]}"
            file_details.append(meta)
            all_chunks.extend(chunks)
        except Exception as e:
            print(f"→ FAILED: {e}")
            import traceback
            traceback.print_exc()
            file_details.append({
                "pdf_path": str(pdf_path),
                "pdf_name": pdf_path.name,
                "error": str(e),
                "chunk_count": 0,
            })

    total_elapsed = time.perf_counter() - t0

    # ---- 聚合统计 ----
    chunk_sizes = [len(c.content) for c in all_chunks]
    size_buckets = Counter(chunk_size_bucket(s) for s in chunk_sizes)
    type_dist = Counter(c.content_type for c in all_chunks)

    # ---- TOC 状况汇总 ----
    toc_summary = {"ok": 0, "no_bookmark": 0, "regex_mismatch": 0}
    no_bookmark_files = []
    regex_mismatch_files = []
    for f in file_details:
        ts = f.get("toc_status", "ok")
        toc_summary[ts] = toc_summary.get(ts, 0) + 1
        if ts == "no_bookmark":
            no_bookmark_files.append(f)
        elif ts == "regex_mismatch":
            regex_mismatch_files.append(f)

    # 异常检测
    anomalies = []
    zero_chunk_files = [f for f in file_details if f.get("chunk_count", 0) == 0]
    if zero_chunk_files:
        # 区分根因
        zero_no_bm = [f for f in zero_chunk_files if f.get("toc_status") == "no_bookmark"]
        zero_regex = [f for f in zero_chunk_files if f.get("toc_status") == "regex_mismatch"]
        zero_other = [f for f in zero_chunk_files if f.get("toc_status") not in ("no_bookmark", "regex_mismatch")]
        if zero_no_bm:
            anomalies.append(
                f"⚠️ {len(zero_no_bm)} 个 PDF 无书签导致 0 chunk。"
                f"用 build_kb.py --toc fallback 可按页码降级处理。"
            )
        if zero_regex:
            anomalies.append(
                f"⚠️ {len(zero_regex)} 个 PDF 书签不匹配 section_regex 导致 0 chunk。"
                f"需检查 profile 的 SECTION_REGEX（书签标题格式对不上）。"
            )
        if zero_other:
            anomalies.append(f"⚠️ {len(zero_other)} 个 PDF 解析出 0 chunk（skip 策略或其它原因）")
    if len(type_dist) == 1 and "overview" in type_dist:
        anomalies.append("⚠️ 所有 chunk 都是 overview 类型（classify_content 可能未生效，或文档确实无特殊类型）")
    huge_chunks = [c for c in all_chunks if len(c.content) > 2000]
    if huge_chunks:
        anomalies.append(f"⚠️ {len(huge_chunks)} 个 chunk > 2000 字符（可能 max_chars 配置不当或段落过长）")
    tiny_chunks = [c for c in all_chunks if len(c.content) < 100]
    if tiny_chunks:
        anomalies.append(f"⚠️ {len(tiny_chunks)} 个 chunk < 100 字符（可能章节边界切错或清洗过度）")

    # ---- 抽样 ----
    sample = []
    if sample_chunks > 0 and all_chunks:
        sample_picks = random.sample(all_chunks, min(sample_chunks, len(all_chunks)))
        for c in sample_picks:
            sample.append({
                "chunk_id": c.chunk_id,
                "doc_type": c.doc_type,
                "module": c.module,
                "section": c.section,
                "content_type": c.content_type,
                "length": len(c.content),
                "content": c.content,
            })

    report = {
        "kb_name": kb_name,
        "profile": prod_cfg.profile,
        "version": prod_cfg.version,
        "summary": {
            "pdf_matched": len(matched),
            "pdf_unmatched": len(unmatched),
            "pdf_parsed": len(pdfs_to_parse),
            "total_chunks": len(all_chunks),
            "avg_chunk_size": round(sum(chunk_sizes) / len(chunk_sizes), 1) if chunk_sizes else 0,
            "elapsed_sec": round(total_elapsed, 2),
        },
        "toc_summary": toc_summary,
        "no_bookmark_files": [{"name": f["pdf_name"], "fallback_chunks": f.get("fallback_chunk_count")} for f in no_bookmark_files],
        "regex_mismatch_files": [{"name": f["pdf_name"]} for f in regex_mismatch_files],
        "size_distribution": dict(size_buckets),
        "content_type_distribution": dict(type_dist),
        "file_details": file_details,
        "anomalies": anomalies,
        "sample_chunks": sample,
        "unmatched_pdfs": [f.name for f in unmatched],
    }
    return report


def print_report(report: dict, sample_chunks: int) -> None:
    """终端打印人类可读报告。"""
    s = report["summary"]
    print(f"\n{'=' * 70}")
    print("解析验证报告")
    print(f"{'=' * 70}")
    print(f"  PDF: {s['pdf_matched']} 匹配 / {s['pdf_unmatched']} 未匹配 / {s['pdf_parsed']} 已解析")
    print(f"  Chunks: {s['total_chunks']}（avg {s['avg_chunk_size']} 字符）")
    print(f"  耗时: {s['elapsed_sec']}s")

    print(f"\n[chunk 大小分布]")
    for bucket in ["<500", "500-1200", "1200-2000", ">2000"]:
        count = report["size_distribution"].get(bucket, 0)
        bar = "█" * min(count, 40)
        print(f"  {bucket:>10}: {count:>4} {bar}")

    print(f"\n[content_type 分布]")
    type_dist = report["content_type_distribution"]
    for ctype, count in sorted(type_dist.items(), key=lambda x: -x[1]):
        pct = count / s["total_chunks"] * 100 if s["total_chunks"] else 0
        print(f"  {ctype:>15}: {count:>4} ({pct:.1f}%)")

    # TOC 状况（无书签会影响解析质量，重点提示）
    ts = report.get("toc_summary", {})
    no_bm = report.get("no_bookmark_files", [])
    regex_mm = report.get("regex_mismatch_files", [])
    print(f"\n[TOC 书签状况]")
    print(f"  正常: {ts.get('ok', 0)} | 无书签: {ts.get('no_bookmark', 0)} | 书签不匹配正则: {ts.get('regex_mismatch', 0)}")
    if no_bm:
        print(f"  ⚠️ 无书签文件（可降级为按页码分块）：")
        for f in no_bm:
            fb = f.get("fallback_chunks")
            fb_info = f"（降级可产 {fb} chunks）" if fb is not None else ""
            print(f"     - {f['name']} {fb_info}")
        print(f"     → 构建时用: build_kb.py --toc fallback")
    if regex_mm:
        print(f"  ⚠️ 书签不匹配正则文件（需改 profile 的 SECTION_REGEX）：")
        for f in regex_mm[:5]:
            print(f"     - {f['name']}")

    print(f"\n[按文件明细]")
    for f in report["file_details"]:
        if "error" in f:
            print(f"  ❌ {f['pdf_name']}: ERROR {f['error']}")
        else:
            sec = f" | sections {f['section_range']}" if f["section_range"] else ""
            toc_tag = ""
            if f.get("toc_status") == "no_bookmark":
                toc_tag = " | ⚠️无书签"
            elif f.get("toc_status") == "regex_mismatch":
                toc_tag = " | ⚠️书签不匹配"
            print(f"  {f['pdf_name']}")
            print(f"     → {f['chunk_count']} chunks | {f['doc_type']}/{f['module']}{sec}{toc_tag}")

    if report["anomalies"]:
        print(f"\n[异常检测]")
        for a in report["anomalies"]:
            print(f"  {a}")

    if sample_chunks > 0 and report["sample_chunks"]:
        print(f"\n[抽样 chunk 全文]（{len(report['sample_chunks'])} 个）")
        for sc in report["sample_chunks"]:
            print(f"\n  ─── {sc['chunk_id']} ───")
            print(f"  type={sc['content_type']} | len={sc['length']} | section={sc['section']}")
            print(f"  {'─' * 60}")
            # 缩进打印，避免与终端宽度冲突
            for line in sc["content"].split("\n"):
                print(f"  {line}")
            print(f"  {'─' * 60}")


def main():
    parser = argparse.ArgumentParser(
        description="层1：纯解析验证（零 token/PG/API）。验证 profile 的正则/skip/分块/分类。"
    )
    parser.add_argument("--kb", required=True, help="知识库名（如 autosar_r25_11）")
    parser.add_argument("--limit", type=int, default=0,
                        help="只解析前 N 个 PDF（0 = 全部）")
    parser.add_argument("--sample-chunks", type=int, default=3,
                        help="抽样打印 N 个 chunk 全文（默认 3，0 = 不打印）")
    parser.add_argument("--no-save", action="store_true",
                        help="不保存 JSON 报告到测试目录")
    args = parser.parse_args()

    # 复用 _testkit 的横幅（保持视觉一致），但 dryrun 不写测试 workspace
    from _testkit import test_storage_dir
    print("=" * 70)
    print("[层1：纯解析验证] dryrun_profile.py")
    print("=" * 70)
    print(f"  KB:              {args.kb}")
    print(f"  PDF 源:          只读生产 doc_dir（不污染）")
    print(f"  PG / API:        不连接（零成本）")
    if not args.no_save:
        print(f"  报告输出:        {test_storage_dir(args.kb) / 'dryrun_report.json'}")
    print("=" * 70)

    random.seed(42)  # 抽样可复现
    report = run_dryrun(args.kb, args.limit, args.sample_chunks)
    print_report(report, args.sample_chunks)

    # 保存到测试目录（不污染生产 rag_storage）
    if not args.no_save:
        out_dir = test_storage_dir(args.kb)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / "dryrun_report.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print(f"\n📄 报告已保存: {out_path}")


if __name__ == "__main__":
    main()
