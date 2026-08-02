"""Chunk 数据类 + 通用文本切分。

领域无关：不含任何 AUTOSAR/ISO 等特定逻辑。
迁移自 lightrag/src/parser.py 的 Chunk dataclass 和 chunk_text 函数。
"""
from __future__ import annotations

from dataclasses import dataclass, asdict


@dataclass
class Chunk:
    """单个文档分块。

    字段命名与 lightrag 工程保持一致，确保迁移数据兼容。
    """
    chunk_id: str
    platform: str
    doc_type: str
    module: str
    version: str
    section: str
    content_type: str
    content: str
    content_for_rag: str          # 含嵌入式元数据标记，供 LightRAG 索引
    parent_section: str = ""
    pdf_path: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def chunk_text(
    text: str,
    section_num: str,
    parent_section: str,
    max_chars: int = 1200,
    overlap: int = 100,
    no_overlap: bool = False,
) -> list[dict]:
    """按段落累积切分文本，支持重叠。

    迁移自 lightrag/src/parser.py:chunk_text，逻辑不变。

    Args:
        text: 待切分的章节文本
        section_num: 章节号（如 "7.1"）
        parent_section: 父章节号（如 "7"）
        max_chars: 单个 chunk 最大字符数
        overlap: 相邻 chunk 重叠字符数（no_overlap=True 时忽略）
        no_overlap: True 则不做重叠（api_def/glossary 等类型用）

    Returns:
        [{"content": str, "section": str, "parent": str}, ...]
    """
    # 短文本直接返回单 chunk
    if len(text) <= max_chars:
        return [{"content": text, "section": section_num, "parent": parent_section}]

    chunks = []
    paragraphs = text.split("\n\n")
    current_chunk = ""
    current_len = 0

    for para in paragraphs:
        para_len = len(para)

        # 加上这段会超限 → 先 flush 当前 chunk
        if current_len + para_len > max_chars and current_chunk:
            chunks.append({
                "content": current_chunk,
                "section": section_num,
                "parent": parent_section,
            })
            # 重叠：保留尾部作为下一段开头
            if no_overlap:
                current_chunk = para
                current_len = para_len
            else:
                tail = current_chunk[-overlap:] if len(current_chunk) > overlap else current_chunk
                current_chunk = tail + "\n\n" + para
                current_len = len(current_chunk)
        else:
            if current_chunk:
                current_chunk += "\n\n" + para
                current_len += para_len + 2  # +2 for \n\n
            else:
                current_chunk = para
                current_len = para_len

    # 最后一个 chunk
    if current_chunk:
        chunks.append({
            "content": current_chunk,
            "section": section_num,
            "parent": parent_section,
        })

    return chunks
