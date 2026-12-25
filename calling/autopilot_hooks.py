# -*- coding: utf-8 -*-
"""L1 Autopilot 依赖倒置注册槽（供 L2 `autopilot` 主动注册，消除 L1 -> L2 逆向导入）。"""
from __future__ import annotations

import sys
from typing import Any

# 确保 `import autopilot_hooks` 与 `from calling import autopilot_hooks` 共享同一模块对象，
# 避免 L1 依赖倒置注册槽因双模块实例导致状态分裂。
_SELF_MOD = sys.modules[__name__]
sys.modules.setdefault("autopilot_hooks", _SELF_MOD)
sys.modules.setdefault("calling.autopilot_hooks", _SELF_MOD)

_AUTOPILOT_PROVIDER: Any = None


def register_autopilot_provider(provider: Any) -> None:
    """由上层 `autopilot` 包在加载时注册自身，保持严格单向分层。"""
    global _AUTOPILOT_PROVIDER
    _AUTOPILOT_PROVIDER = provider


def get_autopilot_provider() -> Any:
    """获取当前已注册的 `autopilot` 提供者；若尚未加载则返回 None。"""
    return _AUTOPILOT_PROVIDER


def require_autopilot_provider() -> Any:
    """获取已注册的 `autopilot` 提供者；若未注册则抛出明确提示异常。"""
    if _AUTOPILOT_PROVIDER is None:
        raise RuntimeError(
            "Standing Orders 引擎尚未注册：请先导入 `autopilot` 包后再通过 Game 门面调用"
        )
    return _AUTOPILOT_PROVIDER
