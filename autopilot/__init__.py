# -*- coding: utf-8 -*-
"""L2 独立高层自动化与运营守护顶层包（`autopilot`）。

架构约束（L2）：
  - 统一收容 Standing Orders 自动驾驶（`autopilot.orders`）、红点门禁（`autopilot.reddots`）、
    等待循环（`autopilot.turnloop`）与战术运营模块；
  - 可消费 `engine_abi`（L0）与 `game_model`（L1），严禁依赖 `mcp_server`（L3）；
  - 向后兼容全部既有 `import autopilot as AP` 调用及测试属性赋值（如 `AP.STATE_PATH = ...`）。
"""
from __future__ import annotations

import os
import sys
import types

_CALLING_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "calling")
if _CALLING_DIR not in sys.path:
    sys.path.insert(0, _CALLING_DIR)

from .orders import engine as _so  # noqa: E402

_SUBPKGS = frozenset({"reddots", "orders", "turnloop", "standing_orders", "ticks", "presets", "micro", "housekeep"})


class _AutopilotPackage(types.ModuleType):
    """包级透传代理：原地升级包实例，保留全部子包属性且不产生阴影缓存分裂。"""

    def __getattr__(self, name: str):
        if hasattr(_so, name):
            return getattr(_so, name)
        raise AttributeError(f"module 'autopilot' has no attribute {name!r}")

    def __setattr__(self, name: str, value) -> None:
        if name.startswith("__") or name in _SUBPKGS:
            super().__setattr__(name, value)
            return
        setattr(_so, name, value)

    def __delattr__(self, name: str) -> None:
        if hasattr(_so, name) and name not in _SUBPKGS and not name.startswith("__"):
            delattr(_so, name)
        if name in self.__dict__:
            super().__delattr__(name)

    def __dir__(self):
        return sorted(set(super().__dir__()) | set(dir(_so)))


_self = sys.modules[__name__]
_self.standing_orders = _so  # type: ignore[attr-defined]
_self.__class__ = _AutopilotPackage

# 主动向 L1 注册槽登记本包，保证 L1 -> L2 零逆向导入
import autopilot_hooks as _ap_hooks  # noqa: E402
_ap_hooks.register_autopilot_provider(_self)
