"""AUTOSAR Classic Platform / Foundation 知识库 Profile。

收拢了原 lightrag 工程中散落在 config.py / parser.py / rag_engine.py 的所有
AUTOSAR 专用配置：文件名正则、章节跳过策略、实体类型、提取 prompt、术语表等。

迁移来源对照：
    - AUTOSAR_ENTITY_TYPES       ← lightrag/src/config.py
    - AUTOSAR_RELATION_TYPES     ← lightrag/src/config.py
    - ENTITY_EXTRACTION_*_PROMPT ← lightrag/src/rag_engine.py
    - FILENAME_RE / DOCTYPE_SKIP_MAP / PAGE_HEADER_PATTERNS ← lightrag/src/parser.py
    - classify_content / is_folie_format / _parse_folie ← lightrag/src/parser.py
"""
from __future__ import annotations

import re
from pathlib import Path

from .base import Profile


# ====================================================================
# 解析规则（纯数据）
# ====================================================================

FILENAME_REGEX = re.compile(
    r"^AUTOSAR_(CP|FO)_(SWS|RS|PRS|TPS|TR|EXP|ASWS)_(.+)\.pdf$"
)
SECTION_REGEX = re.compile(r"^\d+(\.\d+)*\s+[A-Z]")
NUMBERED_LIST_REGEX = re.compile(r"^\d+\.\s+[a-z]", re.IGNORECASE)

DOCTYPE_SKIP_MAP = {
    "SWS":  {"skip_before": 7, "skip_appendix": True},
    "ASWS": {"skip_before": 6, "skip_appendix": True},
    "RS":   {"skip_before": 0, "skip_appendix": False},
    "PRS":  {"skip_before": 0, "skip_appendix": False},
    "TPS":  {"skip_before": 0, "skip_appendix": False},
    "TR":   {"skip_before": 0, "skip_appendix": False},
    "EXP":  {"skip_before": 0, "skip_appendix": False},
}

PAGE_HEADER_PATTERNS = [
    re.compile(r"^\d+\s+of\s+\d+\s*$", re.MULTILINE),
    re.compile(r"^Document ID \d+:\s*AUTOSAR_\w+.*$", re.MULTILINE),
    re.compile(r"^AUTOSAR\s+(CP|FO)\s+R\d+-\d+\s*$", re.MULTILINE),
    re.compile(r"^Specification of\s+.*$", re.MULTILINE),
]

PDF_ARTIFACT_MAP = {"△": "", "▽": "", "\x08": ""}
API_DOC_TYPES = {"SWS", "ASWS"}

GLOSSARY_MODULE = "Glossary"
GLOSSARY_SKIP_BEFORE = 4
FOLIE_THRESHOLD = 5
FOLIE_PAGES_PER_CHUNK = 5

# 内容分类用的正则（classify_content 内部使用）
_RE_API_DEF = lambda module: re.compile(rf"{re.escape(module)}_\w+\s*\(")
_RE_CONFIG_TABLE = re.compile(r"(Container|Parameter|Configuration|Multiplicity)", re.IGNORECASE)
_RE_ENUMERATION = re.compile(r"(Error\s*Code|enumeration|Enum\b|Error\s*Type)", re.IGNORECASE)
_RE_TIMING = re.compile(r"(Timing|Deadline|\b\d+\s*(μs|ms|ns|s)\b)")


# ====================================================================
# 实体提取配置（纯数据）
# ====================================================================

ENTITY_TYPES = {
    "BSW模块": {
        "description": "基础软件模块，分层为 Service Layer / ECU Abstraction / MCAL / Complex Driver",
        "examples": ["Com", "Dcm", "Dem", "PduR", "CanIf", "Can", "EcuM", "BswM", "Rte"]
    },
    "配置项": {
        "description": "模块的配置容器或参数，通常为驼峰命名",
        "examples": ["ComGwConfig", "ComGwSignalRef", "CanIfTxPduId", "PduRRoutingTable"]
    },
    "API函数": {
        "description": "模块对外接口，格式为 <模块名>_<函数名>",
        "examples": ["Com_SendSignal", "Com_ReceiveSignal", "Dcm_GetSesCtrlType"]
    },
    "数据类型": {
        "description": "AUTOSAR 定义的标准数据类型和模块特定类型",
        "examples": ["Com_SignalIdType", "Std_ReturnType", "PduIdType"]
    },
    "错误码": {
        "description": "API 返回的错误状态码",
        "examples": ["COM_E_NOT_OK", "DCM_E_PENDING", "E_OK", "E_NOT_OK"]
    },
}

RELATION_TYPES = [
    "包含关系: 模块包含子模块或配置容器",
    "依赖关系: 一个模块在运行时调用另一个模块的服务",
    "实现关系: 模块实现了某标准接口或需求规范（含 SWS -> RS 的需求追溯链，如 [SWS_Com_00010] -> SRS_Com_0）",
    "通信关系: 数据流从一个模块传递到另一个模块",
    "配置关系: 配置参数属于某个模块或容器",
    "引用关系: 文档中明确引用了另一个 AUTOSAR 规范文档（如 \"see [SWS_Com]\"）",
]

EXTRACTION_SYSTEM_PROMPT = """---Role---
你是AUTOSAR规范分析专家。从给定文本中提取技术实体。

---AUTOSAR 基础知识---
- 你处理的是 AUTOSAR Classic Platform (CP) 和 Foundation (FO) 规范
- CP 使用 C 语言，模块间通过 PduR (PDU Router) 进行数据路由
- FO 定义跨平台的通用协议（E2E、SOME/IP、DDS 等）和模板（TPS）
- 核心内容位置因文档类型而异：
  - SWS/ASWS：Section 6 或 7 的 Functional specification
  - RS：Section 3 或 4 的 Requirements Specification
  - PRS：Section 5 或 6 的 Protocol specification
  - TPS：Section 2-4 的模板定义

---应提取的实体类型---
- BSW模块: 基础软件模块名，通常为短缩写（Com, Dcm, Dem, PduR, CanIf, Can, EcuM, BswM, Rte）或驼峰形式（ComM, CanTp, IpduM, NvM）
- 配置项: 模块配置结构体或参数，通常驼峰命名（如 ComGwConfig, ComGwSignalRef, PduRRoutingTable, CanIfTxPduId）
- API函数: CP 模块对外接口，格式为 <模块名>_<函数名>（如 Com_SendSignal, Com_ReceiveSignal, Dcm_GetSesCtrlType, CanIf_Transmit）
- 数据类型: CP 类型定义或模块特化类型（如 Com_SignalIdType, Std_ReturnType, PduIdType, CanIf_PduMode）
- 错误码: API 返回状态码（如 COM_E_NOT_OK, DCM_E_PENDING, E_OK, E_NOT_OK）

---不应提取的内容---
- 通用的描述性短语（如 "the module", "this function"）
- 文档元信息（如章节号、版本号、作者、Change History）
- 非AUTOSAR特有的一般技术术语
- SWS/ASWS 文档前 5-6 章的模板化内容（Introduction, Acronyms, Related docs, Constraints, Dependencies）
- 页眉页脚和文档 ID 行

---关系类型---
- 包含关系: 模块包含子模块或配置容器
- 依赖关系: 模块运行时调用另一个模块的服务
- 实现关系: 模块实现了某标准接口或需求规范（SWS 文档中形如 [SWS_Com_00010] -> SRS_Com_0 的需求追溯链属于此类）
- 通信关系: 数据流从一个模块传递到另一个模块（CP 中通过 PduR 路由）
- 配置关系: 配置参数属于某个模块/容器
- 引用关系: 文档中明确引用了另一个 AUTOSAR 规范文档（如 "see [SWS_Com]"）

---Instructions---
1.  **Entity Extraction & Output:**
    *   **Identification:** Identify clearly defined and meaningful entities in the input text.
    *   **Entity Details:** For each identified entity, extract the following information:
        *   `entity_name`: The name of the entity. If the entity name is case-insensitive, capitalize the first letter of each significant word (title case). Ensure **consistent naming** across the entire extraction process.
        *   `entity_type`: Categorize the entity using one of the following types: `{entity_types}`. If none of the provided entity types apply, do not add new entity type and classify it as `Other`.
        *   `entity_description`: Provide a concise yet comprehensive description of the entity's attributes and activities, based *solely* on the information present in the input text.
    *   **Output Format - Entities:** Output a total of 4 fields for each entity, delimited by `{tuple_delimiter}`, on a single line. The first field *must* be the literal string `entity`.
        *   Format: `entity{tuple_delimiter}entity_name{tuple_delimiter}entity_type{tuple_delimiter}entity_description`

2.  **Relationship Extraction & Output:**
    *   **Identification:** Identify direct, clearly stated, and meaningful relationships between previously extracted entities.
    *   **Relationship Details:** For each binary relationship, extract the following fields:
        *   `source_entity`: The name of the source entity.
        *   `target_entity`: The name of the target entity.
        *   `relationship_keywords`: One or more high-level keywords summarizing the relationship.
        *   `relationship_description`: A concise explanation of the nature of the relationship.
    *   **Output Format - Relationships:** Output a total of 5 fields for each relationship, delimited by `{tuple_delimiter}`, on a single line. The first field *must* be the literal string `relation`.
        *   Format: `relation{tuple_delimiter}source_entity{tuple_delimiter}target_entity{tuple_delimiter}relationship_keywords{tuple_delimiter}relationship_description`

3.  **Output Order:** Output all extracted entities first, followed by all extracted relationships.

4.  **Completion Signal:** Output the literal string `{completion_delimiter}` only after all entities and relationships have been completely extracted and outputted.

---Examples---
{examples}
"""

ANSWER_SYSTEM_PROMPT = (
    "你是AUTOSAR专家。基于以下文档内容回答用户问题。"
    "如果文档内容不足以回答，请明确说'根据现有规范无法确认'，不要编造。"
    "\n⚠️ 回答中每条关键声明必须标注来源（[来源: chunk_id]），不标注来源的回答会被拒绝。"
)

MODULE_ALIASES = {
    "PDURouter": "PduR",
    "CanInterface": "CanIf",
    "CanTransportLayer": "CanTp",
}


# ====================================================================
# AutosarProfile 子类 —— 覆盖行为 hook
# ====================================================================

class AutosarProfile(Profile):
    """AUTOSAR 领域 Profile，含特殊版式（Folie）和分类逻辑。"""

    def classify_content(self, doc_type: str, text: str, module: str) -> str:
        """基于规则 + DocType 先验的内容类型分类（无需 LLM）。

        迁移自 lightrag/src/parser.py:classify_content。
        """
        # glossary: FO_TR_Glossary 的术语定义
        if doc_type == "TR" and module == GLOSSARY_MODULE:
            return "glossary"
        # api_def: SWS/ASWS + 检测到 API 函数模式
        if doc_type in ("SWS", "ASWS"):
            if _RE_API_DEF(module).search(text):
                return "api_def"
        # config_table: TPS/RS + 表格/配置关键词
        if doc_type in ("TPS", "RS"):
            if _RE_CONFIG_TABLE.search(text):
                return "config_table"
        # enumeration: 错误码或枚举列表
        if _RE_ENUMERATION.search(text):
            return "enumeration"
        # timing: 时序参数
        if _RE_TIMING.search(text):
            return "timing"
        return "overview"

    def is_special_layout(self, doc) -> bool:
        """检测是否为 PPT 导出的 Folie 格式。

        迁移自 lightrag/src/parser.py:is_folie_format。
        """
        toc = doc.get_toc()
        folie_count = sum(1 for _, t, _ in toc if t.lower().startswith("folie"))
        return folie_count > FOLIE_THRESHOLD

    def parse_special_layout(self, doc, meta: dict) -> list:
        """Folie EXP 降级处理：按页码固定分块。

        迁移自 lightrag/src/parser.py:_parse_folie。
        """
        from knowlight.core.chunk import Chunk
        from knowlight.core.parser import clean_page_text

        chunks = []
        total_pages = doc.page_count
        for start_pg in range(0, total_pages, FOLIE_PAGES_PER_CHUNK):
            end_pg = min(start_pg + FOLIE_PAGES_PER_CHUNK, total_pages)
            text_parts = []
            for pg in range(start_pg, end_pg):
                page_text = clean_page_text(doc[pg].get_text(), self)
                if page_text:
                    text_parts.append(page_text)
            text = "\n".join(text_parts)
            if not text.strip():
                continue
            chunk_section = f"p{start_pg}-{end_pg}"
            chunk_id = self.build_chunk_id(meta, chunk_section)
            meta_tag = self.build_meta_tag(chunk_id, meta, "overview")
            chunks.append(Chunk(
                chunk_id=chunk_id,
                platform=meta["platform"],
                doc_type=meta["doc_type"],
                module=meta["module"],
                version=meta["version"],
                section=chunk_section,
                content_type="overview",
                content=text,
                content_for_rag=text + meta_tag,
                pdf_path=str(doc.name),
            ))
        return chunks

    def get_skip_strategy(self, doc_type: str, module: str) -> "tuple[int, bool]":
        """章节跳过策略，含 Glossary 特殊处理。

        迁移自 lightrag/src/parser.py 中 parse_pdf 的策略选择逻辑。
        """
        if doc_type == "TR" and module == GLOSSARY_MODULE:
            return GLOSSARY_SKIP_BEFORE, True
        return super().get_skip_strategy(doc_type, module)


# ====================================================================
# 导出的单例 —— profiles/__init__.py 通过 load_profile("autosar") 获取
# ====================================================================

PROFILE = AutosarProfile(
    name="autosar",
    display_name="AUTOSAR R25-11",
    # 解析规则
    filename_regex=FILENAME_REGEX,
    section_regex=SECTION_REGEX,
    numbered_list_regex=NUMBERED_LIST_REGEX,
    doctype_skip_map=DOCTYPE_SKIP_MAP,
    page_header_patterns=PAGE_HEADER_PATTERNS,
    pdf_artifact_map=PDF_ARTIFACT_MAP,
    # 分块
    max_chunk_chars=1200,
    max_api_chunk_chars=2000,
    chunk_overlap_chars=100,
    no_overlap_content_types={"api_def", "glossary"},
    api_doc_types=API_DOC_TYPES,
    # 实体提取
    entity_types=ENTITY_TYPES,
    relation_types=RELATION_TYPES,
    extraction_system_prompt=EXTRACTION_SYSTEM_PROMPT,
    answer_system_prompt=ANSWER_SYSTEM_PROMPT,
    # 查询预处理
    module_aliases=MODULE_ALIASES,
)
