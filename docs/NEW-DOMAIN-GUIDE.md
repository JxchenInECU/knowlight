# 接入新领域知识库

> **写给 LLM 的开发指南**：当用户要接入一个新领域文档（非 AUTOSAR），按本文档的流程操作。
> 用户看到的简介在 `README.md`；架构总览在 `Agent.md`。

本文档是**操作手册**，不是教程。读完应能独立完成一个新领域的 profile + parser 接入，且 `core/` 主流程零改动。

---

## 0. 先判断要不要改 core

**默认假设：core 不改。** 90% 的场景只新增 `profiles/<name>.py` + 注册 + 建 config.json。

只有一种情况要动 core：**文档格式不是 PDF**（是 Markdown / HTML / 纯文本 / docx 等）。这种走本文档 §6 的"新增 parser"路径，且只加一个分发分支，不改 parser.py 主流程。

判断决策树：

```
新领域文档是什么格式？
│
├─ PDF + 有 TOC（书签目录）
│   └─→ §1~§5（标准路径，写 Profile 即可，core 不动）
│
├─ PDF 但结构特殊（双栏 / 扫描 / 无 TOC / 特殊版式）
│   └─→ §1~§5 + §5.4（覆盖 is_special_layout / parse_special_layout）
│
└─ 非 PDF（md/html/txt/docx）
    └─→ §1~§4 + §6（新增 parser_<format>.py + engine 分发）
```

---

## 1. 核心认知：Chunk 是唯一的接口边界

整个解析层的契约就一句话：

```
[文件] ──parse_*──→ [list[Chunk]] ──engine──→ [LightRAG 索引]
```

只要你的代码最终产出 `list[Chunk]`，且 Chunk 字段填得合理，**下游 engine、向量库、查询全部不关心 chunk 怎么来的**。

所以"新领域接入"本质是回答两个问题：
1. **怎么把文件切成 Chunk**（格式问题 → parser 负责）
2. **关心哪些实体/关系、怎么提问**（语义问题 → profile 负责）

两者正交。

---

## 2. Chunk 字段契约（必须填对）

来自 `knowlight/core/chunk.py`：

| 字段 | 含义 | 新领域怎么填 |
|---|---|---|
| `chunk_id` | 全局唯一 ID | 用 `profile.build_chunk_id()` 生成 |
| `platform` | 平台/分类占位 | 没有就用 `"default"` 或领域代号 |
| `doc_type` | 文档类型 | 如 `"spec"` / `"guide"` / `"api"` |
| `module` | 模块/子主题 | 如章节名、组件名；无则 `"main"` |
| `version` | 版本号 | 透传 build 时的 version 参数 |
| `section` | 章节/位置标记 | 如 `"7.1"` 或 `"p10-15"` |
| `content_type` | 内容类型标签 | `classify_content` 的返回值 |
| `content` | 纯正文 | 实际文本 |
| `content_for_rag` | 含元数据标记的文本 | `content + meta_tag`，供 LightRAG 索引 |
| `parent_section` | 父章节 | 层级结构，无则 `""` |
| `pdf_path` | 来源路径 | 实际是"来源文件路径"，不止 PDF |

**底线规则**：`chunk_id` 必须全局唯一；`content` 和 `content_for_rag` 不能为空。

---

## 3. 决定难度档位

对照 Profile 的能力，判断你属于哪一档：

| 档位 | 文档特征 | 需要做什么 |
|---|---|---|
| **A. 纯数据** | 文件名有规律 + PDF 有 TOC + 章节式正文 | 只填 dataclass 字段，不覆盖任何 hook |
| **B. 局部覆盖** | 大体同 A，但某一点对不上 | A + 覆盖 1~2 个 hook（见 §5） |
| **C. 格式不同** | 非 PDF，或 PDF 结构根本不同 | A/B + 新增 parser（见 §6） |

大部分领域是 A 或 B。AUTOSAR 自己也只是 B（覆盖了 4 个 hook）。

---

## 4. 标准路径：写一个新 Profile

### 4.1 创建文件 `knowlight/profiles/<name>.py`

参考 `profiles/autosar.py` 的三段结构：**纯数据 → 行为 hook → 单例导出**。

### 4.2 必填的数据字段

逐项确认，**这些字段决定了文件能否被识别和正确切分**：

```python
import re
from .base import Profile

# ---- 解析规则 ----
FILENAME_REGEX = re.compile(r"^你的文件名模式\.pdf$")
#   捕获组 = 元信息来源。base 默认假设 3 组 (platform)(doc_type)(module)
#   若你的文件名不是 3 组，必须覆盖 parse_filename（见 §5.2）

SECTION_REGEX = re.compile(r"^\d+(\.\d+)*\s+\w")  # 章节标题正则
#   必须能匹配 "7.1 Function Description" 这类
#   关键：要区分"真章节"和"编号列表项"

NUMBERED_LIST_REGEX = re.compile(r"^\d+\.\s+\w")  # 排除列表项误判
#   和 SECTION_REGEX 协同：标题匹配 SECTION 但不匹配此式才保留

DOCTYPE_SKIP_MAP = {
    "spec":  {"skip_before": 0, "skip_appendix": False},
    # doc_type → 跳过策略。前 N 章是模板化内容的才设 skip_before
}

PAGE_HEADER_PATTERNS = [
    # re.compile(..., re.MULTILINE),  PDF 页眉正则，从实际 PDF 抽样
]

PDF_ARTIFACT_MAP = {}  # 编码瑕疵替换，如 {"△": ""}，先空着，跑一遍看脏数据再加

# ---- 分块参数 ----
max_chunk_chars = 1200        # 普通 chunk 上限
max_api_chunk_chars = 2000    # API/定义类上限（更长，因为不可截断）
chunk_overlap_chars = 100     # 相邻 chunk 重叠
no_overlap_content_types = {"api_def", "glossary"}  # 不重叠的内容类型
API_DOC_TYPES = {"spec"}      # 哪些 doc_type 用 api 分块大小（大写常量，§4.5 单例引用）
```

**关于 SECTION_REGEX 和 NUMBERED_LIST_REGEX 的协同**（重要，容易错）：

这是一对组合拳。SECTION 必须匹配，NUMBERED_LIST 必须不匹配，才认为是真章节：

| 标题示例 | SECTION 匹配 | LIST 匹配 | 结论 |
|---|---|---|---|
| `7.1 Function` | ✓ | ✗ | 章节 ✓ |
| `1. Foo` | ✓ | ✓ | 列表，排除 |
| `1. foo` | ✗ | ✓ | 列表，排除 |

NUMBERED_LIST 的作用是**双重保险**——拦截 `1. Foo` 这种"列表项伪装成章节"的情况。

### 4.3 必填的实体提取字段

这决定了知识图谱里有什么节点和边：

```python
ENTITY_TYPES = {
    "类型名1": {
        "description": "这一类实体是什么，分层/范围/特征",
        "examples": ["实例1", "实例2", "实例3"],  # 至少 3 个，帮 LLM 校准
    },
    # ... 通常 3~6 类，太少图谱稀疏，太多 LLM 混乱
}

RELATION_TYPES = [
    "关系名1: 一句话说明语义（含典型触发场景）",
    # ... 通常 4~8 种
]

EXTRACTION_SYSTEM_PROMPT = """..."""  # 见 §4.4
ANSWER_SYSTEM_PROMPT = "你是<领域>专家。严格基于文档回答，不足则明说不知道。"

MODULE_ALIASES = {
    # "全称或别名": "规范名"，查询前归一化，避免重复节点
}
```

### 4.4 写 EXTRACTION_SYSTEM_PROMPT

这是 prompt 工程的核心，直接影响实体质量。AUTOSAR 的版本（`autosar.py` 的 `EXTRACTION_SYSTEM_PROMPT`）是好模板，结构必须是：

```
---Role---             ← 角色定位（"你是 XX 规范分析专家"）
---领域基础知识---       ← 2~5 条背景，让 LLM 理解术语体系
---应提取的实体类型---   ← 逐类说明 + 命名特征 + 例子
---不应提取的内容---     ← 负样本！很重要，抑制垃圾实体
---关系类型---          ← 每种关系的语义和触发场景
---Instructions---     ← LightRAG 标准输出格式（照抄 autosar，别改占位符）
---Examples---         ← {examples} 占位符，engine 会填充
```

**写 prompt 的关键原则**：

1. **双向指引**：同时给"应提取"和"不应提取"。后者是质量关键——明确排除模板化内容（章节号、版本号、目录、致谢）、泛指短语（"this module"、"the function"）。
2. **命名约定即类型特征**：如果领域有命名规范（如 `Module_Function`、`SG_001`、`ASIL_X`），写出来，LLM 能用正则特征辅助判断。
3. **占位符别动**：`{entity_types}` / `{tuple_delimiter}` / `{completion_delimiter}` / `{examples}` 是 LightRAG 运行时替换的，原样保留。
4. **关系里给具体例子**：如 AUTOSAR 的"实现关系"附了 `[SWS_Com_00010] -> SRS_Com_0`，这种领域特化示例大幅提升关系抽取准确率。

### 4.5 导出单例

文件末尾：

```python
PROFILE = Profile(
    name="<name>",                 # 必须和文件名、REGISTRY key 一致
    display_name="<人类可读名>",
    filename_regex=FILENAME_REGEX,
    section_regex=SECTION_REGEX,
    numbered_list_regex=NUMBERED_LIST_REGEX,
    doctype_skip_map=DOCTYPE_SKIP_MAP,
    page_header_patterns=PAGE_HEADER_PATTERNS,
    pdf_artifact_map=PDF_ARTIFACT_MAP,
    max_chunk_chars=1200,
    max_api_chunk_chars=2000,
    chunk_overlap_chars=100,
    no_overlap_content_types={"api_def", "glossary"},
    api_doc_types=API_DOC_TYPES,
    entity_types=ENTITY_TYPES,
    relation_types=RELATION_TYPES,
    extraction_system_prompt=EXTRACTION_SYSTEM_PROMPT,
    answer_system_prompt=ANSWER_SYSTEM_PROMPT,
    module_aliases=MODULE_ALIASES,
)
```

---

## 5. 行为 hook 覆盖（档位 B）

只在默认实现不够用时覆盖。每个 hook 的触发场景和签名：

### 5.1 `preprocess_text(self, text: str) -> str`（标准类文档常需要）

**何时覆盖**：PDF 提取的文本段落分隔符不是 `\n\n`（core 的 `chunk_text` 假设 `\n\n` 分段）。
这在**标准类文档**里非常常见 —— 如 ISO/IEC/GB 标准的 PDF 用单 `\n` 软换行排版，
连续段落之间只有一个换行符，导致所有段落被 `chunk_text` 当成一个段落、无法按逻辑切分，
chunk 内容会「粘在一起」成一大坨。

**调用时机**：`clean_page_text` 之后、`chunk_text` 之前。所以你拿到的是已清理页眉/页脚的文本，
只需专注修复段落边界。

**典型实现**（软换行→段落边界重建）：识别「小写字母/逗号/连字符后的单换行」是软换行（合并），
「句号后的单换行」是真段落边界（转成 `\n\n`）。范本见 **`knowlight/profiles/iso26262.py`**
的 `preprocess_text` —— 它把 ISO 标准的软换行文本重建为有清晰段落边界的文本，是该 hook 的
教科书级实现。

```python
def preprocess_text(self, text: str) -> str:
    # 示例：句号后的单换行视为段落边界，转成 \n\n
    # 注意：先处理软换行（小写+逗号结尾的换行合并），再处理段落边界
    # 完整实现见 iso26262.py
    ...
    return text
```

> 💡 **判断要不要覆盖**：跑完层1 `dryrun_profile.py`，如果 chunk 普遍超大（>2000 字符）且
> 内容是多个段落粘在一起，大概率就是缺这个 hook。见 §9 常见坑表。

### 5.2 `parse_filename(self, filepath, version) -> Optional[dict]`

**何时覆盖**：文件名捕获组不是 3 个，或字段顺序不是 `(platform)(doc_type)(module)`。

**返回的 dict 必须含键**：`platform` / `doc_type` / `module` / `version` / `pdf_path`。没有的字段用占位值（`"default"` / `"main"`）填，不要省略。

```python
def parse_filename(self, filepath, version):
    m = self.filename_regex.match(filepath.name)
    if not m:
        return None
    return {
        "platform": "default",
        "doc_type": m.group(1),
        "module":   m.group(2),
        "version":  version,
        "pdf_path": str(filepath),
    }
```

### 5.3 `classify_content(self, doc_type, text, module) -> str`

**何时覆盖**：需要区分内容类型（影响分块大小和重叠策略）。

**返回值约定**：返回的字符串如果在 `no_overlap_content_types` 里，分块时不重叠；doc_type 在 `api_doc_types` 里，用更大的分块窗口。

**推荐用规则链（短路 if-return）**，参考 autosar.py `classify_content` 的优先级链写法。先验最明确的（如 doc_type+module 组合），后验通用的（正则关键词）。
**表格/结构化内容识别**的范本见 iso26262.py（它识别 `asil_table` 类型，含 ASIL 分级表格的特殊处理）。

**正则建议模块级预编译**，避免每次调用重编译：

```python
_RE_API = re.compile(r"\w+\s*\([^)]*\)\s*;")  # 模块级常量

class MyProfile(Profile):
    def classify_content(self, doc_type, text, module):
        if doc_type == "api" and _RE_API.search(text):
            return "api_def"
        # ...
        return "overview"
```

### 5.4 `is_special_layout(self, doc) -> bool` + `parse_special_layout(self, doc, meta) -> list[Chunk]`

**何时覆盖**：某些 PDF 是 PPT 导出、双栏、扫描等非章节式版式，TOC 切分会失败或质量差。

**检测策略**：从 `doc.get_toc()` 的标题模式判断（如 AUTOSAR 检测 `Folie` 标题 >5 个）。阈值是经验值，混合文档可能漏判——保守起见宁可误判走降级，也别让特殊文档走标准路径返回空。

**降级策略**：放弃 TOC 切分，按固定页数分块（autosar.py 用每 5 页一 chunk）。section 字段记 `p{start}-{end}`。

**避免循环导入**：`parse_special_layout` 内部如需用 Chunk 或 clean_page_text，**函数内 import**（见 autosar.py 的 `parse_special_layout` 实现），不要模块顶部 import。

### 5.5 `get_skip_strategy(self, doc_type, module) -> tuple[int, bool]`

**何时覆盖**：跳过策略不只按 doc_type 查表，还要看 module（如 AUTOSAR 的 Glossary 特例）。

```python
def get_skip_strategy(self, doc_type, module):
    if doc_type == "tr" and module == "Glossary":
        return 4, True
    return super().get_skip_strategy(doc_type, module)  # 回退到查表
```

### 5.6 `build_chunk_id` / `build_meta_tag`

**几乎不需要覆盖**。默认格式够用。只有当 chunk_id 默认格式会撞车（不唯一）时才改。

---

## 6. 非 PDF 文档：新增 parser（档位 C）

文档格式不是 PDF 时，**不要硬塞进 parse_pdf**。新建独立的 parser 模块。

### 6.1 创建 `knowlight/core/parser_<format>.py`

核心契约：**返回 `list[Chunk]`**。内部怎么实现随意。

```python
# core/parser_md.py
from pathlib import Path
from .chunk import Chunk
from ..profiles.base import Profile

def parse_markdown(filepath: Path, profile: Profile, version: str) -> list[Chunk]:
    text = filepath.read_text(encoding="utf-8")
    # 用 "## " 切章节，调用 profile 的 hook 复用规则
    # ... 组装 Chunk，字段填法见 §2
    return chunks
```

**设计自由度**：你的 parser 可以调 profile 的任何 hook（`build_chunk_id` / `classify_content` / `build_meta_tag`），复用领域规则；也可以完全自包含。取决于格式差异多大。

### 6.2 在 engine.py 加后缀分发

找到 engine 里调 `parse_pdf` 的地方（通常在 `build()` 流程），改成按文件后缀路由。**只加分支，不动主流程**：

```python
# engine.py 的 build 流程里
def _parse_file(filepath, profile, version):
    suffix = filepath.suffix.lower()
    if suffix == ".pdf":
        from .parser import parse_pdf
        return parse_pdf(filepath, profile, version)
    elif suffix in (".md", ".markdown"):
        from .parser_md import parse_markdown
        return parse_markdown(filepath, profile, version)
    elif suffix == ".html":
        from .parser_html import parse_html
        return parse_html(filepath, profile, version)
    else:
        logger.warning(f"Unsupported format: {suffix}")
        return []
```

**懒 import**：各 parser 在分支内 import，避免主模块加载所有格式的依赖（如 PDF 的 fitz、HTML 的 bs4）。

### 6.3 Profile 仍需提供语义层

即使格式不同，Profile 的**实体类型 / prompt / 关系**仍然必需——这部分跟格式无关，engine 索引和查询时都要用。所以档位 C = 档位 A/B（语义）+ 新 parser（格式）。

---

## 7. 注册和配置（所有档位都要做）

### 7.1 注册到 REGISTRY

编辑 `knowlight/profiles/__init__.py`，加一行：

```python
REGISTRY: Dict[str, str] = {
    "autosar": "knowlight.profiles.autosar",
    "<name>":  "knowlight.profiles.<name>",   # ← 新增
}
```

### 7.2 创建知识库配置

新建目录 `knowledge_bases/<kb_name>/`，放 `config.json`：

```json
{
  "_说明": "<知识库简述>",
  "profile": "<name>",
  "workspace": "<kb_name>",
  "version": "<版本号>",
  "doc_dir_env": "<NAME>_DOC_DIR",
  "models": {
    "extraction":   {"model": "deepseek-v4-flash", "temperature": 0.1, "max_tokens": 6144},
    "answer_flash": {"model": "deepseek-v4-flash", "temperature": 0.3, "max_tokens": 8192,
                     "extra_kwargs": {"reasoning_effort": "max"}},
    "answer_pro":   {"model": "deepseek-v4-pro",   "temperature": 0.3, "max_tokens": 8192,
                     "extra_kwargs": {"reasoning_effort": "max", "top_p": 1}},
    "reflect":      {"model": "deepseek-v4-flash", "temperature": 0.1, "max_tokens": 100,
                     "extra_kwargs": {"reasoning_effort": "max"}}
  },
  "retrieval": {
    "mode": "hybrid",
    "top_k": 20,
    "rerank": false,
    "cosine_threshold": 0.2,
    "agentic": {"enabled": false, "max_rounds": 3}
  },
  "answer": {
    "max_tokens": 4096,
    "temperature": 0.3,
    "system_prompt": "你是<领域>专家。严格基于文档回答，不足则明说不知道。"
  },
  "model_selection": {"default": "auto"}
}
```

> **models 是嵌套结构**（每档含 `model`/`temperature`/`max_tokens`，可选 `extra_kwargs`），不是字符串。
> 4 个档位：extraction（构建提取）、answer_flash/pro（查询回答）、reflect（Agentic 反思，可选）。
> `extra_kwargs.reasoning_effort` 可选值：`high`/`max`（DeepSeek V4 Flash 和 Pro 都支持，开启思考模式）。
> `retrieval.agentic.enabled=true` 时启用多轮智能检索（LLM 反思是否补查，最多 max_rounds 次，反思用 reflect 档位）。
> `doc_dir_env` 决定从哪个环境变量读 PDF 目录（见 §7.4）。
> 完整字段定义见 `knowlight/core/config.py` 的 `KBConfig`；现成范本看 `knowledge_bases/autosar_r25_11/config.json` 或 `knowledge_bases/iso26262/config.json`。

原始 PDF 放进 `datasets/<kb_name>/`（路径由 `doc_dir_env` 指向的 ENV 决定，见 §7.4）。

### 7.3 配置分层原则（ENV vs config.json）

knowlight 的配置分三层（优先级高→低）：

```
ENV 环境变量  >  config.json（每知识库）  >  代码默认值
```

**核心判断标准：这个配置跨环境会变吗？**

| 配什么 | 改哪里 | 理由 |
|---|---|---|
| API key / PG 连接 / PDF 路径 / 模型路径 | **ENV**（`.env`） | 部署相关，每台机器不同 |
| 模型档位（temperature/max_tokens） | **config.json** | 领域调优，每库独立 |
| 检索参数（top_k/mode/cosine_threshold） | **config.json** | 领域调优 |
| system_prompt / workspace / version | **config.json** | 领域特有 |
| ENTITY_TYPES / 正则规则 / hook | **profiles/<name>.py** | 领域定义 |

完整 ENV 清单见 `.env.example`（含注释和默认值）。

### 7.4 doc_dir_env：PDF 路径的动态 ENV 名（重要）

config.json 的 `doc_dir_env` 字段决定从哪个 ENV 读 PDF 目录。这是个间接层——**ENV 名本身是配置**：

```json
// knowledge_bases/autosar_r25_11/config.json
{ "doc_dir_env": "AUTOSAR_DOC_DIR" }   // → 读环境变量 AUTOSAR_DOC_DIR

// knowledge_bases/iso26262/config.json
{ "doc_dir_env": "ISO26262_DOC_DIR" }  // → 读环境变量 ISO26262_DOC_DIR
```

**为什么这样设计**（方案 A）：多知识库并存时，各库的 PDF 可以在不同目录，互不干扰。比如同时构建 AUTOSAR（`E:\知识库\R25-11`）和 ISO 26262（`D:\standards\iso26262`），用各自的 ENV 指向各自目录。

**新领域接入时两步**：
1. config.json 设 `doc_dir_env`（如 `"MYDOMAIN_DOC_DIR"`）
2. 部署时在 `.env` 加对应的环境变量（如 `MYDOMAIN_DOC_DIR=/path/to/pdfs`）

如果 ENV 未设，默认用 `knowledge_bases/<kb_name>/pdfs/`（见 `config.py` 的 `KBConfig.doc_dir` 属性回退逻辑）。

### 7.5 准备 glossary.json（必选）

**每个知识库都必须有 `knowledge_bases/<kb_name>/glossary.json`**。这是领域术语表，会被注入到
实体提取的 LLM system_prompt 里（由 `engine.py` 的 `load_glossary()` 加载，在 LightRAG 提取
请求时拼接到 system_prompt），告诉 LLM「遇到这些术语请识别为对应实体」。
没有它，LLM 只能凭上下文猜，实体提取质量显著下降（如 `Com` 被当成普通英文单词而非
Communication module）。

> ⚠️ **必选不是可选**。`load_glossary()` 在文件缺失时会打 warning 日志并跳过注入，构建不会失败，
> 但提取质量会劣化。新领域务必准备此文件后再构建。

#### 文件格式（严格遵守）

```json
{
  "glossary_block": "\n---参考术语表（来自 <来源>）---\n以下术语应在遇到时被识别为<领域>实体：\n\n- [分类1] Term: 定义\n- [分类2] Term: 定义\n",
  "all_terms": {
    "Term1": "缩写或全称",
    "Term2": "缩写或全称"
  }
}
```

**字段说明**：

| 字段 | 必需 | 作用 |
|---|---|---|
| `glossary_block` | ✅ 必需 | 注入 LLM prompt 的整段文本。**这是唯一被代码读取的生效字段**。必须是单个 JSON 字符串（换行用 `\n`） |
| `all_terms` | 预留（可留空 `{}`） | 术语字典（Term → 缩写/全称）。**当前代码未使用此字段**（查询时的术语实体链接走 `_preprocess_question()`，从 PG 实体表查），预留给未来功能（如术语高亮、构建前的实体预校验）。建议填上但不影响运行 |

> 💡 **务实建议**：精力集中在 `glossary_block` 的质量上（术语覆盖度、分类合理、定义精炼），
> 这才是直接影响提取质量的字段。`all_terms` 顺手填即可，不必精雕。

#### glossary_block 格式规范（LLM 生成时严格遵守）

`glossary_block` 是一段纯文本，格式如下（注意每行末尾的 `\n`）：

```
\n
---参考术语表（来自 <标准/规范名 版本>）---\n
以下术语应在遇到时被识别为<领域>实体：\n
\n
- [分类] Term: 定义\n
- [分类] Term: 定义\n
```

**格式硬性要求**：
1. **首字符是 `\n`**（空行，与 system_prompt 拼接时分隔）
2. 第二行 `---参考术语表（来自 XXX）---` 作为标题，`---` 是分隔符
3. 第三行 `以下术语应在遇到时被识别为XXX实体：` 是指令说明
4. 每条术语一行：`- [分类] Term: 定义`，**分类用方括号**，便于 LLM 聚类
5. 每行结尾必须有 `\n`（包括最后一条）
6. **整个 block 是 JSON 字符串**，真实的换行用 `\n` 转义，引号用 `\"` 转义

#### 术语采集建议

- **来源**：领域标准的官方 Glossary / Vocabulary 章节（如 AUTOSAR FO Glossary、ISO 26262 Part 1 Vocabulary）
- **分类**：按领域子系统分（如 AUTOSAR 分 Communication/Diagnostics/Memory/I/O/Safety/Security 等）
- **粒度**：覆盖领域核心名词，**缩写必须收录**（`Com`/`Dem`/`Nm` 等短缩写最容易被 LLM 误判）
- **定义长度**：一句话，20-50 字，说清「是什么」即可，不必抄完整定义
- **数量**：通常 100-300 条（AUTOSAR R25-11 收录 166 条）

#### 参考实现：autosar_r25_11/glossary.json

完整范本见 `knowledge_bases/autosar_r25_11/glossary.json`（166 条，分 8 类）。
新领域生成时对照此文件的格式和字段名。

#### 让 LLM 自动生成新领域 glossary.json 的方法

1. 把领域的 Glossary/Vocabulary PDF（或其文本）喂给 LLM
2. 给 LLM 看本节（§7.5）的格式规范 + autosar 范本的 `glossary_block` 结构
3. 要求 LLM 按格式输出 JSON，分类合理、定义精炼、缩写全覆盖
4. 把输出存为 `knowledge_bases/<kb_name>/glossary.json`
5. 用以下命令验证 JSON 合法（**把 `<kb_name>` 替换为实际知识库名**）：
   ```bash
   python -c "import json; json.load(open('knowledge_bases/<kb_name>/glossary.json',encoding='utf-8')); print('OK')"
   ```

### 7.6 构建验证

```cmd
python scripts\build_kb.py --kb <kb_name>
python scripts\query_kb.py --kb <kb_name> "<一个该领域的典型问题>"
```

---

## 8. 分层验证流程（节省 token 的关键）

**痛点**：必须全量构建完才能验证 profile 质量，但 profile 不合适时构建结果不好，浪费时间和 token。

**解决**：三层漏斗式验证，每层成本递增，失败即停。所有测试产物 100% 落 `<kb>_test` 隔离空间，生产环境零接触，验证完一键全删。

```
层1 纯解析验证    → dryrun_profile.py        零 token / 几秒
   ↓ 通过                                       验证：正则/skip/分块/classify
层2 单样本提取    → test_extraction.py       1 次 LLM 调用
   ↓ 通过                                       验证：prompt / ENTITY_TYPES
层3 小批量提取    → build_kb --benchmark N + extraction_report.py   ~30 次调用
   ↓ 通过                                       验证：整体提取质量
全量构建          → build_kb.py              全量 token
                                                这才动真格

清理              → clean_test.py            任何时候一键删除测试产物
```

### 8.1 测试隔离原则（三层共享）

- **测试边界**：`<kb>_test` workspace + `knowledge_bases/<kb>_test/` 目录
- **生产零接触**：测试脚本只读生产 PDF（doc_dir），不写生产 PG/文件
- **护栏**：所有写测试数据的操作前，自动校验 workspace 以 `_test` 结尾，拒绝误写生产
- **清理**：`clean_test.py` 删所有含 workspace 列的 PG 表（动态扫描，workspace 过滤）+ 测试目录，删后校验生产行数未变

### 8.2 层1：纯解析验证（`dryrun_profile.py`）

```cmd
python scripts\dryrun_profile.py --kb autosar_r25_11
python scripts\dryrun_profile.py --kb autosar_r25_11 --limit 2          :: 只解析前2个PDF
python scripts\dryrun_profile.py --kb autosar_r25_11 --sample-chunks 5  :: 抽样打印5个chunk全文
```

**零 token、零 PG、零 API**。拦住 80% 的 profile 问题。

| 看什么 | 不通过怎么办 |
|---|---|
| 匹配/未匹配 PDF 数 | 未匹配多 → §4.2 的 `FILENAME_REGEX` 漏判 |
| chunk 大小分布 | 全 <500 或 >2000 → 调 `max_chunk_chars` |
| content_type 分布 | 全是 overview → §5.3 的 `classify_content` 未生效 |
| 抽样 chunk 全文 | 页眉没清/章节切错 → §4.2 的 `PAGE_HEADER_PATTERNS` / `SECTION_REGEX` |
| 0 chunk 的文件 | → `SECTION_REGEX` 或 `skip_before` 过严 |

报告输出：`knowledge_bases/<kb>_test/rag_storage/dryrun_report.json`

### 8.3 层2：单样本提取验证（`test_extraction.py`）

```cmd
:: 选一个 api_def chunk，提取实体（1 次 API 调用）
python scripts\test_extraction.py --kb autosar_r25_11 --pick api_def

:: 打标签存档
python scripts\test_extraction.py --kb autosar_r25_11 --pick api_def --label initial

:: 改完 prompt 后再次提取
python scripts\test_extraction.py --kb autosar_r25_11 --pick api_def --label v2_tuned

:: 对比两次（看 prompt 改进效果）
python scripts\test_extraction.py --kb autosar_r25_11 --diff initial v2_tuned
```

**自写 OpenAI 调用，不走 engine**（不写 `lightrag_llm_cache`，不写 `token_usage.json`）。

| 看什么 | 不通过怎么办 |
|---|---|
| 实体类型分布 | 某类一个都没有 → 该类 `ENTITY_TYPES` 的命名特征描述不清 |
| "Other" 占比 | 高 → §4.4 prompt 的"应提取"指引不够，或类型设计不足 |
| 垃圾实体 | 章节号/版本号/泛指 → prompt 的"不应提取"指引需加强 |
| 关系数量 | 0 → `RELATION_TYPES` 或 prompt 关系指引有问题 |

**多次对比**：`--label` 存档到 `extractions/` 子目录，`--diff A B` 按实体名 join 出新增/消失/类型变化，直观看到 prompt 调整的效果。

### 8.4 层3：小批量提取质量报告（`build_kb.py --benchmark N` + `extraction_report.py`）

```cmd
:: 步骤1：小批量构建到测试空间（30 个 chunk，约 30 次 LLM 调用）
:: ★ 加 --sample mixed 按内容类型分层抽样，覆盖各类（见下方说明）
python scripts\build_kb.py --kb autosar_r25_11 --benchmark 30 --sample mixed --test-workspace

:: 步骤2：质量报告（查测试 workspace，零 token）
python scripts\extraction_report.py --kb autosar_r25_11
```

**★ 抽样策略（重要）**：`--benchmark N` 默认取前 N 个 chunk（`--sample first`），
但 PDF 解析后的 chunk 是按文件顺序排列的，前 N 个往往**全是同一类型**
（如 ISO 26262 前 30 个全是 Vocabulary 术语定义）。这会让层3 结果**不代表整体**：
纯术语内容天然难归类（concept 偏高），看不到 requirement/fault_analysis 等类型的真实表现。

用 `--sample mixed` 按 content_type 分层抽样，各类型按真实占比分配名额，
保证覆盖多种类型。iso26262 实测：`first` 30 个全是 glossary（术语），
`mixed` 30 个覆盖 requirement/metric/fault_analysis/asil_table/glossary/overview 六类。

| 看什么 | 不通过怎么办 |
|---|---|
| 实体类型分布（PG 真实数据） | "Other" >30% → 回层2 调 prompt |
| 每类抽样实体名+描述 | 名字奇怪/描述空 → 回层2 |
| 实体密度（实体/chunk） | >15 过度提取，<2 不足 |
| 垃圾实体检测 | 章节号/版本号混入 → prompt 加强 |
| 关系抽样 | 语义不通 → `RELATION_TYPES` 描述优化 |

### 8.5 清理（`clean_test.py`）

```cmd
:: 交互式（推荐，逐项确认）
python scripts\clean_test.py --kb autosar_r25_11

:: 跳过确认（脚本化）
python scripts\clean_test.py --kb autosar_r25_11 --yes

:: 只看不删
python scripts\clean_test.py --kb autosar_r25_11 --dry-run
```

删除：所有含 workspace 列的 PG 表（动态扫描，`WHERE workspace='<kb>_test'`）+ 整个 `knowledge_bases/<kb>_test/` 目录。删除后自动校验生产 workspace 行数未变。

**任何时候**验证完都可以清理，生产环境永远干净。可以反复"层1→层2→层3→清理"循环，直到 profile 调优满意再走全量构建。

### 8.6 完整接入流程（含分层验证）

```
1. 写 profiles/<name>.py（§4）
2. 注册到 REGISTRY + 建 config.json（§7.1-§7.4）
3. ★ 准备 glossary.json（§7.5，必选）—— 层2 提取质量依赖它，缺失会触发 warning
4. ★ 层1：dryrun_profile.py        → 不通过回 §4/§5 调规则（若 chunk 过大/粘连，见 §5.1 preprocess_text）
5. ★ 层2：test_extraction.py       → 不通过回 §4.4 调 prompt
6. ★ 层3：build --benchmark 30 --test-workspace + extraction_report.py
7. clean_test.py                   → 清理测试产物
8. （循环 4-7 直到满意）
9. build_kb.py --kb <kb>           → 正式全量构建
10. query_kb.py                    → 查询验证
```

### 8.7 实测经验与避坑（来自 iso26262 接入实践）

以下是接入 iso26262 时实际踩到的坑，记录于此避免重复：

**层3 build 的执行方式**：
- ⚠️ **`build_kb.py --benchmark` 不要接管道过滤输出**（如 `| findstr ...`）。实测会卡住 build 进程导致超时（10 分钟跑不完 30 chunk）。原因：findstr 管道的缓冲区阻塞 + Windows cmd 的管道信号传递问题。
- ✅ 正确做法：直接前台跑（`python scripts\build_kb.py --kb <kb> --benchmark 30 --test-workspace`），或用 `run_in_background` 后台跑（输出落日志文件）。要看进度，另开终端查 PG 行数或 tail 日志。
- 30 chunk 的 benchmark 实测约 15-30 分钟（每 chunk 多次 LLM 调用 + 合并 + 写 PG）。
- ⚠️ **必须用 `--sample mixed` 分层抽样**（见 §8.4）。默认 `--sample first` 取前 N 个，常全是同一 content_type（如全是术语定义），结果不代表整体。iso26262 实测：`first` 30 全是 glossary 时 concept 偏高（纯术语天然难归类）；换 `mixed` 覆盖六类后才能看到各类型的真实表现。

**层3 extraction_report 的数据源**（已修复，见 `scripts/extraction_report.py`）：
- LightRAG 1.4.16 的 `vdb_entity.content` 是**纯文本** `"<name>\n<desc>"`，**不是 JSON**。早期版本用 `content::jsonb->>'entity_type'` 解析会报 `类型json的输入语法无效`。
- `entity_type` 只写到 **GraphML** 图文件（节点 `entity_type` 属性），PG 不存。所以类型分布统计必须从 GraphML 读（extraction_report 已改为 PG 读名/描述 + GraphML 读类型）。

**测试隔离与 glossary**：
- `--test-workspace` 会把 kb_name 改成 `<kb>_test`，而 `glossary_path` 按 kb_name 找 glossary.json → 测试时找不到 → glossary 不注入 → 提取质量降级。
- ✅ 已在 `config.py` 的 `glossary_path` 加 `_test` 后缀回退（测试目录无 glossary 时回退到生产目录）。glossary 是领域定义，测试和生产共享同一份是合理的。

**ENTITY_TYPES 调优经验**（concept/英文类型占比高怎么诊断，iso26262 4 轮迭代实测）：
- 层3 若发现某类（如 `concept`/`artifact`/`other`）占比异常，先用 `extraction_report` 的"每类抽样"看这些实体**到底是什么**——大概率是类型归类规则不够细，而非真的垃圾。
- **调优有正反两面，方向错了适得其反**（iso26262 4 轮 mixed 30 实测）：

  | 调优动作 | 英文类型占比 | 效果 |
  |---|---|---|
  | 初版（基础 prompt） | ~22% | 基线 |
  | ❌ 加固负面清单（禁用 artifact/event/data...） | ~37% | **白熊效应，反升** |
  | ⚠️ 仅回退负面清单 | ~40% | 去白熊但不解决根本 |
  | ✅ **强化正面归类规则** | **~5%** | **正确方向** |

- ✅ **正确方法——强化正面归类**（iso26262 concept 从 30% 降到 7%）：
  1. 开头加**归类铁律**："按命中关键词归类，规则是硬性依据，不要用自己的类型体系替代"，明确禁止用英文类型名（但**不复述具体禁用词**，只说"用上面 N 类或 Other"）
  2. 每类的"命中规则"要**具体到关键词**（如安全对象：system/component/element/item/subpart/ECU/sensor/motor/circuit 等具体硬件部件名都归此类）
  3. 对**易误归的实体**用 `★ ... 务必归此类` 显式标注（如"FTA/UML/CRC 务必归分析与评估方法，不要归 method"）
  4. 必要时新增一类覆盖漏网概念（iso26262 新增"安全对象"覆盖 Item/Element/System/Component）
- ⚠️ **避免"白熊效应"**：不要在"不应提取"段长篇列出禁用类型名（如"严禁 concept/method/artifact..."）。实测反而强化 LLM 对这些词的注意力，**英文自创类型不降反升**。正确做法是只说"优先用上面 N 类，不确定归 Other"，**不复述禁用词**。
- ⚠️ **extraction 模型别盲目换 pro**：层2 A/B 实测（同一 chunk），flash 提取 10 个实体全覆盖、0 英文类型；pro 只提 5 个核心实体（漏了 Item/Element 等重要概念）。pro 更保守、覆盖率反而下降，且成本/速度代价大。flash 在 prompt 调好后已够好。
- 💡 **类型标签不完美不影响 RAG 质量**：entity_type 只用于查询时按类型过滤/聚类，不参与向量检索和图谱遍历。实体名+描述+关系+原文这四层核心达标即可（iso26262 实体描述准确、关系丰富、0 垃圾实体）。类型标签是"锦上添花"。

**超大 chunk（>2000 字符）**：
- 标准类文档（ISO/IEC/GB）的表格和长段落会产生少量超大 chunk（iso26262 有 4.4%）。根因是 PDF 表格提取后单元格用单 `\n` 分隔，`preprocess_text` 把它们当软换行合并了。
- 这类 chunk 对 LLM 提取可接受（<6000 字符，远小于 max_tokens），**不必强行切分**（切表格会破坏语义）。`asil_table`/`glossary` 等类型已设为 `no_overlap`（不截断保完整）。

---

## 9. 正则调试技巧（写规则时必看）

**第一步永远是抽样**：在写任何正则前，先打开几个真实 PDF：

```python
import fitz
doc = fitz.open("xxx.pdf")
# 看 TOC
for level, title, page in doc.get_toc()[:20]:
    print(f"{level} | {page} | {title}")
# 看某页原始文本
print(repr(doc[50].get_text()[:500]))   # repr 能看到 \n \t 等隐藏字符
```

**常见坑**：

| 现象 | 原因 | 对策 |
|---|---|---|
| SECTION_REGEX 不匹配真章节 | 标题用了全角空格/制表符 | 正则里用 `\s+` 兼容 |
| 章节提取返回空 | TOC 标题被 NUMBERED_LIST 误杀 | 调 NUMBERED_LIST 或 SECTION |
| 页眉清不掉 | 页眉有变体（页码位置/格式不同） | 抽样多页，补 PAGE_HEADER_PATTERNS |
| 文本里有乱码符号 | PDF 字体编码错乱 | 加进 PDF_ARTIFACT_MAP |
| chunk 内容粘在一起 | 段落分隔不是 `\n\n` | 检查 clean_page_text 输出；若段落间是单 `\n` 软换行，覆盖 `preprocess_text` hook 重建段落边界（见 §5.1，范本 `iso26262.py`） |

**迭代节奏**：先跑 1 个 PDF，看 `chunk_metadata.json` 的输出对不对；调正则；再跑；对了再批量。

---

## 10. 验收清单

接入完成后，逐项确认：

- [ ] **`glossary.json` 已准备**：`knowledge_bases/<kb>/glossary.json` 存在，JSON 合法，`glossary_block` 格式符合 §7.5 规范，缩写术语全覆盖
- [ ] 层1 `dryrun_profile.py` 通过：chunk 数量/大小/content_type 分布合理
- [ ] 层2 `test_extraction.py` 通过：实体类型分布合理，无明显垃圾实体
- [ ] 层3 `extraction_report.py` 通过："Other" 占比 <30%，实体密度 2-15/chunk
- [ ] `FILENAME_REGEX` 能匹配所有预期文件，不匹配的会返回 `None` 被跳过
- [ ] `SECTION_REGEX` + `NUMBERED_LIST_REGEX` 正确区分章节和列表
- [ ] 跳过策略合理（模板化章节被排除，核心章节被保留）
- [ ] 页眉/页脚/artifact 清洗干净（抽样检查 chunk 内容）
- [ ] `content_type` 分类符合预期（影响分块大小和重叠）
- [ ] `ENTITY_TYPES` 覆盖领域核心概念，每类有 3+ 例子
- [ ] `EXTRACTION_SYSTEM_PROMPT` 含双向指引（应提取 + 不应提取）
- [ ] `chunk_id` 全局唯一（多 sub_chunk 时有 `_p0/_p1` 后缀）
- [ ] build 通过，生成的 chunk 数量合理（不是 0，也不是异常多）
- [ ] query 返回的答案专业、可溯源到原文
- [ ] 非 PDF 场景：engine.py 的后缀分发正确路由

---

## 11. 参考文件索引

| 想看什么 | 去哪 |
|---|---|
| Profile 抽象基类完整接口（8 个 hook） | `knowlight/profiles/base.py` |
| 成熟 Profile 范本①：章节式规范文档（AUTOSAR） | `knowlight/profiles/autosar.py` |
| 成熟 Profile 范本②：标准类文档（ISO 26262，含 `preprocess_text`/ASIL 表格） | `knowlight/profiles/iso26262.py` |
| PDF 标准解析管线 | `knowlight/core/parser.py` |
| Chunk 数据类 + 切分函数 | `knowlight/core/chunk.py` |
| 注册和加载机制 | `knowlight/profiles/__init__.py` |
| build/query 主流程 + glossary 加载（`load_glossary`） | `knowlight/core/engine.py` |
| 配置加载和优先级 + glossary 路径 | `knowlight/core/config.py` |
| 知识库配置范例 | `knowledge_bases/autosar_r25_11/config.json`、`knowledge_bases/iso26262/config.json` |
| **glossary.json 范例** | `knowledge_bases/autosar_r25_11/glossary.json`（166 条）、`knowledge_bases/iso26262/glossary.json`（103 条） |
| **测试隔离工具** | `scripts/_testkit.py` |
| **层1 纯解析验证** | `scripts/dryrun_profile.py` |
| **层2 单样本提取** | `scripts/test_extraction.py` |
| **层3 质量报告** | `scripts/extraction_report.py` |
| **测试产物清理** | `scripts/clean_test.py` |

> **选范本**：领域文档是「章节式规范」（如 AUTOSAR SWS、厂商技术手册）→ 看 autosar.py；
> 是「标准类文档」（如 ISO/IEC/GB 标准、术语表密集、表格多）→ 看 iso26262.py。
