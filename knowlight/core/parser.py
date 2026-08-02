"""通用 PDF 解析骨架 —— 领域无关。

所有领域特定逻辑（文件名正则、章节跳过、内容分类、特殊版式）来自 Profile 参数。
core 层只提供通用的解析管线：TOC 提取 → 页面文本清洗 → 章节切分 → chunk 组装。

迁移自 lightrag/src/parser.py，去掉所有模块级全局变量，改为接收 profile 参数。
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Optional

from .chunk import Chunk, chunk_text
from ..profiles.base import Profile

logger = logging.getLogger(__name__)


def clean_page_text(text: str, profile: Profile) -> str:
    """清洗从 PDF 提取的单页文本，移除页眉页脚和 artifacts。

    迁移自 lightrag/src/parser.py:clean_page_text，模式来自 profile。
    """
    for pattern in profile.page_header_patterns:
        text = pattern.sub("", text)
    for artifact, replacement in profile.pdf_artifact_map.items():
        text = text.replace(artifact, replacement)
    # 移除多余空行
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_sections_from_toc(
    doc,
    profile: Profile,
    skip_before: int = 0,
    skip_appendix: bool = True,
) -> list[tuple]:
    """从 PDF 目录提取章节结构。

    迁移自 lightrag/src/parser.py:extract_sections_from_toc，正则来自 profile。

    Returns:
        [(section_num, title, page, level), ...]
    """
    sections = []
    for level, title, page in doc.get_toc():
        # 标题必须匹配章节正则
        if not profile.section_regex.match(title.strip()):
            continue
        # 排除编号列表误匹配
        if profile.numbered_list_regex.match(title.strip()):
            continue

        parts = title.strip().split()
        section_num = parts[0]

        # 附录跳过（章节号首字符为字母，如 A/B/C）
        if skip_appendix and section_num[0].isalpha():
            continue

        try:
            major = int(section_num.split(".")[0])
        except ValueError:
            continue

        if major < skip_before:
            continue

        sections.append((section_num, title.strip(), page, level))

    return sections


def analyze_toc(doc, profile: Profile) -> dict:
    """分析 PDF 的 TOC（书签）状况，区分三种"无 sections"情况。

    parser 的 extract_sections_from_toc 返回空列表时，调用此函数判断根因，
    以便上层（build_kb / dryrun）给用户精确提示：

        no_bookmark     —— PDF 完全无书签（扫描件/PPT/自制文档），可降级按页码分块
        regex_mismatch  —— 有书签但不匹配 section_regex（profile 正则问题，降级无意义）
        ok              —— 正常（有书签且部分匹配）

    Args:
        doc: fitz.Document
        profile: Profile（用 section_regex 判断匹配）

    Returns:
        {"status": str, "raw_count": int, "matched_count": int, "sample_titles": list}
    """
    raw_toc = doc.get_toc()
    if not raw_toc:
        return {"status": "no_bookmark", "raw_count": 0,
                "matched_count": 0, "sample_titles": []}

    matched = [t for t in raw_toc if profile.section_regex.match(t[1].strip())]
    if not matched:
        return {"status": "regex_mismatch", "raw_count": len(raw_toc),
                "matched_count": 0,
                "sample_titles": [t[1] for t in raw_toc[:5]]}

    return {"status": "ok", "raw_count": len(raw_toc),
            "matched_count": len(matched), "sample_titles": []}


# 按页码分块的默认参数（无书签降级 + Folie 特殊版式共用）
_FALLBACK_PAGES_PER_CHUNK = 5


def chunk_by_page(doc, meta: dict, profile: Profile, version: str,
                  pages_per_chunk: int = _FALLBACK_PAGES_PER_CHUNK) -> list:
    """无书签降级策略：按固定页数分块。

    抽取自 autosar.py:parse_special_layout 的按页码分块逻辑，泛化为 profile 无关。
    适用场景：PDF 无书签（扫描件/PPT/自制文档）或特殊版式。

    与章节式解析的差异：
    - section 字段记 "p{start}-{end}"（而非章节号）
    - content_type 固定为 "overview"（无法按章节内容分类）
    - 分块粒度较粗（按页而非按章节语义边界）
    """
    from .chunk import Chunk

    chunks = []
    total_pages = doc.page_count
    for start_pg in range(0, total_pages, pages_per_chunk):
        end_pg = min(start_pg + pages_per_chunk, total_pages)
        text_parts = []
        for pg in range(start_pg, end_pg):
            page_text = clean_page_text(doc[pg].get_text(), profile)
            if page_text:
                text_parts.append(page_text)
        text = "\n".join(text_parts)
        if not text.strip():
            continue
        chunk_section = f"p{start_pg}-{end_pg}"
        chunk_id = profile.build_chunk_id(meta, chunk_section)
        meta_tag = profile.build_meta_tag(chunk_id, meta, "overview")
        chunks.append(Chunk(
            chunk_id=chunk_id,
            platform=meta["platform"],
            doc_type=meta["doc_type"],
            module=meta["module"],
            version=version,
            section=chunk_section,
            content_type="overview",
            content=text,
            content_for_rag=text + meta_tag,
            pdf_path=str(doc.name),
        ))
    return chunks


def parse_pdf(filepath: Path, profile: Profile, version: str,
              toc_strategy: str = "skip") -> list[Chunk]:
    """解析单个 PDF，返回结构化 chunk 列表。

    通用管线（领域逻辑全部委托给 profile）：
        1. parse_filename  → 元信息（领域特定文件名规则）
        2. is_special_layout → 特殊版式检测（如 PPT 导出）
        3. get_skip_strategy → 章节跳过策略
        4. extract_sections → TOC 章节结构
        5. 逐章节：clean_page_text → classify_content → chunk_text
        6. 组装 Chunk（build_chunk_id + build_meta_tag）

    Args:
        filepath: PDF 文件路径
        profile: 知识库领域定义
        version: 版本号（如 "R25-11"）
        toc_strategy: 无书签时的处理策略
            - "skip"     默认。无 sections 返回 []（向后兼容）
            - "fallback" PDF 无书签时自动降级为按页码分块
                         （仅对 no_bookmark 生效；regex_mismatch 仍返回 []，
                          因为正则不匹配时降级无意义）

    Returns:
        Chunk 列表（空列表表示文件不匹配或无章节）
    """
    # 1. 文件名解析（领域特定）
    meta = profile.parse_filename(filepath, version)
    if meta is None:
        logger.warning(f"Skip non-matching file: {filepath.name}")
        return []

    import fitz
    doc = fitz.open(str(filepath))

    # 2. 特殊版式检测（如 AUTOSAR EXP 的 Folie/PPT 格式）
    if profile.is_special_layout(doc):
        logger.info(f"Special layout detected: {filepath.name}")
        chunks = profile.parse_special_layout(doc, meta)
        doc.close()
        return chunks

    # 3. 章节跳过策略
    skip_before, skip_appendix = profile.get_skip_strategy(
        meta["doc_type"], meta.get("module", "")
    )

    # 4. 提取章节结构
    sections = extract_sections_from_toc(doc, profile, skip_before, skip_appendix)
    if not sections:
        # 区分根因，决定是否降级
        toc_info = analyze_toc(doc, profile)
        if toc_info["status"] == "no_bookmark":
            if toc_strategy == "fallback":
                logger.info(f"No bookmark, fallback to page-based chunking: {filepath.name}")
                chunks = chunk_by_page(doc, meta, profile, version)
                doc.close()
                return chunks
            else:
                logger.warning(f"No bookmark (use toc_strategy='fallback' to enable): {filepath.name}")
        elif toc_info["status"] == "regex_mismatch":
            logger.warning(
                f"Bookmark exists but none match section_regex: {filepath.name}. "
                f"Sample titles: {toc_info['sample_titles'][:3]}"
            )
        else:
            logger.warning(f"No sections after skip filter: {filepath.name}")
        doc.close()
        return []

    chunks = []

    # 5. 逐章节处理
    for i, (sec_num, sec_title, start_page, level) in enumerate(sections):
        # 确定章节的页码范围
        end_page = sections[i + 1][2] if i + 1 < len(sections) else doc.page_count

        # 提取章节文本
        sec_text_parts = []
        for pg in range(start_page, end_page):
            page_text = clean_page_text(doc[pg].get_text(), profile)
            if page_text:
                sec_text_parts.append(page_text)
        sec_text = "\n".join(sec_text_parts)

        if not sec_text.strip():
            continue

        # 章节文本预处理（领域可选 hook，默认 no-op）
        # 用于行结构与 \n\n 分段假设不符的文档（如 ISO 标准的软换行）
        sec_text = profile.preprocess_text(sec_text)

        # 父章节
        parent = ".".join(sec_num.split(".")[:-1]) if "." in sec_num else ""

        # 分块大小（API 类文档用大窗口）
        is_api = meta["doc_type"] in profile.api_doc_types
        max_chars = profile.max_api_chunk_chars if is_api else profile.max_chunk_chars

        # 内容分类（领域特定）
        content_type = profile.classify_content(
            meta["doc_type"], sec_text, meta.get("module", "")
        )
        no_overlap = content_type in profile.no_overlap_content_types

        # 切分
        sub_chunks = chunk_text(
            sec_text, sec_num, parent,
            max_chars, profile.chunk_overlap_chars, no_overlap,
        )

        # 6. 组装 Chunk
        for j, sc in enumerate(sub_chunks):
            chunk_section = sc["section"]
            if len(sub_chunks) > 1:
                chunk_section = f"{sec_num}_p{j}"

            chunk_id = profile.build_chunk_id(meta, chunk_section)
            meta_tag = profile.build_meta_tag(chunk_id, meta, content_type)
            content_for_rag = sc["content"] + meta_tag

            chunks.append(Chunk(
                chunk_id=chunk_id,
                platform=meta["platform"],
                doc_type=meta["doc_type"],
                module=meta["module"],
                version=version,
                section=chunk_section,
                content_type=content_type,
                content=sc["content"],
                content_for_rag=content_for_rag,
                parent_section=parent,
                pdf_path=str(filepath),
            ))

    doc.close()
    return chunks


def serialize_chunks(chunks: list[Chunk], output_dir: Path) -> None:
    """持久化 chunk 元数据到 chunk_metadata.json。

    迁移自 lightrag/src/parser.py:serialize_chunks。
    """
    import json
    metadata = {c.chunk_id: c.to_dict() for c in chunks}
    output_dir.mkdir(parents=True, exist_ok=True)
    with open(output_dir / "chunk_metadata.json", "w", encoding="utf-8") as f:
        json.dump(metadata, f, ensure_ascii=False, indent=2)
    logger.info(f"Saved {len(metadata)} chunk metadata entries")
