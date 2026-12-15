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

__all__ = [
    "OperationRegistry",
    "OperationSpec",
    "REGISTRY",
    "operation",
]
