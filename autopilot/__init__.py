# -*- coding: utf-8 -*-
"""L2 独立高层自动化与运营守护顶层包（`autopilot`）。

架构约束（L2）：
  - 统一收容 Standing Orders 自动驾驶（`standing_orders` / 后续细拆子模块）、
    红点门禁（`autopilot.reddots`）、微操与运营管家；
  - 可消费 `engine_abi`（L0）与 `game_model`（L1），严禁依赖 `mcp_server`（L3）；
  - 向后兼容全部既有 `import autopilot as AP` 调用及测试属性赋值（如 `AP.STATE_PATH = ...`）。
"""
from __future__ import annotations

import sys
import types

from . import standing_orders as _so


class _AutopilotPackage(types.ModuleType):
    """包级透传代理：既保留子包加载能力（`__path__`），又向后兼容旧单文件模块属性读写。"""

    def __getattr__(self, name: str):
        if hasattr(_so, name):
            return getattr(_so, name)
        raise AttributeError(f"module 'autopilot' has no attribute {name!r}")

    def __setattr__(self, name: str, value) -> None:
        if name.startswith("__") or name in ("reddots", "standing_orders", "ticks", "presets", "micro", "housekeep"):
            super().__setattr__(name, value)
            return
        setattr(_so, name, value)
        super().__setattr__(name, value)

    def __dir__(self):
        return sorted(set(super().__dir__()) | set(dir(_so)))


_self = sys.modules[__name__]
_proxy = _AutopilotPackage(__name__, __doc__)
_proxy.__file__ = __file__
_proxy.__path__ = __path__  # type: ignore[name-defined]
_proxy.__package__ = __package__
_proxy.__spec__ = __spec__
_proxy.standing_orders = _so
sys.modules[__name__] = _proxy
