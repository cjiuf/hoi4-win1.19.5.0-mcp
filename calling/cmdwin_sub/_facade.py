# -*- coding: utf-8 -*-
"""门面透传辅助：让 cmdwin_sub 子模块自动透传测试在 cmdwin 上的 monkey-patch。"""
from __future__ import annotations

import sys
from typing import Any


def cw_hook(name: str, default: Any) -> Any:
    """优先从已加载的 cmdwin 门面模块读取符号，未命中则回退默认实现。"""
    for mod_name in ("cmdwin", "calling.cmdwin"):
        mod = sys.modules.get(mod_name)
        val = getattr(mod, name, default) if mod is not None else default
        if val is not default:
            return val
    return default
