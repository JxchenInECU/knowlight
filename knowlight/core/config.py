"""全局配置 —— 领域无关。

设计原则：
- 这里只放跨知识库共享的配置（路径、PG 连接、嵌入模型、LightRAG 参数）
- 具体领域的配置（实体类型、prompt 等）在 profiles/<name>.py
- 每个知识库的运行参数（模型/检索/top_k）在 knowledge_bases/<kb>/config.json
- 不含任何 AUTOSAR / ISO26262 等领域硬编码

加载优先级（高 → 低）：
    命令行参数 > 环境变量 > 知识库 config.json > 全局 .env > 本文件默认值
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


# ====================================================================
# .env 加载（本地开发用）—— 必须在读取任何 os.getenv 之前完成
# ====================================================================

# BASE_DIR = 项目根目录。knowlight/core/config.py → knowlight/core/ → knowlight/ → 项目根
BASE_DIR = Path(__file__).resolve().parent.parent.parent


def _load_dotenv() -> None:
    """从项目根的 .env 加载环境变量（本地开发用）。

    - Python 标准库不会自动读 .env；Docker 部署靠 compose 注入，
      本地原生 Python 则靠这个函数把 .env 注入 os.environ。
    - 用 override=False：进程已显式 set 的环境变量（命令行/CI/容器）优先，
      .env 只填空白，符合"加载优先级"约定。
    - python-dotenv 未安装时静默跳过（Docker 镜像可能精简依赖）。
    - 任何入口只要 import 本模块就自动生效，无需各脚本重复调用。
    """
    env_path = BASE_DIR / ".env"
    if not env_path.exists():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(env_path, override=False)


_load_dotenv()
# 知识库根目录（每个知识库一个子目录）
KNOWLEDGE_BASES_DIR = Path(os.getenv("KNOWLEDGE_BASES_DIR", str(BASE_DIR / "knowledge_bases")))
# 嵌入模型路径（约 4.3GB，通常软引用或 volume 挂载）
EMBEDDING_MODEL_NAME = os.getenv(
    "EMBEDDING_MODEL_NAME",
    str(BASE_DIR / "models" / "bge-m3" / "BAAI" / "bge-m3"),
)
EMBEDDING_MODEL_SHORT_NAME = os.getenv("EMBEDDING_MODEL_SHORT_NAME", "bge-m3")


# ====================================================================
# 嵌入模型参数（BGE-M3 固有，所有知识库共享）
# ====================================================================

EMBEDDING_DIM = 1024
EMBEDDING_MAX_TOKENS = 8192

# 向量表后缀（与 LightRAG _generate_collection_suffix() 逻辑一致）
_safe = re.sub(r"[^a-zA-Z0-9_]", "_", EMBEDDING_MODEL_SHORT_NAME.lower())
EMBEDDING_VDB_SUFFIX = f"{_safe}_{EMBEDDING_DIM}d"
del _safe


# ====================================================================
# PostgreSQL 连接（所有知识库共享同一个 PG 实例，用 workspace 字段隔离）
# ====================================================================

def get_pg_config() -> dict:
    """获取 PG 连接参数。从环境变量读取，容器/本地通用。"""
    return {
        "host": os.getenv("POSTGRES_HOST", "localhost"),
        "port": int(os.getenv("POSTGRES_PORT", "5432")),
        "user": os.getenv("POSTGRES_USER", "graphrag"),
        "password": os.getenv("POSTGRES_PASSWORD", "graphrag123"),
        "database": os.getenv("POSTGRES_DATABASE", "graphrag"),
    }


# LightRAG 的 PG 后端（PGKVStorage/PGVectorStorage 等）直接读 os.environ，
# 不经过本模块的 get_pg_config()。所以这里在模块加载时把默认值注入环境变量，
# 确保所有入口（query/build/api）都不缺这些变量。用 setdefault 不覆盖用户已设的值。
for _pg_var, _pg_default in [
    ("POSTGRES_HOST", "localhost"),
    ("POSTGRES_PORT", "5432"),
    ("POSTGRES_USER", "graphrag"),
    ("POSTGRES_PASSWORD", "graphrag123"),
    ("POSTGRES_DATABASE", "graphrag"),
]:
    os.environ.setdefault(_pg_var, _pg_default)
del _pg_var, _pg_default


def get_pg_dsn() -> str:
    """获取 asyncpg / SQLAlchemy 风格的连接 DSN。"""
    c = get_pg_config()
    return (
        f"postgresql://{c['user']}:{c['password']}"
        f"@{c['host']}:{c['port']}/{c['database']}"
    )


# ====================================================================
# LLM API 配置（所有知识库共享同一个 API，各库可用不同模型名）
# ====================================================================

def get_llm_api_config() -> dict:
    """获取 LLM API 配置。"""
    return {
        "api_key": os.getenv("DEEPSEEK_API_KEY", ""),
        "base_url": os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
    }


# ====================================================================
# 知识库配置（knowledge_bases/<kb>/config.json）
# ====================================================================

@dataclass
class KBConfig:
    """单个知识库的运行配置。

    从 knowledge_bases/<kb_name>/config.json 加载。
    控制该知识库用哪个 profile、什么模型、检索参数等。
    """
    # 标识
    kb_name: str = ""                      # 知识库目录名，如 "autosar_r25_11"
    profile: str = ""                      # profile 名，如 "autosar"
    workspace: str = ""                    # PG 表隔离键
    version: str = ""                      # 数据版本号（如 "R25-11"）
    doc_dir_env: str = "DOC_DIR"           # PDF 源目录的环境变量名

    # 模型绑定
    models: dict = field(default_factory=lambda: {
        "extraction": {"model": "deepseek-v4-flash", "temperature": 0.1, "max_tokens": 6144},
        "answer_flash": {"model": "deepseek-v4-flash", "temperature": 0.3, "max_tokens": 8192},
        "answer_pro": {"model": "deepseek-v4-pro", "temperature": 0.3, "max_tokens": 8192},
    })

    # 检索参数
    retrieval: dict = field(default_factory=lambda: {
        "top_k": 20,
        "mode": "hybrid",
        "rerank": False,
        "cosine_threshold": 0.2,
    })

    # 回答生成参数
    answer: dict = field(default_factory=lambda: {
        "max_tokens": 4096,
        "temperature": 0.3,
        "system_prompt": "",               # 留空则用 profile.answer_system_prompt
    })

    # 模型选择策略
    model_selection: dict = field(default_factory=lambda: {
        "default": "auto",                 # auto | flash | pro
    })

    @property
    def agentic_enabled(self) -> bool:
        """是否启用 Agentic 多轮检索。"""
        return self.retrieval.get("agentic", {}).get("enabled", False)

    @property
    def agentic_max_rounds(self) -> int:
        """Agentic 最大补充检索轮数。"""
        return self.retrieval.get("agentic", {}).get("max_rounds", 3)

    @property
    def doc_dir(self) -> Path:
        """PDF 源目录。从 doc_dir_env 指定的环境变量读取。"""
        return Path(os.getenv(self.doc_dir_env, str(KNOWLEDGE_BASES_DIR / self.kb_name / "pdfs")))

    @property
    def storage_dir(self) -> Path:
        """该知识库的 rag_storage 目录。"""
        return KNOWLEDGE_BASES_DIR / self.kb_name / "rag_storage"

    @property
    def glossary_path(self) -> Path:
        """术语表路径（必选，见 NEW-DOMAIN-GUIDE.md §7.5）。

        glossary 是领域定义（与生产/测试数据无关），测试 workspace 共享生产 glossary。
        kb_name 带 _test 后缀时（测试隔离），若测试目录无 glossary.json，回退到生产目录。
        """
        primary = KNOWLEDGE_BASES_DIR / self.kb_name / "glossary.json"
        if primary.exists():
            return primary
        # 测试 workspace 回退：iso26262_test → iso26262
        if self.kb_name.endswith("_test"):
            prod = KNOWLEDGE_BASES_DIR / self.kb_name[:-len("_test")] / "glossary.json"
            if prod.exists():
                return prod
        return primary

    @property
    def config_path(self) -> Path:
        """该知识库的 config.json 路径。"""
        return KNOWLEDGE_BASES_DIR / self.kb_name / "config.json"


def load_kb_config(kb_name: str) -> KBConfig:
    """加载指定知识库的配置。

    Args:
        kb_name: 知识库目录名，如 "autosar_r25_11"

    Returns:
        KBConfig 实例

    Raises:
        FileNotFoundError: 知识库目录或 config.json 不存在
    """
    config_path = KNOWLEDGE_BASES_DIR / kb_name / "config.json"
    if not config_path.exists():
        raise FileNotFoundError(
            f"知识库 '{kb_name}' 不存在：{config_path} 未找到。"
            f"\n可用知识库: {list_knowledge_bases()}"
        )

    with open(config_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    return KBConfig(
        kb_name=kb_name,
        profile=data.get("profile", ""),
        workspace=data.get("workspace", kb_name),
        version=data.get("version", ""),
        doc_dir_env=data.get("doc_dir_env", "DOC_DIR"),
        models=data.get("models", KBConfig().models),
        retrieval=data.get("retrieval", KBConfig().retrieval),
        answer=data.get("answer", KBConfig().answer),
        model_selection=data.get("model_selection", KBConfig().model_selection),
    )


def list_knowledge_bases() -> list[str]:
    """列出所有可用知识库（扫描 knowledge_bases/ 下的 config.json）。

    注意：返回所有有 config.json 的目录，不校验 profile 是否已注册。
    要区分"可用"vs"占位"，用 list_knowledge_bases_with_status()。
    """
    if not KNOWLEDGE_BASES_DIR.exists():
        return []
    result = []
    for d in sorted(KNOWLEDGE_BASES_DIR.iterdir()):
        if d.is_dir() and (d / "config.json").exists():
            result.append(d.name)
    return result


def list_knowledge_bases_with_status() -> list[dict]:
    """列出知识库及其可用性状态（用于展示，区分"可用"vs"占位未启用"）。

    profile 校验延迟 import，避免 config ↔ profiles 循环依赖。

    Returns:
        [{"name": str, "profile": str, "workspace": str, "available": bool, "reason": str}, ...]
        available=False 时 reason 说明原因（如"profile 未注册"）
    """
    # 延迟 import：profiles/__init__.py import 了 config.KBConfig，
    # 这里不能再顶部 import profiles，否则循环依赖
    from ..profiles import REGISTRY

    result = []
    for kb_name in list_knowledge_bases():
        entry = {"name": kb_name, "profile": "", "workspace": kb_name,
                 "available": True, "reason": ""}
        try:
            cfg = load_kb_config(kb_name)
            entry["profile"] = cfg.profile
            entry["workspace"] = cfg.workspace
            if cfg.profile not in REGISTRY:
                entry["available"] = False
                entry["reason"] = f"profile '{cfg.profile}' 未注册（需在 profiles/__init__.py 添加）"
        except Exception as e:
            entry["available"] = False
            entry["reason"] = f"config 加载失败: {e}"
        result.append(entry)
    return result


def resolve_model_alias(kb_config: KBConfig, choice: str) -> str:
    """把模型档位（flash/pro）解析成实际模型名。

    Args:
        kb_config: 知识库配置
        choice: "flash" | "pro" | "extraction"

    Returns:
        实际模型名，如 "deepseek-v4-flash"
    """
    key = f"answer_{choice}" if choice in ("flash", "pro") else choice
    return kb_config.models.get(key, {}).get("model", "deepseek-v4-flash")
