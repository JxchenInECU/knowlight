"""测试隔离工具 —— 仅供 scripts/ 层的验证脚本使用。

核心原则：
- 生产环境（engine.py 正常 build/query、API server）永不 import 本模块
- 所有测试产物（PG 数据 / 文件）落到 <kb>_test 隔离空间
- 生产 workspace（autosar_r25_11 等）任何测试脚本都不写

测试隔离边界 = <kb>_test workspace + knowledge_bases/<kb>_test/ 目录
清理：scripts/clean_test.py 一键删除
"""
from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

# 确保能 import knowlight 包（与其它 scripts 同款 bootstrap）
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from knowlight.core.config import KBConfig, load_kb_config, KNOWLEDGE_BASES_DIR


# ====================================================================
# 测试 workspace 命名约定
# ====================================================================

TEST_SUFFIX = "_test"


def test_workspace_name(kb_name: str) -> str:
    """生产 kb_name → 测试 workspace 名。

    autosar_r25_11 → autosar_r25_11_test
    """
    if kb_name.endswith(TEST_SUFFIX):
        return kb_name  # 已经是测试名，幂等
    return f"{kb_name}{TEST_SUFFIX}"


def is_test_workspace(workspace: str) -> bool:
    """判断 workspace 是否为测试空间。"""
    return workspace.endswith(TEST_SUFFIX)


def assert_test_workspace(workspace: str) -> None:
    """安全护栏：确认 workspace 是测试空间，否则拒绝执行。

    所有写测试数据的操作前必须调用此函数，防止误写生产。
    """
    if not is_test_workspace(workspace):
        raise ValueError(
            f"安全检查失败：'{workspace}' 不是测试 workspace。"
            f"测试 workspace 必须以 '{TEST_SUFFIX}' 结尾。"
            f"\n如果你确实想操作生产数据，请直接使用 build_kb.py（不加 --test-workspace），"
            f"不要走测试脚本路径。"
        )


# ====================================================================
# 测试 KBConfig 构造
# ====================================================================

def make_test_kb_config(kb_name: str) -> KBConfig:
    """从生产 config 派生测试 KBConfig。

    改动两个字段：
    - kb_name   → <kb_name>_test
      （这会让 storage_dir 自动指向 knowledge_bases/<kb_name>_test/rag_storage/）
    - workspace → <kb_name>_test
      （这会让 Engine 写 PG 时隔离到测试 workspace）

    保持不变：
    - profile / version / doc_dir_env / models / retrieval / answer
      （测试用同样的领域规则和模型配置，只隔离数据落点）
    - doc_dir（property 从 doc_dir_env 读环境变量，不受 kb_name 影响）
      → 仍指向生产 PDF 目录（只读，不污染）

    Returns:
        测试用 KBConfig（kb_name 和 workspace 都带 _test 后缀）
    """
    if kb_name.endswith(TEST_SUFFIX):
        raise ValueError(
            f"'{kb_name}' 已经是测试 KB 名。请传入生产 KB 名（不带 {TEST_SUFFIX} 后缀）。"
        )

    prod = load_kb_config(kb_name)
    test_name = test_workspace_name(kb_name)

    return dataclasses.replace(
        prod,
        kb_name=test_name,
        workspace=test_name,
    )


def test_kb_dir(kb_name: str) -> Path:
    """测试 KB 的根目录：knowledge_bases/<kb_name>_test/"""
    return KNOWLEDGE_BASES_DIR / test_workspace_name(kb_name)


def test_storage_dir(kb_name: str) -> Path:
    """测试 KB 的 rag_storage 目录。"""
    return test_kb_dir(kb_name) / "rag_storage"


# ====================================================================
# 统一的脚本启动横幅（所有测试脚本共用，明确当前 workspace）
# ====================================================================

def print_test_banner(kb_name: str, script_name: str) -> KBConfig:
    """打印测试启动横幅，返回测试 KBConfig。

    所有测试脚本入口处调用，确保用户清晰看到：
    - 当前操作的是测试空间（不是生产）
    - 生产数据不会受影响
    """
    test_cfg = make_test_kb_config(kb_name)
    print("=" * 70)
    print(f"[测试模式] {script_name}")
    print("=" * 70)
    print(f"  生产 KB:        {kb_name}")
    print(f"  测试 workspace: {test_cfg.workspace}")
    print(f"  测试目录:       {test_kb_dir(kb_name)}")
    print(f"  PDF 源（只读）: {kb_name} 的 doc_dir")
    print(f"  生产数据:       {kb_name}（不受影响 ✅）")
    print("=" * 70)
    return test_cfg


# ====================================================================
# PDF 扫描工具（scripts 层共享，避免 list_pdfs 在多处重复定义）
# ====================================================================

def list_pdfs(doc_dir, profile) -> list:
    """列出 doc_dir 下所有匹配 profile 文件名规则的 PDF。

    用 profile.parse_filename 判断匹配（与 parse_pdf 的入口一致）。
    """
    doc_dir = Path(doc_dir)
    if not doc_dir.exists():
        return []
    return [f for f in sorted(doc_dir.rglob("*.pdf"))
            if profile.parse_filename(f, "test") is not None]


def list_unmatched_pdfs(doc_dir, profile) -> list:
    """列出 doc_dir 下不匹配 profile 的 PDF（FILENAME_REGEX 漏判检查）。"""
    doc_dir = Path(doc_dir)
    if not doc_dir.exists():
        return []
    return [f for f in sorted(doc_dir.rglob("*.pdf"))
            if profile.parse_filename(f, "test") is None]
