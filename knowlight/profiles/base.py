"""Profile — 知识库领域定义的抽象基类。

core 层（engine / parser）只依赖这个接口，不 import 任何具体领域代码。
每个具体领域在 profiles/<name>.py 中定义 PROFILE = Profile(...) 实例。

设计原则：
- 数据字段（正则/实体类型/prompt）用 dataclass 字段，大部分领域只需填这些
- 行为 hook（classify_content / is_special_layout 等）提供默认实现，
  复杂领域可在子类覆盖
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# 避免循环导入：chunk 的类型用 TYPE_CHECKING
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from knowlight.core.chunk import Chunk


@dataclass
class Profile:
    """一个知识库领域的完整定义。

    分三组：
    1. 元信息（name / display_name）
    2. 解析规则（供 core/parser.py 使用）
    3. 实体提取（供 core/engine.py 使用）
    4. 行为 hook（有默认实现，复杂领域可覆盖）
    """

    # ---- 元信息 ----
    name: str                              # profile 标识，如 "autosar"
    display_name: str                      # 展示名，如 "AUTOSAR R25-11"

    # ---- 解析规则（传给 core/parser.py）----
    filename_regex: "re.Pattern[str]"      # 文件名匹配，捕获组 → 元信息
    section_regex: "re.Pattern[str]"       # 章节标题匹配（如 "7.1 Function"）
    numbered_list_regex: "re.Pattern[str]" # 编号列表误匹配防护
    doctype_skip_map: dict                 # doc_type → {"skip_before": int, "skip_appendix": bool}
    page_header_patterns: list             # PDF 页眉清理正则列表 [re.Pattern, ...]
    pdf_artifact_map: dict = field(default_factory=dict)  # PDF 编码瑕疵替换 {"△":"", ...}

    # ---- 分块参数 ----
    max_chunk_chars: int = 1200            # 普通 chunk 大小上限
    max_api_chunk_chars: int = 2000        # API/定义类 chunk 大小上限（通常更长）
    chunk_overlap_chars: int = 100         # 相邻 chunk 重叠字符数
    no_overlap_content_types: set = field(default_factory=lambda: {"api_def", "glossary"})
    api_doc_types: set = field(default_factory=set)  # 哪些 doc_type 用 api chunk 大小

    # ---- 实体提取（传给 core/engine.py）----
    entity_types: dict = field(default_factory=dict)        # {类型名: {description, examples}}
    relation_types: list = field(default_factory=list)      # [关系描述, ...]
    extraction_system_prompt: str = ""    # 实体提取 system prompt（含 {entity_types} 等占位符）
    answer_system_prompt: str = ""        # 回答生成 system prompt

    # ---- 查询预处理 ----
    module_aliases: dict = field(default_factory=dict)      # 实体别名 {"PDURouter":"PduR"}

    # ====================================================================
    # 行为 hook —— 默认实现覆盖大部分场景，复杂领域可在子类 override
    # ====================================================================

    def preprocess_text(self, text: str) -> str:
        """章节文本预处理 hook（clean_page_text 之后、chunk_text 之前调用）。

        默认 no-op。用于行结构与 core 默认假设（\\n\\n 分段）不符的文档：
        如 ISO 标准用单 \\n 软换行，没有 \\n\\n 段落边界，导致 chunk_text
        无法按段落切分。这类领域可覆盖此 hook，把软换行转成 \\n\\n 段落边界。
        """
        return text

    def parse_filename(self, filepath: Path, version: str) -> Optional[dict]:
        """从文件名提取元信息。返回 dict 或 None（不匹配）。

        默认实现：用 filename_regex 匹配，捕获组按顺序映射到
        platform / doc_type / module。不同领域命名规则差异大时可覆盖。

        返回的 dict 必须包含键：platform, doc_type, module, version, pdf_path
        """
        m = self.filename_regex.match(filepath.name)
        if not m:
            return None
        groups = m.groups()
        # 默认假设正则有 3 个捕获组：(platform)(doc_type)(module)
        if len(groups) >= 3:
            return {
                "platform": groups[0],
                "doc_type": groups[1],
                "module": groups[2],
                "version": version,
                "pdf_path": str(filepath),
            }
        # 捕获组不足时，由子类覆盖此方法
        return None

    def classify_content(self, doc_type: str, text: str, module: str) -> str:
        """对 chunk 文本分类，返回 content_type。

        默认实现：简单的关键词规则。复杂领域应覆盖此方法。
        返回值应为 content_type 字符串，如 "api_def" / "overview" / "config_table"。
        """
        return "overview"

    def is_special_layout(self, doc) -> bool:
        """检测 PDF 是否为特殊版式（如 PPT 导出）。默认 False。

        doc 是 fitz.Document 对象。特殊版式需用 parse_special_layout 处理。
        """
        return False

    def parse_special_layout(self, doc, meta: dict) -> "list[Chunk]":
        """特殊版式的解析。默认抛 NotImplementedError。

        仅当 is_special_layout 返回 True 时被调用。
        """
        raise NotImplementedError(
            f"{self.name} profile does not implement parse_special_layout. "
            f"Override is_special_layout to return False, or implement this method."
        )

    def get_skip_strategy(self, doc_type: str, module: str) -> "tuple[int, bool]":
        """获取章节跳过策略。返回 (skip_before, skip_appendix)。

        默认实现：查 doctype_skip_map，未命中返回 (0, False)。
        """
        strategy = self.doctype_skip_map.get(
            doc_type, {"skip_before": 0, "skip_appendix": False}
        )
        return strategy["skip_before"], strategy["skip_appendix"]

    def build_chunk_id(self, meta: dict, chunk_section: str) -> str:
        """构建 chunk_id。默认格式：{version}_{platform}_{doc_type}_{module}_{section}。"""
        return (
            f"{meta['version']}_{meta['platform']}_{meta['doc_type']}"
            f"_{meta['module']}_{chunk_section}"
        )

    def build_meta_tag(self, chunk_id: str, meta: dict, content_type: str) -> str:
        """构建嵌入式元数据标记，追加到 content_for_rag 末尾。"""
        return (
            f"\n<!-- chunk_meta: {chunk_id}"
            f" | module={meta.get('module', '')}"
            f" | type={content_type} -->"
        )
