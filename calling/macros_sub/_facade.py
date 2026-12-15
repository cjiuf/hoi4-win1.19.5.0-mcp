# -*- coding: utf-8 -*-
"""门面透传辅助：让 macros_sub 子模块自动透传测试在 macros 上的 monkey-patch。"""
from __future__ import annotations

import sys
from typing import Any


def mc_hook(name: str, default: Any) -> Any:
    """优先从已加载的 macros 门面模块读取符号，未命中则返回默认实现。"""
    for mod_name in ("macros", "calling.macros"):
        mod = sys.modules.get(mod_name)
        val = getattr(mod, name, default) if mod is not None else default
        if val is not default:
            return val
    return default
