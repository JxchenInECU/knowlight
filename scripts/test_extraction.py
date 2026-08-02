"""层2：单样本提取验证 —— 1 次 LLM 调用。

验证 EXTRACTION_SYSTEM_PROMPT 和 ENTITY_TYPES 设计。
自写 OpenAI 调用（不走 engine.py），不写 lightrag_llm_cache，不写 token_usage.json。

用法：
  # 选取一个 chunk 并提取（按 content_type 自动选）
  python scripts/test_extraction.py --kb autosar_r25_11 --pick api_def
  python scripts\test_extraction.py --kb autosar_r25_11 --chunk <chunk_id>

  # 打标签存档（用于后续对比）
  python scripts\test_extraction.py --kb autosar_r25_11 --pick api_def --label initial

  # 改完 prompt 后再次提取，打新标签
  python scripts\test_extraction.py --kb autosar_r25_11 --pick api_def --label added_negexamples

  # 对比两次结果
  python scripts\test_extraction.py --kb autosar_r25_11 --diff initial added_negexamples

测试隔离：结果存到 knowledge_bases/<kb>_test/rag_storage/extractions/<label>.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from knowlight.core.config import load_kb_config, get_llm_api_config
from knowlight.core.parser import parse_pdf
from knowlight.profiles import load_profile
from _testkit import list_pdfs


def load_chunks_for_test(prod_cfg, profile) -> list:
    """解析所有 PDF 得到 chunks（只读，不缓存到生产）。

    传 toc_strategy='fallback'，无书签 PDF 自动按页码降级——
    层2验证应能处理各种文档，不应因无书签而空手而归。
    """
    pdfs = list_pdfs(prod_cfg.doc_dir, profile)
    chunks = []
    failed = []
    for pdf_path in pdfs:
        try:
            chunks.extend(parse_pdf(pdf_path, profile, prod_cfg.version,
                                    toc_strategy="fallback"))
        except Exception as e:
            # 不静默吞异常——记录失败文件，至少让用户知道哪些 PDF 出了问题
            print(f"  ⚠️ 解析失败 {pdf_path.name}: {e}")
            failed.append(pdf_path.name)
    if failed:
        print(f"  {len(failed)} 个 PDF 解析失败（已跳过）：{failed}")
    return chunks


def select_chunk(chunks, pick: str, chunk_id: str):
    """选取目标 chunk。"""
    if chunk_id:
        for c in chunks:
            if c.chunk_id == chunk_id:
                return c
        raise ValueError(f"chunk_id '{chunk_id}' 不存在。可用: 见 dryrun_report.json")
    if pick:
        candidates = [c for c in chunks if c.content_type == pick]
        if not candidates:
            available = set(c.content_type for c in chunks)
            raise ValueError(
                f"没有 content_type='{pick}' 的 chunk。可用类型: {available}"
            )
        # 选该类型里中等长度的（最具代表性）
        candidates.sort(key=lambda c: len(c.content))
        return candidates[len(candidates) // 2]
    # 默认选第一个 api_def 或 overview
    for ctype in ("api_def", "config_table", "overview"):
        for c in chunks:
            if c.content_type == ctype:
                return c
    return chunks[0] if chunks else None


# ====================================================================
# LLM 调用（自写，绕开 engine —— 不写 llm_cache，不写 token_usage）
# ====================================================================

def call_extraction_llm(chunk, profile, kb_config, model_override: str = "") -> tuple[str, dict]:
    """直接调 DeepSeek 做实体提取。返回 (raw_response, token_usage)。

    抽取 engine.py:173-186 的 prompt 格式化逻辑，但不走 LightRAG，
    因此 lightrag_llm_cache 表不会被写。

    model_override 非空时覆盖 config 的 extraction 模型（用于 flash/pro A/B 对比）。
    """
    from openai import OpenAI

    api_cfg = get_llm_api_config()
    if not api_cfg["api_key"]:
        raise RuntimeError(
            "DEEPSEEK_API_KEY 未设置。set DEEPSEEK_API_KEY=sk-..."
        )

    client = OpenAI(api_key=api_cfg["api_key"], base_url=api_cfg["base_url"])

    # prompt 格式化（与 engine.py:173-178 完全一致）
    entity_types_str = ", ".join(profile.entity_types.keys())
    system_prompt = profile.extraction_system_prompt.format(
        entity_types=entity_types_str,
        tuple_delimiter="<|#|>",
        completion_delimiter="<|COMPLETE|>",
        examples="",
    )

    # 加载 glossary（与 engine.py:179-181 一致）
    from knowlight.core.engine import load_glossary
    glossary_block = load_glossary(kb_config)
    if glossary_block:
        system_prompt += "\n" + glossary_block

    # LightRAG 标准输入格式：带 magic header
    user_prompt = f"<|#|>{chunk.content_for_rag}"
    # engine.py:182-186 的占位符替换
    user_prompt = re.sub(
        r"\[[^\]]*organization[^\]]*\]",
        f"[{entity_types_str}]",
        user_prompt,
    )

    # 模型参数（从 config 读；fallback 与 engine.py:211 保持一致）
    ext_cfg = kb_config.models.get("extraction", {})
    model = model_override or ext_cfg.get("model", "deepseek-v4-flash")
    temperature = ext_cfg.get("temperature", 0.1)
    max_tokens = ext_cfg.get("max_tokens", 6144)
    print(f"  模型: {model}")

    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=temperature,
        max_tokens=max_tokens,
    )

    usage = {}
    if hasattr(response, "usage") and response.usage:
        usage = {
            "prompt_tokens": response.usage.prompt_tokens,
            "completion_tokens": response.usage.completion_tokens,
            "total_tokens": response.usage.total_tokens,
        }
    return response.choices[0].message.content, usage


# ====================================================================
# 结果解析
# ====================================================================

def parse_extraction_output(raw: str) -> dict:
    """解析 LightRAG 标准输出格式。

    格式：
        entity<|#|>name<|#|>type<|#|>description
        relation<|#|>src<|#|>tgt<|#|>keywords<|#|>description
        <|COMPLETE|>
    """
    entities = []
    relations = []

    for line in raw.split("\n"):
        line = line.strip()
        if not line or line == "<|COMPLETE|>":
            continue
        parts = [p.strip() for p in line.split("<|#|>")]
        if len(parts) < 2:
            continue
        kind = parts[0].lower()
        if kind == "entity" and len(parts) >= 4:
            entities.append({
                "name": parts[1],
                "type": parts[2],
                "description": parts[3],
            })
        elif kind == "relation" and len(parts) >= 5:
            relations.append({
                "source": parts[1],
                "target": parts[2],
                "keywords": parts[3],
                "description": parts[4],
            })
    return {"entities": entities, "relations": relations}


def detect_garbage_entities(entities: list) -> list:
    """检测疑似垃圾实体（章节号/版本号/泛指）。"""
    patterns = [
        (r"^\d+(\.\d+)*$", "章节号"),
        (r"^R\d+-\d+$", "版本号"),
        (r"^(the|this|a|an)\s", "泛指短语"),
        (r"^(module|function|section|chapter)$", "通用名词"),
    ]
    garbage = []
    for e in entities:
        for pat, reason in patterns:
            if re.match(pat, e["name"], re.IGNORECASE):
                garbage.append({"name": e["name"], "reason": reason})
                break
    return garbage


# ====================================================================
# 存档与对比
# ====================================================================

def extractions_dir(kb_name: str) -> Path:
    from _testkit import test_storage_dir
    d = test_storage_dir(kb_name) / "extractions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_extraction(kb_name: str, label: str, result: dict) -> Path:
    """存档单次提取结果。文件名 <seq>_<label>.json"""
    d = extractions_dir(kb_name)
    existing = sorted(d.glob("*.json"))
    seq = len(existing) + 1
    path = d / f"{seq:03d}_{label}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return path


def load_extraction(kb_name: str, label: str) -> dict:
    """按 label 加载历史提取（匹配 <seq>_<label>.json）。"""
    d = extractions_dir(kb_name)
    matches = list(d.glob(f"*_{label}.json"))
    if not matches:
        available = [f.stem for f in d.glob("*.json")]
        raise FileNotFoundError(
            f"标签 '{label}' 不存在。已存档: {available}"
        )
    with open(matches[0], "r", encoding="utf-8") as f:
        return json.load(f)


# ====================================================================
# 打印与对比
# ====================================================================

def print_extraction(result: dict, label: str = ""):
    entities = result["parsed"]["entities"]
    relations = result["parsed"]["relations"]

    print(f"\n{'=' * 70}")
    title = "提取结果"
    if label:
        title += f" [{label}]"
    print(title)
    print(f"{'=' * 70}")
    print(f"chunk_id: {result['chunk']['chunk_id']}")
    print(f"content_type: {result['chunk']['content_type']} | 长度: {result['chunk']['length']} 字符")
    u = result.get("token_usage", {})
    if u:
        print(f"token: {u.get('total_tokens', '?')} (prompt={u.get('prompt_tokens', '?')}, completion={u.get('completion_tokens', '?')})")
    print(f"\n[实体] {len(entities)} 个")

    # 按类型分组
    from collections import Counter
    type_dist = Counter(e["type"] for e in entities)
    for t, n in type_dist.most_common():
        pct = n / len(entities) * 100 if entities else 0
        print(f"  {t:>15}: {n} ({pct:.0f}%)")

    print()
    for e in entities:
        desc = e["description"][:80] + ("..." if len(e["description"]) > 80 else "")
        print(f"  [{e['type']}] {e['name']}")
        print(f"        {desc}")

    print(f"\n[关系] {len(relations)} 个")
    for r in relations:
        print(f"  {r['source']} ──{r['keywords']}──> {r['target']}")

    garbage = result["parsed"].get("garbage", [])
    if garbage:
        print(f"\n[⚠️ 疑似垃圾实体] {len(garbage)} 个")
        for g in garbage:
            print(f"  {g['name']}（{g['reason']}）")


def diff_extractions(kb_name: str, label_a: str, label_b: str):
    """对比两次提取结果。"""
    a = load_extraction(kb_name, label_a)
    b = load_extraction(kb_name, label_b)

    # 确保是同一 chunk 的对比（不同 chunk 对比意义不大）
    if a["chunk"]["chunk_id"] != b["chunk"]["chunk_id"]:
        print(f"⚠️ 两次提取基于不同 chunk：")
        print(f"  {label_a}: {a['chunk']['chunk_id']}")
        print(f"  {label_b}: {b['chunk']['chunk_id']}")
        print(f"对比仍会进行，但实体差异可能源自 chunk 差异。\n")

    ea = {e["name"]: e for e in a["parsed"]["entities"]}
    eb = {e["name"]: e for e in b["parsed"]["entities"]}

    names_a = set(ea.keys())
    names_b = set(eb.keys())
    common = names_a & names_b
    only_a = names_a - names_b  # A 有 B 没有（B 消失了）
    only_b = names_b - names_a  # B 新增
    type_changed = []
    for n in common:
        if ea[n]["type"] != eb[n]["type"]:
            type_changed.append((n, ea[n]["type"], eb[n]["type"]))

    ra = {(r["source"], r["target"]) for r in a["parsed"]["relations"]}
    rb = {(r["source"], r["target"]) for r in b["parsed"]["relations"]}

    print(f"\n{'=' * 70}")
    print(f"提取对比：{label_a} vs {label_b}")
    print(f"{'=' * 70}")
    print(f"  chunk: {a['chunk']['chunk_id']}")
    print(f"\n[实体总数] {len(ea)} → {len(eb)} ({len(eb) - len(ea):+d})")

    # 类型分布对比
    from collections import Counter
    ta = Counter(e["type"] for e in a["parsed"]["entities"])
    tb = Counter(e["type"] for e in b["parsed"]["entities"])
    all_types = sorted(set(ta) | set(tb), key=lambda t: -(ta.get(t, 0) + tb.get(t, 0)))
    print(f"\n[类型分布对比]")
    print(f"  {'类型':<20} {label_a:>10} → {label_b:>10}  变化")
    for t in all_types:
        na, nb = ta.get(t, 0), tb.get(t, 0)
        print(f"  {t:<20} {na:>10} → {nb:>10}  {nb - na:+d}")

    if only_b:
        print(f"\n[新增实体]（{label_b} 新提取，{len(only_b)} 个）")
        for n in sorted(only_b):
            print(f"  + {n} [{eb[n]['type']}]")
    if only_a:
        print(f"\n[消失实体]（{label_b} 不再提取，{len(only_a)} 个）")
        for n in sorted(only_a):
            print(f"  - {n} [{ea[n]['type']}]")

    if type_changed:
        print(f"\n[类型变化] {len(type_changed)} 个")
        for n, old_t, new_t in type_changed:
            print(f"  ~ {n}: {old_t} → {new_t}")

    # 垃圾实体对比
    ga = len(a["parsed"].get("garbage", []))
    gb = len(b["parsed"].get("garbage", []))
    if ga or gb:
        print(f"\n[垃圾实体] {ga} → {gb} ({gb - ga:+d})")

    print(f"\n[关系] {len(ra)} → {len(rb)} ({len(rb) - len(ra):+d})")


# ====================================================================
# 主入口
# ====================================================================

def main():
    parser = argparse.ArgumentParser(
        description="层2：单样本提取验证。1 次 LLM 调用，验证 prompt + ENTITY_TYPES 设计。"
    )
    parser.add_argument("--kb", required=True, help="知识库名")
    # 提取模式
    parser.add_argument("--pick", default="",
                        help="按 content_type 选 chunk（如 api_def / config_table / overview）")
    parser.add_argument("--chunk", default="",
                        help="指定 chunk_id")
    parser.add_argument("--label", default="",
                        help="为本次提取打标签存档（用于后续 --diff 对比）")
    parser.add_argument("--model", default="",
                        help="覆盖 extraction 模型（如 deepseek-v4-pro，做 A/B 对比用）")
    # 对比模式
    parser.add_argument("--diff", nargs=2, metavar=("LABEL_A", "LABEL_B"),
                        help="对比两次存档的提取结果")
    args = parser.parse_args()

    # ---- 对比模式 ----
    if args.diff:
        diff_extractions(args.kb, args.diff[0], args.diff[1])
        return

    # ---- 提取模式 ----
    from _testkit import print_test_banner
    print_test_banner(args.kb, "test_extraction.py [层2 单样本提取]")

    prod_cfg = load_kb_config(args.kb)
    profile = load_profile(prod_cfg.profile)

    # API key 预检
    if not get_llm_api_config()["api_key"]:
        print("\nERROR: DEEPSEEK_API_KEY 未设置")
        sys.exit(1)

    print(f"\n解析 PDF 选取 chunk...")
    chunks = load_chunks_for_test(prod_cfg, profile)
    print(f"  共 {len(chunks)} chunks")
    if not chunks:
        print("ERROR: 无 chunks。先跑 dryrun_profile.py 检查解析。")
        sys.exit(1)

    chunk = select_chunk(chunks, args.pick, args.chunk)
    if chunk is None:
        print("ERROR: 未能选出 chunk")
        sys.exit(1)
    print(f"  选中: {chunk.chunk_id} (type={chunk.content_type}, {len(chunk.content)} 字符)")

    print(f"\n调用 LLM 提取实体...")
    t0 = time.perf_counter()
    raw, usage = call_extraction_llm(chunk, profile, prod_cfg, args.model)
    elapsed = time.perf_counter() - t0
    print(f"  完成 ({elapsed:.1f}s)")

    parsed = parse_extraction_output(raw)
    parsed["garbage"] = detect_garbage_entities(parsed["entities"])

    result = {
        "kb_name": args.kb,
        "label": args.label,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "chunk": {
            "chunk_id": chunk.chunk_id,
            "content_type": chunk.content_type,
            "module": chunk.module,
            "section": chunk.section,
            "length": len(chunk.content),
        },
        "token_usage": usage,
        "raw_response": raw,
        "parsed": parsed,
    }

    print_extraction(result, args.label)

    # 存档
    if args.label:
        path = save_extraction(args.kb, args.label, result)
        print(f"\n📄 已存档: {path}")
        print(f"   对比命令: python scripts\\test_extraction.py --kb {args.kb} --diff {args.label} <新标签>")
    else:
        print(f"\n（未存档。用 --label <名字> 可存档供后续对比）")


if __name__ == "__main__":
    main()
