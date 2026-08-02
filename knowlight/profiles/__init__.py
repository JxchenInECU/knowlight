"""profiles — 知识库领域定义。

每个 .py 文件定义一个领域的 Profile（解析规则 + 实体类型 + prompt）。
core 层通过 load_profile(name) 获取，不直接 import 具体实现。

添加新领域：
    1. 新建 profiles/<name>.py，定义 PROFILE = Profile(...)
    2. 在 REGISTRY 注册
    3. 创建 knowledge_bases/<kb_name>/config.json 指向该 profile
"""
from __future__ import annotations

import importlib
from typing import Dict

from .base import Profile


# profile 名 → 模块路径 的注册表
# 新增领域只需在这里加一行
REGISTRY: Dict[str, str] = {
    "autosar": "knowlight.profiles.autosar",
    "iso26262": "knowlight.profiles.iso26262",
}

# 缓存已加载的 Profile 实例（Profile 是不可变数据，安全复用）
_cache: Dict[str, Profile] = {}


def load_profile(name: str) -> Profile:
    """按名字加载 Profile。

    Args:
        name: profile 名，如 "autosar"（对应 profiles/autosar.py）

    Returns:
        Profile 实例（缓存复用）

    Raises:
        KeyError: name 未在 REGISTRY 注册
        AttributeError: 模块未定义 PROFILE 变量
    """
    if name in _cache:
        return _cache[name]

    if name not in REGISTRY:
        raise KeyError(
            f"Unknown profile '{name}'. Registered: {list(REGISTRY)}. "
            f"To add a new domain, create profiles/{name}.py and register it."
        )

    module = importlib.import_module(REGISTRY[name])
    profile = getattr(module, "PROFILE")
    if not isinstance(profile, Profile):
        raise TypeError(
            f"Module {REGISTRY[name]} must define PROFILE as a Profile instance, "
            f"got {type(profile)}"
        )

    _cache[name] = profile
    return profile


def list_profiles() -> list[str]:
    """列出所有已注册的 profile 名。"""
    return list(REGISTRY)
