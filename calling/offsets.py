# -*- coding: utf-8 -*-
"""HOI4 Windows x64 PE 偏移兼容入口（单一真源位于 `offsets_win.py` + `engine_abi/`）。

精简自原 1,765 行手工转发清单：直接动态导出 `offsets_win` 全部公开符号，
零 `import *` 污染，确保 `pyflakes`、静态检查与既有 `from offsets import ...` 100% 兼容。
"""
from __future__ import annotations

import offsets_win as _ow

__all__ = sorted(k for k in vars(_ow) if not k.startswith("_"))

# 将 offsets_win 公开符号同步绑定到本模块命名空间，兼顾 `from offsets import X` 与 `O.X`
for _sym in __all__:
    globals()[_sym] = getattr(_ow, _sym)
del _sym


def __getattr__(name: str):
    if not name.startswith("_") and hasattr(_ow, name):
        val = getattr(_ow, name)
        globals()[name] = val
        return val
    raise AttributeError(f"module 'offsets' has no attribute {name!r}")
