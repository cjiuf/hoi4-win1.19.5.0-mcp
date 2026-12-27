# -*- coding: utf-8 -*-
"""L1 纯净 HOI4 游戏状态与合规发令 SDK（`game_model`）。

严格分层约束（L1）：
  - 仅可依赖 `engine_abi`（L0）及标准库；
  - 严禁依赖 `autopilot`（L2）或 `mcp_server`（L3）；
  - 通过 `_registry.operation` 提供 Compact / Full 双模式与未来扩展功能的单一注册真源。
"""
from __future__ import annotations

from ._registry import (
    OperationRegistry,
    OperationSpec,
    REGISTRY,
    operation,
)

_OPERATIONS_LOADED = False


def ensure_operations_loaded() -> OperationRegistry:
    """惰性加载全部 L1 `@operation` 声明并返回全局单源 `REGISTRY`。"""
    global _OPERATIONS_LOADED
    if not _OPERATIONS_LOADED:
        from . import registry_bindings as _rb  # noqa: F401
        from . import registry_bindings_wave3 as _rb3  # noqa: F401
        from . import registry_bindings_wave4 as _rb4  # noqa: F401
        _OPERATIONS_LOADED = bool(_rb) and bool(_rb3) and bool(_rb4)
    return REGISTRY


__all__ = [
    "OperationRegistry",
    "OperationSpec",
    "REGISTRY",
    "ensure_operations_loaded",
    "operation",
]
