# -*- coding: utf-8 -*-
"""门面透传辅助：让 armyops_sub 子模块自动透传测试在 armyops_win 上的 monkey-patch。"""
from __future__ import annotations

import sys
from typing import Any


def aw_hook(name: str, default: Any) -> Any:
    """优先从已加载的 armyops_win 门面模块读取符号，未命中则返回默认实现。"""
    mod = sys.modules.get("armyops_win") or sys.modules.get("calling.armyops_win")
    return getattr(mod, name, default) if mod is not None else default
