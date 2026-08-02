"""ISO 26262:2018 功能安全标准知识库 Profile。

ISO 26262 是道路车辆功能安全国际标准，共 12 个 part（2018 第二版）：
    Part 1   术语词汇（Vocabulary）
    Part 2   功能安全管理
    Part 3   概念阶段（Concept phase）
    Part 4   产品开发-系统层
    Part 5   产品开发-硬件层
    Part 6   产品开发-软件层
    Part 7   生产、运行、服务和报废
    Part 8   支持过程
    Part 9   ASIL 与安全导向分析
    Part 10  指南
    Part 11  半导体指南
    Part 12  摩托车适配

文档结构高度一致（除 Part 1/10/11）：
    1 Scope / 2 Normative refs / 3 Terms / 4 Requirements for compliance
    5..N  各 part 的领域正文
    Annex A/B/C...  附录（部分 normative，有保留价值）
    Bibliography

Part 1 的第 3 章是核心术语表（3.1 起逐条定义），类似 AUTOSAR Glossary，
单独用 glossary 分类（不重叠分块，避免定义被截断）。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from .base import Profile


# ====================================================================
# 解析规则（纯数据）
# ====================================================================

# 文件名：ISO 26262-<part>-2018.pdf
# 捕获组只有 part 编号一个（1~12），不符合 base 默认的 3 组假设，
# 因此本 profile 覆盖 parse_filename（见下方 Iso26262Profile）
FILENAME_REGEX = re.compile(
    r"^ISO\s*26262-(\d{1,2})-2018\.pdf$"
)

# 章节标题：行首数字编号 + 空白 + 标题文字
# ISO 章节号都是纯数字（无字母前缀），形如 "5.4.2 Requirements..." / "5\t Requirements..."
# 标题首字母大小写都有（如 "5\t Requirements" 小写 r），故不强制 [A-Z]
SECTION_REGEX = re.compile(r"^\d+(\.\d+)*\s+\S")
# 排除列表项：单数字 + 点 + 空格 + 小写（如 "1. general"），标题级编号用 "1.1" 不带小数点+空格
NUMBERED_LIST_REGEX = re.compile(r"^\d+\.\s+[a-z]")

# Part 编号 → doc_type/module 元信息
# ISO 26262 无"文档类型"维度，所有 part 都是规范（spec），差异在 part 主题。
# 把 part 主题作为 module（语义更有意义），doc_type 统一 "spec"。
PART_MAP = {
    1:  ("spec", "Vocabulary"),                    # 术语词汇
    2:  ("spec", "SafetyManagement"),              # 功能安全管理
    3:  ("spec", "ConceptPhase"),                  # 概念阶段
    4:  ("spec", "SystemDevelopment"),             # 产品开发-系统层
    5:  ("spec", "HardwareDevelopment"),           # 产品开发-硬件层
    6:  ("spec", "SoftwareDevelopment"),           # 产品开发-软件层
    7:  ("spec", "ProductionDecommissioning"),     # 生产/运行/服务/报废
    8:  ("spec", "SupportingProcesses"),           # 支持过程
    9:  ("spec", "ASILAnalysis"),                  # ASIL 与安全导向分析
    10: ("guide", "Guidelines"),                   # 指南
    11: ("guide", "Semiconductors"),               # 半导体指南
    12: ("guide", "MotorcycleAdaptation"),         # 摩托车适配
}

# 章节跳过策略
# Part 1（Vocabulary）的 1/2/4 章和 Bibliography 是模板化，只有第 3 章 Terms 是核心
# Part 2-9 的前 4 章（Scope/Refs/Terms/Compliance）高度模板化，从第 5 章起才是领域正文
# Part 10/11/12 是 guide 性质，正文从第 4 章起，相对宽松
# 附录全部保留（部分 normative，如 Part 5 Annex C 硬件架构指标）
DOCTYPE_SKIP_MAP = {
    "spec":  {"skip_before": 5, "skip_appendix": False},   # 跳过前 4 章，保留附录
    "guide": {"skip_before": 4, "skip_appendix": False},   # 跳过前 3 章，保留附录
}

# Part 1（Vocabulary）特例：第 3 章 Terms 是核心，要保留
VOCABULARY_MODULE = "Vocabulary"
VOCABULARY_SKIP_BEFORE = 3  # 只跳前 2 章（Foreword/Intro 算 1/2），保留第 3 章 Terms

# 页眉页脚清理
# ISO PDF 由 IHS Markit 分发，每页底部带固定水印块（© ISO ... / Copyright... /
# Provided by IHS Markit / Not for Resale + 时间戳 / ANSI 二进制噪声串）。
# 水印有 20+ 变体（封面长版权、ICS 价格页、正文页脚），但都以 "© ISO" 起始、
# 以 ANSI 噪声串（--`,"`,- 结尾）结束。用 DOTALL 整段删除最稳健。
PAGE_HEADER_PATTERNS = [
    # 1. 页眉：每页顶部 "ISO 26262-X:2018(E)"（前常带 BOM \ufeff）
    re.compile(r"^\ufeff?\s*ISO\s*26262-\d+:2018\(E\)\s*$", re.MULTILINE),
    # 2. IHS 水印整段：从 "© ISO" 到 ANSI 噪声串结尾（DOTALL 跨行匹配）
    #    覆盖所有变体：封面版权声明、ICS 价格页、正文页脚
    re.compile(
        r"©\s*ISO\s*\d{4}.*?"
        r"(?:-{2,}[\s`,'+\-]*-{1,}|No reproduction or networking.*?$)",
        re.DOTALL,
    ),
    # 3. ANSI 二进制噪声串兜底：以防水印正则未覆盖的残留
    #    特征：-- 开头，混合 ` ' , + - 字符，长度 >15
    re.compile(r"--[\s`',+\-]{15,}---?", re.MULTILINE),
    # 4. 独立的版权页残留行（水印被部分清理后可能散落）
    re.compile(r"^Provided by IHS Markit under license with ANSI\s*$", re.MULTILINE),
    re.compile(r"^Not for Resale,\s*[\d/: ]+MST\s*$", re.MULTILINE),
    re.compile(r"^No reproduction or networking permitted without license from IHS\s*$", re.MULTILINE),
    re.compile(r"^Copyright International Organization for Standardization\s*$", re.MULTILINE),
]

# PDF 编码瑕疵：ISO 正文里用 \xa0（不间断空格）代替普通空格，
# 以及 € 乱码（PDF 字体映射问题，出现在 "ISO€26262"、"Annex€A" 等）
PDF_ARTIFACT_MAP = {
    "\xa0": " ",   # 不间断空格 → 普通空格
    "€": "",       # 字体编码乱码（出现在 "ISO€26262" 等位置）
    "\x08": "",    # 退格符（水印里 "reserved\x08" 带退格）
    "—": "—",      # em-dash 保留（ISO 正文用 — 作列表符，归一化 unicode 变体）
    "\u2002": " ", # en space（ICS 行用）→ 普通空格
}

API_DOC_TYPES: set = set()  # ISO 无 API 函数，统一用普通分块大小


# ====================================================================
# preprocess_text：段落边界重建（ISO 文档行结构特殊）
# ====================================================================
#
# 问题：ISO PDF 提取出的文本几乎不含 \n\n（实测 0.0%），每行用单 \n 软换行。
# core 的 chunk_text 按 \n\n 切段，无 \n\n 时整章粘成一个超长段（实测最大 12.9 万字符），
# 导致 max_chars 失效、chunk 巨大、LLM 实体提取质量灾难。
#
# 解法：preprocess_text 识别 ISO 的结构标记，在它们前面插入 \n\n 段落边界，
# 段内的软换行合并为空格（还原被 PDF 排版打断的句子）。
#
# ISO 的结构标记（行首）：
#   章节号   "5.4.2\t\n" 或 "5.4.2\n"       → 新章节起点
#   条款     "a)" "b)" ... "h)"              → 并列需求条款
#   说明     "NOTE" "NOTE 1" "EXAMPLE"        → 规范性说明
#   表图     "Table 1" "Figure 6"             → 表/图标题
#   列表     "—" "•" "▪"                      → 无序列表项
#   段首大写 后跟小写（启发式，识别句子开头）

# 章节号行：行首 数字.数字... 后跟 tab 或直接换行（标题在下一行）
_RE_SECTION_LINE = re.compile(r"(?<=\n)(\d+(?:\.\d+)+\t?)(?=\n)")
# 条款标记：行首 a) b) ... z) （单字母 + 右括号）
_RE_CLAUSE = re.compile(r"(?<=\n)([a-z]\))(?=\s)")
# NOTE / EXAMPLE 标记（含编号）
_RE_NOTE_EXAMPLE = re.compile(r"(?<=\n)(NOTE(?:\s+\d+)?|EXAMPLE(?:\s+\d+)?)(?=\s)")
# 表/图标题
_RE_TABLE_FIGURE = re.compile(r"(?<=\n)(Table\s+\d+|Figure\s+\d+)(?=\s)")
# 无序列表项：行首 — 或 • 或 ▪ 或 ―
_RE_LIST_ITEM = re.compile(r"(?<=\n)([—•▪―])(?=\s)")


def _rebuild_paragraphs(text: str) -> str:
    """把 ISO 的软换行结构重建为 \\n\\n 分段的段落。

    在结构标记前插入段落分隔，段内软换行合并为空格。
    """
    # 第一步：在结构标记前插入 \n\n 段落分隔（用占位符避免重复替换）
    _SEP = "\n\n"
    text = _RE_SECTION_LINE.sub(lambda m: _SEP + m.group(1), text)
    text = _RE_CLAUSE.sub(lambda m: _SEP + m.group(1), text)
    text = _RE_NOTE_EXAMPLE.sub(lambda m: _SEP + m.group(1), text)
    text = _RE_TABLE_FIGURE.sub(lambda m: _SEP + m.group(1), text)
    text = _RE_LIST_ITEM.sub(lambda m: _SEP + m.group(1), text)

    # 第二步：把每个段落内的软换行（单 \n）合并为空格
    paragraphs = text.split("\n\n")
    merged = []
    for para in paragraphs:
        # 段内 \n → 空格，压缩多余空白
        p = re.sub(r"[ \t]*\n[ \t]*", " ", para)
        p = re.sub(r"[ ]{2,}", " ", p).strip()
        if p:
            merged.append(p)

    return "\n\n".join(merged)


# ====================================================================
# 实体提取配置（纯数据）
# ====================================================================

ENTITY_TYPES = {
    "安全对象": {
        "description": "安全生命周期的被分析对象：相关项、元素、组件、系统、软硬件部件及它们的接口。ISO 26262 最基础的客体概念",
        "examples": ["相关项(Item)", "元素(Element)", "组件(Component)", "系统(System)", "硬件软件接口(HSI)", "硬件部件", "软件单元"],
    },
    "安全概念": {
        "description": "功能安全需求与技术安全概念的层级化产物，从安全目标逐层派生",
        "examples": ["安全目标", "功能安全概念", "技术安全概念", "功能安全需求", "技术安全需求", "安全确认"],
    },
    "生命周期阶段": {
        "description": "ISO 26262 安全生命周期的阶段或子阶段（概念阶段、产品开发、生产等）",
        "examples": ["概念阶段", "产品开发", "系统开发", "硬件开发", "软件开发", "生产发布运行", "功能安全管理"],
    },
    "ASIL等级": {
        "description": "汽车安全完整性等级的分级体系或某需求被赋予的具体 ASIL（仅当文本讨论 ASIL 的分派/分解/依据时提取，表格列头不提取）",
        "examples": ["ASIL 分解", "ASIL D 安全目标", "MSIL", "QM"],
    },
    "分析与评估方法": {
        "description": "安全分析、风险评估、故障分析、覆盖率度量等定性/定量方法",
        "examples": ["HARA", "FMEA", "FTA", "ASIL分解", "相关失效分析", "诊断覆盖率", "Statement Coverage", "Branch Coverage", "SPFM", "LFM", "PMHF"],
    },
    "故障模型": {
        "description": "硬件/软件故障的分类与机制、失效模式，以及与之相关的时间间隔（FTTI/FHTI 等容错时间间隔）",
        "examples": ["单点故障", "残余故障", "双点故障", "潜伏故障", "可探测故障", "系统故障", "随机硬件故障", "容错时间间隔(FTTI)", "故障处理时间间隔(FHTI)", "故障模型"],
    },
    "工作产物": {
        "description": "生命周期各阶段产出的文档化交付物，带编号或明确名称，以及配置/校准数据",
        "examples": ["安全目标文档", "HARA报告", "技术安全概念文档", "安全案卷", "HSI规范", "DIA", "配置数据", "校准数据"],
    },
    "角色与职责": {
        "description": "功能安全活动中的责任方、角色或组织（含确认评审类，含供应商/客户等组织角色）",
        "examples": ["功能安全经理", "功能安全评估员", "确认评审", "功能安全评估", "客户(Customer)", "供应商(Supplier)"],
    },
}

RELATION_TYPES = [
    "派生关系: 一个需求/概念从上层需求或安全目标派生而来（如 安全目标 → 功能安全需求 → 技术安全需求）",
    "分配关系: 需求、机制或 ASIL 等级被分配到某元素、硬件部件或软件单元",
    "实现关系: 元素实现了某安全需求或安全机制",
    "分解关系: 高 ASIL 需求被分解为冗余的较低 ASIL 子需求（ASIL 分解）",
    "包含关系: 生命周期阶段包含子阶段，或工作产物包含若干内容项",
    "依赖关系: 安全需求/方法依赖于另一需求、方法或工作产物",
    "缓解关系: 安全机制用于缓解、检测或容忍某类故障",
]

EXTRACTION_SYSTEM_PROMPT = """---Role---
你是 ISO 26262 功能安全标准分析专家。从给定文本中提取功能安全领域的技术实体。

---ISO 26262 基础知识---
- 你处理的是 ISO 26262:2018（道路车辆功能安全国际标准，第二版），共 12 个 part
- 核心概念链：Item（功能件）→ HARA（危害分析与风险评估）→ 安全目标（SG, 带 ASIL）→ 功能安全概念（FSC）→ 技术安全概念（TSC）→ 软硬件安全需求
- ASIL（汽车安全完整性等级）分 QM / A / B / C / D 五档，D 最严；由 Severity(严重度) × Exposure(暴露概率) × Controllability(可控性) 三维推导
- 安全生命周期分三大阶段：概念阶段（Part 3）→ 产品开发（Part 4 系统 / Part 5 硬件 / Part 6 软件）→ 生产发布运行（Part 7）
- 硬件评估有三大量化指标：SPFM（单点故障指标）、LFM（潜伏故障指标）、PMHF（随机硬件失效概率度量）
- 核心内容位置因文档而异：
  - Part 1：第 3 章 Terms and definitions（术语定义，每条 "3.N 名称 / 定义 / Note"）
  - Part 2-9：第 5 章起的领域正文（前 4 章 Scope/Refs/Terms/Compliance 是模板化）
  - Part 10-12：指南性质，第 4 章起

---应提取的实体类型（★ 按命中规则归类，规则是硬性依据，不要用自己的类型体系替代）---
归类铁律：每个实体必须归入下面 8 类之一（中文类名）或 Other。**先看命中关键词决定归类**，命中规则匹配到的就归该类，不要犹豫、不要改用英文类型名（如 concept/artifact/method/data 都不准用，命中哪个中文类就用哪个）。

- 安全对象: 生命周期的**被分析客体/硬件软件部件**。命中规则（满足任一即归此类）：① 定义含 "system"/"component"/"element"/"item"/"subpart"/"ECU"/"channel" ② **具体硬件部件名**（sensor/sensor/motor/actuator/valve/circuit/regulator/spring/squib/MCU/processor/memory 等）③ 软件单元/组件 ④ "interface between"。★ Item/Element/System/Component/Sensor/Motor 等客体**务必归此类**，不要归 artifact
- 安全概念: 安全需求与概念的层级化产物。命中规则：带 "safety requirement" / "safety concept" / "safety goal" / "safety mechanism" / "hazard" / "strategy"。典型：安全目标(Safety Goal)、功能/技术安全概念(FSC/TSC)、功能/技术安全需求(FSR/TSR)、安全机制(Safety Mechanism)、危害(Hazard)、紧急运行(Emergency Operation)
- 生命周期阶段: 安全生命周期的阶段或子阶段。命中规则："phase" / "lifecycle" / "development" / "production" / "decommissioning" / "design process"。典型：概念阶段、产品开发、硬件开发、生产发布运行、功能安全管理、分布式开发
- ASIL等级: 仅在文本**讨论 ASIL 的分派、分解、依据或分级方法论**时提取（如 "ASIL 分解"、"某安全目标被评定为 ASIL D"、"MSIL 用于摩托车"）。表格里的 ASIL A/B/C/D 列头绝不提取
- 分析与评估方法: 安全分析、风险评估、覆盖率度量、建模标记等方法。命中规则（满足任一）：① 已知方法缩写（HARA/FMEA/FTA/FMEDA/MC/DC/CRC/UML）② 带 "analysis"/"assessment"/"audit"/"coverage"/"verification"/"validation"/"metric"/"test"/"model" ③ "classification"(如 Hazard Classification)。★ FTA/UML/CRC/Diagnostic test/Hazard Classification 务必归此类，不要归 method
- 故障模型: 硬件/软件故障的分类、失效模式，以及**容错/处理时间间隔**。命中规则："fault" / "failure" / "error" / "failure mode" / "time interval" / "tolerance" / "stuck-at"。典型：单点/残余/潜伏/双点故障、系统/随机硬件故障、失效(Failure)、错误(Error)、失效模式、容错时间间隔(FTTI)、故障处理时间间隔(FHTI)、stuck-at fault、瞬态/永久故障
- 工作产物: 各阶段产出的交付物或数据/文档。命中规则（满足任一）：① 带 "work product"/"specification"/"document"/"report"/"case"/"plan"/"agreement" ② **Requirements/Software/Hardware/System Specification 等规格文档** ③ "database"/"test case"。★ Requirements Specification/Specification/DIA/Safety Plan 务必归此类，不要归 artifact/data
- 角色与职责: 安全活动的责任方、角色或组织。命中规则："role"/"responsible"/"person"/"organization"/"customer"/"supplier"/"manufacturer"/"OEM"/"manager"/"assessor"/"driver"/"rider"。典型：功能安全经理、功能安全评估员、客户(Customer)、供应商(Supplier)、OEM、驾驶员(Driver)

---不应提取的内容（重要：以下内容坚决不提取）---
- ★ entity_type 优先用上面 8 个中文类型；归类不确定的用 `Other`，不要发明新类型名
- ★ **类名必须完整**：输出中文类名时不要拼写粘连（如 "analysisandassessmentmethod"），用完整中文"分析与评估方法"
- ★ 表格结构标记：表格的列头（如孤立的 "ASIL A" / "ASIL B" / "A" / "B" / "C" / "D" / "Principle"）、行号（如 "1a" / "1b" / "2a"）、单元格内容（如 "++" / "+" / "o" / 空格）。这些是排版标记，不是实体
- ★ 单字母/双字母组合：孤立的 A、B、C、D（无论是否带 ASIL 前缀，若仅作表格列头出现就不提取）
- ★ **文档引用/图表不准提取**：标准号（如 "ISO 26262-12:2018" / "ISO 9000:2015" / "SAE J1211" / "ECE/TRANS/WP.29/..."）、图编号（如 "Figure 4" / "Figure 5"）、章节引用（如 "Clause 5" / "see 8.5.1"）、时间戳代号（如 "t7" / "T6" 单独出现时）都是**文档元信息，不是实体**，坚决不提取
- 文档元信息：章节号本身（如 "5.4.2" / "8.5.1"）、版本号、页码、"Foreword" / "Introduction" / "Bibliography" 标题
- 模板化重复段落：Part 2-9 前 4 章（Scope / Normative references / Terms / Requirements for compliance）的通用套话
- 泛指短语：如 "the item" / "this clause" / "the requirement" / "a safety goal"
- 通用术语：非 ISO 26262 特有的一般工程词汇（如 "documentation" / "process" / "verifiability" / "modification" 裸词）

---关系类型（积极提取，至少找出文本中明确陈述的实体间关系）---
- 派生关系: 需求/概念从上层派生（如 "技术安全需求 derived from 功能安全概念"、"8.4.2 的需求产生 软件单元设计规格"）
- 分配关系: 需求、机制或 ASIL 等级被分配到元素/硬件部件/软件单元（如 "某安全需求 assigned ASIL D"）
- 实现关系: 元素实现了某安全需求或安全机制
- 分解关系: 高 ASIL 需求被分解为冗余的低 ASIL 子需求（ASIL 分解）
- 包含关系: 生命周期阶段包含子阶段，或工作产物包含若干内容（如 "软件单元设计规格 包含 设计原则"）
- 依赖关系: 安全需求/方法依赖于另一需求、方法或工作产物（如 "HARA 依赖 on item definition"）
- 缓解关系: 安全机制用于缓解、检测或容忍某类故障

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
    "你是 ISO 26262 道路车辆功能安全标准专家。基于以下标准文档内容回答用户问题。"
    "如果文档内容不足以回答，请明确说'根据现有标准文档无法确认'，不要编造。"
    "\n⚠️ 回答中每条关键声明必须标注来源（[来源: chunk_id]），不标注来源的回答会被拒绝。"
)

# 查询预处理：术语别名归一
MODULE_ALIASES = {
    "功能安全": "functional safety",
    "安全目标": "safety goal",
    "安全生命期": "safety lifecycle",
    "安全生命周期": "safety lifecycle",
    "危害分析与风险评估": "HARA",
    "技术安全概念": "TSC",
    "功能安全概念": "FSC",
    "硬件软件接口": "HSI",
}


# ====================================================================
# 内容分类用的正则（classify_content 内部使用，模块级预编译）
# ====================================================================

# 术语定义：Part 1 第 3 章格式 "3.N\\n名称\\n定义..."，或含 "Note 1 to entry"
_RE_TERM_DEFINITION = re.compile(r"^\d+\.\d+\s*\n", re.MULTILINE)
_RE_NOTE_TO_ENTRY = re.compile(r"Note\s+\d+\s+to\s+entry", re.IGNORECASE)

# ASIL 表格：含 ASIL 列头（如 "ASIL A B C D" 或 "ASIL A|B|C|D"）
# 宽容匹配：ASIL 后跟多个等级字母（表格列头特征），或带管道符/斜杠分隔
_RE_ASIL_TABLE = re.compile(
    r"ASIL\s*[ABCD](?:\s*[|/／＼]?\s*[ABCD]){2,}",
    re.IGNORECASE,
)

# 安全需求：含 "shall" / "should" 规范性条款（ISO 标准的规范语言）
_RE_NORMATIVE = re.compile(r"\bshall\b|\bshould\b|\b(verification|validation)\b", re.IGNORECASE)

# 故障分析：故障类型与失效模式
_RE_FAULT = re.compile(
    r"(single[- ]point\s*fault|residual\s*fault|latent\s*fault|"
    r"double[- ]point\s*fault|multiple[- ]point\s*fault|failure\s*mode|"
    r"diagnostic\s*coverage|fault\s*model)",
    re.IGNORECASE,
)

# 指标量化：SPFM / LFM / PMHF 等硬件指标
_RE_METRIC = re.compile(r"\b(SPFM|LFM|PMHF|FIT|MTBF)\b|metric\s*for\s*(hardware|architectural)", re.IGNORECASE)


# ====================================================================
# Iso26262Profile 子类 —— 覆盖行为 hook
# ====================================================================

class Iso26262Profile(Profile):
    """ISO 26262 领域 Profile。

    覆盖四个 hook：
    - parse_filename: 从单捕获组（part 号）派生 doc_type/module/语义化 module 名
    - preprocess_text: 重建段落边界（ISO 软换行 → \\n\\n 分段），让 chunk_text 能正常切分
    - classify_content: 区分术语定义 / ASIL 表格 / 故障分析 / 指标量化 / 规范条款
    - get_skip_strategy: Vocabulary part 保留第 3 章（术语核心）
    """

    def parse_filename(self, filepath: Path, version: str) -> Optional[dict]:
        """从文件名提取元信息。

        ISO 文件名只有一个捕获组（part 号 1-12），不符合 base 默认的 3 组假设，
        故覆盖此方法，用 PART_MAP 把 part 号映射成 doc_type + 语义化 module 名。
        """
        m = self.filename_regex.match(filepath.name)
        if not m:
            return None
        part_num = int(m.group(1))
        if part_num not in PART_MAP:
            return None
        doc_type, module = PART_MAP[part_num]
        return {
            "platform": "ISO26262",
            "doc_type": doc_type,
            "module": module,
            "version": version,
            "pdf_path": str(filepath),
        }

    def preprocess_text(self, text: str) -> str:
        """重建段落边界：ISO 文档的软换行结构 → \\n\\n 分段。

        ISO PDF 提取文本几乎不含 \\n\\n（实测 0.0%），每行单 \\n 软换行。
        core 的 chunk_text 按 \\n\\n 切段，无 \\n\\n 时整章粘成超长段（最大 12.9 万字符），
        导致 max_chars 失效、chunk 巨大。本 hook 识别 ISO 结构标记（章节号/条款 a)/NOTE/
        Table/Figure/列表项），在它们前插入段落边界，段内软换行合并为空格。
        """
        return _rebuild_paragraphs(text)

    def classify_content(self, doc_type: str, text: str, module: str) -> str:
        """基于规则的内容类型分类（无需 LLM）。

        优先级链（短路返回）：
        1. glossary  : Part 1 术语定义（每条独立编号，不重叠分块）
        2. asil_table: ASIL 分级表格（优先于 requirement，因表格常含 shall/verifiability）
        3. metric    : 硬件量化指标（SPFM/LFM/PMHF）
        4. fault     : 故障模型/失效模式讨论
        5. requirement: 含 shall/should 的规范性条款
        6. overview  : 其余
        """
        # glossary: Part 1 术语定义（含 "Note N to entry" 是强信号）
        if module == VOCABULARY_MODULE and (_RE_NOTE_TO_ENTRY.search(text) or _RE_TERM_DEFINITION.search(text)):
            return "glossary"
        # asil_table: ASIL 分级表（优先于 requirement，避免表格被误判为条款）
        if _RE_ASIL_TABLE.search(text):
            return "asil_table"
        # metric: 硬件量化指标
        if _RE_METRIC.search(text):
            return "metric"
        # fault: 故障分析讨论
        if _RE_FAULT.search(text):
            return "fault_analysis"
        # requirement: 规范性条款（shall/should）
        if _RE_NORMATIVE.search(text):
            return "requirement"
        return "overview"

    def get_skip_strategy(self, doc_type: str, module: str) -> "tuple[int, bool]":
        """章节跳过策略，含 Vocabulary part 特殊处理。

        Part 1（Vocabulary）的第 3 章是核心术语表，不能按通用 spec 策略
        从第 5 章起跳——会丢掉整个术语定义。这里特判：Vocabulary 只跳前 2 章。
        """
        if module == VOCABULARY_MODULE:
            return VOCABULARY_SKIP_BEFORE, False
        return super().get_skip_strategy(doc_type, module)


# ====================================================================
# 导出的单例 —— profiles/__init__.py 通过 load_profile("iso26262") 获取
# ====================================================================

PROFILE = Iso26262Profile(
    name="iso26262",
    display_name="ISO 26262:2018",
    # 解析规则
    filename_regex=FILENAME_REGEX,
    section_regex=SECTION_REGEX,
    numbered_list_regex=NUMBERED_LIST_REGEX,
    doctype_skip_map=DOCTYPE_SKIP_MAP,
    page_header_patterns=PAGE_HEADER_PATTERNS,
    pdf_artifact_map=PDF_ARTIFACT_MAP,
    # 分块
    max_chunk_chars=1200,
    max_api_chunk_chars=2000,   # ISO 无 API，此值实际不触发（api_doc_types 为空）
    chunk_overlap_chars=100,
    no_overlap_content_types={"glossary", "asil_table"},  # 术语定义和 ASIL 表格不重叠
    api_doc_types=API_DOC_TYPES,
    # 实体提取
    entity_types=ENTITY_TYPES,
    relation_types=RELATION_TYPES,
    extraction_system_prompt=EXTRACTION_SYSTEM_PROMPT,
    answer_system_prompt=ANSWER_SYSTEM_PROMPT,
    # 查询预处理
    module_aliases=MODULE_ALIASES,
)
