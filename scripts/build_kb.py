"""知识库构建脚本 —— 构建/增量构建/全新构建。

用法：
  # 增量构建（默认，跳过已处理 chunk）
  python scripts/build_kb.py --kb autosar_r25_11

  # 全新构建（清空已有数据，慎用）
  python scripts/build_kb.py --kb iso26262 --full

  # 基准测试（只处理前 N 个 chunk）
  python scripts/build_kb.py --kb autosar_r25_11 --benchmark 100

  # 指定并行度
  python scripts/build_kb.py --kb autosar_r25_11 --parallel 16

设计：
  - 默认增量模式，保护已有数据
  - --full 必须显式指定，且会先清空该 workspace 的 doc_status
  - 解析缓存（parsed_chunks_cache.json）支持断点续传
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from collections import defaultdict
from pathlib import Path

# 确保能 import knowlight 包
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# 禁用系统代理（避免 httpx 走挂掉的代理）
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
    os.environ[_k] = ""
os.environ["no_proxy"] = "*"
os.environ["PYTHONIOENCODING"] = "utf-8"
# PG 环境变量默认值由 knowlight.core.config 模块加载时注入（单一数据源）


def preload_native():
    """预加载 native 包（Windows 上 DLL 锁问题需重试）。"""
    for pkg in ["torch", "sklearn", "sentence_transformers"]:
        print(f"  loading {pkg}...", end=" ", flush=True)
        for i in range(30):
            try:
                __import__(pkg)
                print("OK")
                break
            except (PermissionError, ImportError):
                if i < 29:
                    time.sleep(3)
                else:
                    raise


def verify_pg():
    """验证 PG 连接 + pgvector 扩展可用。"""
    import asyncio
    import asyncpg
    from knowlight.core.config import get_pg_config

    async def _verify():
        pg = get_pg_config()
        conn = await asyncpg.connect(
            host=pg["host"], port=pg["port"],
            user=pg["user"], password=pg["password"],
            database=pg["database"],
        )
        version = await conn.fetchval("SELECT version()")
        has_vector = await conn.fetchval(
            "SELECT installed_version FROM pg_available_extensions WHERE name='vector'"
        )
        await conn.close()
        return version, has_vector

    version, vector_ver = asyncio.run(_verify())
    print(f"  PostgreSQL: {version.split(',')[0]}")
    print(f"  pgvector: {vector_ver or 'NOT INSTALLED'}")
    if not vector_ver:
        print("  ERROR: pgvector extension not available!")
        sys.exit(1)


def list_pdfs(doc_dir: Path, profile) -> list[Path]:
    """列出 doc_dir 下所有匹配 profile 文件名规则的 PDF。"""
    if not doc_dir.exists():
        print(f"  WARNING: doc_dir 不存在: {doc_dir}")
        return []
    pdfs = []
    for f in sorted(doc_dir.rglob("*.pdf")):
        if profile.parse_filename(f, "test") is not None:
            pdfs.append(f)
    return pdfs


def scan_toc_status(pdfs: list, profile) -> tuple[list, list]:
    """预扫描所有 PDF 的 TOC（书签）状况。

    返回 (no_bookmark_pdfs, regex_mismatch_pdfs)，每项是 (pdf_path, sample_titles)。
    正常文档不在返回里。这是只读扫描，不解析正文。

    用于 build 前给用户提示，避免解析到一半才发现无书签。
    """
    import fitz
    from knowlight.core.parser import analyze_toc

    no_bookmark = []
    regex_mismatch = []
    for pdf_path in pdfs:
        try:
            doc = fitz.open(str(pdf_path))
            toc_info = analyze_toc(doc, profile)
            doc.close()
            if toc_info["status"] == "no_bookmark":
                no_bookmark.append(pdf_path)
            elif toc_info["status"] == "regex_mismatch":
                regex_mismatch.append((pdf_path, toc_info["sample_titles"]))
        except Exception as e:
            print(f"  TOC 扫描失败 {pdf_path.name}: {e}")
    return no_bookmark, regex_mismatch


def prompt_toc_strategy(no_bookmark: list, regex_mismatch: list) -> str:
    """交互式询问无书签 PDF 的处理策略。

    返回 'skip' 或 'fallback' 或 'abort'。
    regex_mismatch 总是提示（无论选择什么都会跳过这些文件，因为降级无意义）。
    """
    print(f"\n{'!' * 70}")
    print(f"!  TOC 状况检查")
    print(f"{'!' * 70}")

    if no_bookmark:
        print(f"\n⚠️ {len(no_bookmark)} 个 PDF 无书签（无法按章节解析）：")
        for p in no_bookmark[:10]:
            print(f"     - {p.name}")
        if len(no_bookmark) > 10:
            print(f"     ... 共 {len(no_bookmark)} 个")
        print(f"  降级模式：按页码分块（每 5 页一个 chunk，粗粒度，仍可用但不精确）")

    if regex_mismatch:
        print(f"\n⚠️ {len(regex_mismatch)} 个 PDF 有书签但不匹配 section_regex（profile 正则问题）：")
        for p, samples in regex_mismatch[:5]:
            print(f"     - {p.name}")
            for s in samples[:2]:
                print(f"         样例标题: {s}")

    if not no_bookmark and not regex_mismatch:
        return "skip"  # 正常情况，不该走到这

    if not no_bookmark:
        # 只有 regex_mismatch，无降级选项
        print(f"\n无书签的文件才能降级。regex_mismatch 的文件将被跳过（需修 profile 正则）。")
        print(f"继续构建（跳过这些文件）？[Y/n]: ", end="", flush=True)
        ans = input().strip().lower()
        return "skip" if ans in ("", "y", "yes") else "abort"

    # 有无书签文件，提供完整选项
    while True:
        print(f"\n选择无书签文件的处理方式：")
        print(f"  [f]allback  按页码降级（regex_mismatch 的仍跳过）")
        print(f"  [s]kip      跳过所有问题文件")
        print(f"  [a]bort     中止构建")
        print(f"> ", end="", flush=True)
        ans = input().strip().lower()
        if ans in ("f", "fallback"):
            return "fallback"
        elif ans in ("s", "skip", ""):
            return "skip"
        elif ans in ("a", "abort", "q", "quit"):
            return "abort"
        print(f"无效输入，请选 f/s/a")


def save_chunks_cache(chunks, cache_path: Path):
    """保存解析缓存（原子写入）。"""
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if cache_path.exists():
        with open(cache_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = {}
    for c in chunks:
        data[c.chunk_id] = {
            "content": c.content,
            "platform": c.platform,
            "doc_type": c.doc_type,
            "module": c.module,
            "section": c.section,
            "content_type": c.content_type,
        }
    tmp = cache_path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp.replace(cache_path)


def load_chunks_cache(cache_path: Path, profile, version: str):
    """从缓存加载 chunks。"""
    from knowlight.core.chunk import Chunk
    with open(cache_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    chunks = []
    for chunk_id, d in data.items():
        meta_tag = profile.build_meta_tag(chunk_id, d, d.get("content_type", ""))
        chunks.append(Chunk(
            chunk_id=chunk_id,
            platform=d.get("platform", ""),
            doc_type=d.get("doc_type", ""),
            module=d.get("module", ""),
            version=version,
            section=d.get("section", ""),
            content_type=d.get("content_type", ""),
            content=d.get("content", ""),
            content_for_rag=d.get("content", "") + meta_tag,
        ))
    return chunks


def save_chunk_metadata(chunks, meta_path: Path):
    """保存 chunk_metadata.json。"""
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    meta = {}
    if meta_path.exists():
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
    for c in chunks:
        meta[c.chunk_id] = {
            "chunk_id": c.chunk_id,
            "module": c.module,
            "doc_type": c.doc_type,
            "platform": c.platform,
            "section": c.section,
            "content_type": c.content_type,
        }
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)


def clear_workspace(workspace: str):
    """全量构建前清空 doc_status（让所有 chunk 重新处理）。"""
    import asyncio
    import asyncpg
    from knowlight.core.config import get_pg_config

    async def _clear():
        pg = get_pg_config()
        conn = await asyncpg.connect(
            host=pg["host"], port=pg["port"],
            user=pg["user"], password=pg["password"],
            database=pg["database"],
        )
        result = await conn.execute(
            "DELETE FROM lightrag_doc_status WHERE workspace=$1",
            workspace,
        )
        await conn.close()
        return result

    result = asyncio.run(_clear())
    print(f"  Cleared doc_status for workspace '{workspace}': {result}")


def _stratified_sample(chunks, n):
    """按 content_type 分层抽样 n 个 chunk，保证覆盖各类。

    各类按其总体占比分配名额，每类内部取前若干个（保持原文顺序）。
    避免简单 chunks[:n] 只取到排在前面的单一类型（如全取到 Vocabulary 术语）。
    适合层3 benchmark 验证：需要看到各类 content_type 的提取质量。
    """
    from collections import defaultdict, Counter
    by_type = defaultdict(list)
    for c in chunks:
        by_type[c.content_type].append(c)
    total = len(chunks)
    sampled = []
    # 每类按比例分配，至少 1 个（若该类存在）
    for ctype, group in by_type.items():
        quota = max(1, round(n * len(group) / total))
        sampled.extend(group[:quota])
    # 若超过 n（因每类至少1个），截断；若不足 n，从剩余补齐
    if len(sampled) > n:
        sampled = sampled[:n]
    elif len(sampled) < n:
        sampled_ids = {id(c) for c in sampled}
        for c in chunks:
            if id(c) not in sampled_ids:
                sampled.append(c)
                if len(sampled) >= n:
                    break
    return sampled


def main():
    parser = argparse.ArgumentParser(description="知识库构建")
    parser.add_argument("--kb", required=True,
                        help="知识库名（如 autosar_r25_11）")
    parser.add_argument("--full", action="store_true",
                        help="全量构建（清空已有 doc_status，慎用）")
    parser.add_argument("--benchmark", type=int, default=0,
                        help="基准测试模式：只处理 N 个 chunk（配合 --sample 控制抽样方式）")
    parser.add_argument("--sample", choices=["first", "mixed"], default="first",
                        help="benchmark 抽样方式：first=前N个(默认) | mixed=按content_type分层抽样(覆盖各类)")
    parser.add_argument("--parallel", type=int, default=8,
                        help="最大并行插入数（默认 8）")
    parser.add_argument("--no-cache", action="store_true",
                        help="不使用解析缓存，强制重新解析 PDF")
    parser.add_argument("--test-workspace", action="store_true",
                        help="测试模式：用 <kb>_test 作为 workspace（隔离生产，验证完用 clean_test.py 清理）")
    parser.add_argument("--toc", choices=["auto", "skip", "fallback"], default="auto",
                        help="无书签PDF的处理：auto(交互提示) | skip(跳过,默认行为) | fallback(按页码降级)")
    args = parser.parse_args()

    from knowlight.core.config import load_kb_config
    from knowlight.profiles import load_profile
    from knowlight.core.parser import parse_pdf
    from knowlight.core.engine import Engine

    # 加载配置
    kb_config = load_kb_config(args.kb)
    profile = load_profile(kb_config.profile)

    # 测试模式：切换到测试 workspace + 测试 storage_dir
    # 复用 _testkit，确保与其它测试脚本共享同一隔离边界
    if args.test_workspace:
        import sys as _sys
        _sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
        from _testkit import make_test_kb_config, assert_test_workspace
        original_kb = args.kb
        kb_config = make_test_kb_config(args.kb)
        assert_test_workspace(kb_config.workspace)  # 安全护栏
        print(f"  ⚠️ 测试模式：workspace={kb_config.workspace}")
        print(f"  ⚠️ 生产数据 {original_kb} 不受影响 ✅")
        print(f"  ⚠️ 清理命令: python scripts\\clean_test.py --kb {original_kb} --yes")

    print("=" * 70)
    print(f"knowlight 知识库构建")
    print("=" * 70)
    print(f"  知识库: {kb_config.kb_name}")
    print(f"  Profile: {profile.name} ({profile.display_name})")
    print(f"  Workspace: {kb_config.workspace}")
    print(f"  Version: {kb_config.version}")
    print(f"  Doc dir: {kb_config.doc_dir}")
    print(f"  模式: {'全量重建' if args.full else '增量构建'}")
    print(f"  并行: {args.parallel}")
    print("=" * 70)

    # 预加载 + 验证
    print("\nPre-loading native packages...")
    preload_native()
    print("\nVerifying PostgreSQL...")
    verify_pg()

    # 验证 API key
    from knowlight.core.config import get_llm_api_config
    api_cfg = get_llm_api_config()
    if not api_cfg["api_key"]:
        print("\nERROR: DEEPSEEK_API_KEY 未设置。请在 .env 或环境变量中配置。")
        sys.exit(1)
    print(f"API key: {api_cfg['api_key'][:4]}****")

    cache_path = kb_config.storage_dir / "parsed_chunks_cache.json"
    meta_path = kb_config.storage_dir / "chunk_metadata.json"

    # 全量模式：清空 doc_status
    if args.full:
        print(f"\n--full 模式：清空 workspace '{kb_config.workspace}' 的 doc_status")
        clear_workspace(kb_config.workspace)

    # ---- 解析 PDF ----
    chunks = []

    if not args.no_cache and cache_path.exists():
        print(f"\n从解析缓存加载: {cache_path.name}")
        chunks = load_chunks_cache(cache_path, profile, kb_config.version)
        print(f"  加载 {len(chunks)} chunks")
        if args.toc == "auto":
            print(f"  （跳过 TOC 预扫描；如需检查新增 PDF 的书签，加 --no-cache）")

    # 缓存为空或 --no-cache：重新解析 PDF
    if not chunks or args.no_cache:
        pdfs = list_pdfs(kb_config.doc_dir, profile)
        print(f"\n扫描 PDF: {len(pdfs)} 个匹配文件")
        if not pdfs:
            print(f"  doc_dir={kb_config.doc_dir} 下无匹配 PDF。")
            print(f"  检查 doc_dir_env='{kb_config.doc_dir_env}' 环境变量是否设置正确。")
            if not chunks:
                sys.exit(1)

        chunks = []
        # ---- TOC 预扫描：发现无书签时提示用户 ----
        toc_strategy = args.toc
        if toc_strategy == "auto":
            print(f"\n预扫描 TOC（书签）状况...")
            no_bm, regex_mm = scan_toc_status(pdfs, profile)
            if no_bm or regex_mm:
                toc_strategy = prompt_toc_strategy(no_bm, regex_mm)
                if toc_strategy == "abort":
                    print(f"\n已中止构建。")
                    sys.exit(0)
            else:
                toc_strategy = "skip"  # 全部正常
                print(f"  所有 {len(pdfs)} 个 PDF 书签正常 ✅")

        for i, pdf_path in enumerate(pdfs):
            print(f"  [{i+1}/{len(pdfs)}] {pdf_path.name}", end=" ", flush=True)
            try:
                t0 = time.perf_counter()
                pdf_chunks = parse_pdf(pdf_path, profile, kb_config.version,
                                       toc_strategy=toc_strategy)
                chunks.extend(pdf_chunks)
                elapsed = time.perf_counter() - t0
                print(f"→ {len(pdf_chunks)} chunks ({elapsed:.1f}s)")
            except Exception as e:
                print(f"→ FAILED: {e}")
                traceback.print_exc()

        # 保存缓存
        if chunks:
            save_chunks_cache(chunks, cache_path)
            save_chunk_metadata(chunks, meta_path)
            print(f"\n缓存保存: {len(chunks)} chunks")

    # ---- 基准测试模式 ----
    if args.benchmark:
        if args.sample == "mixed":
            # 按 content_type 分层抽样：各类按比例取，保证覆盖多种类型（避免全取某一类）
            chunks = _stratified_sample(chunks, args.benchmark)
            print(f"\n基准测试模式（mixed 分层抽样）：处理 {len(chunks)} chunks")
            from collections import Counter
            dist = Counter(c.content_type for c in chunks)
            print(f"  类型分布: {dict(dist)}")
        else:
            chunks = chunks[:args.benchmark]
            print(f"\n基准测试模式：只处理前 {len(chunks)} chunks")

    if not chunks:
        print("\n无 chunks 可构建。退出。")
        return

    # ---- 构建 KG ----
    print(f"\n{'=' * 70}")
    print(f"构建知识图谱: {len(chunks)} chunks (max_parallel={args.parallel})")
    print(f"Workspace: {kb_config.workspace}")
    est_hours = len(chunks) / 500
    print(f"预估时间: {est_hours:.1f} 小时 @ ~500 chunks/h")
    print("=" * 70)

    engine = Engine(profile, kb_config)
    engine.load_chunk_metadata()

    t_start = time.perf_counter()
    try:
        engine.build(
            chunks,
            max_parallel=args.parallel,
            incremental=not args.full,
        )
        elapsed = time.perf_counter() - t_start
        print(f"\n✅ 构建完成: {elapsed:.1f}s ({elapsed/3600:.1f}h)")
    except Exception as e:
        elapsed = time.perf_counter() - t_start
        print(f"\n❌ 构建失败 ({elapsed:.1f}s): {e}")
        traceback.print_exc()


if __name__ == "__main__":
    main()
