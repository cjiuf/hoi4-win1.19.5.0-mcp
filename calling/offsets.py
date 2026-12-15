# -*- coding: utf-8 -*-
"""HOI4 Windows x64 PE 偏移兼容入口（单一真源位于 `offsets_win.py` + `engine_abi/`）。

通过动态模块代理直接透传 `offsets_win` 全部公开常量，既支持 `from offsets import X`
与 `O.X`，又保证运行期动态刷新 `offsets_win` 时零状态分裂，并过滤 `__future__.annotations`。
"""
import __future__ as _future
import os as _os
import sys as _sys
import types as _types

_HERE = _os.path.dirname(_os.path.abspath(__file__))
if _HERE not in _sys.path:
    _sys.path.insert(0, _HERE)

import offsets_win as _ow  # noqa: E402


def _public_names():
    return sorted(
        k for k, v in vars(_ow).items()
        if not k.startswith("_") and not isinstance(v, _future._Feature)
    )


__all__ = _public_names()


class _OffsetsProxy(_types.ModuleType):
    """将属性读取与写入实时转发至单一真源 `offsets_win`，消灭静态拷贝分裂。"""

    def __getattr__(self, name):
        if not name.startswith("_") and hasattr(_ow, name):
            val = getattr(_ow, name)
            if not isinstance(val, _future._Feature):
                return val
        raise AttributeError(f"module 'offsets' has no attribute {name!r}")

    def __setattr__(self, name, value):
        if name.startswith("_") or name == "__all__":
            super().__setattr__(name, value)
            return
        setattr(_ow, name, value)

    def __dir__(self):
        return sorted(set(super().__dir__()) | set(_public_names()))


_sys.modules[__name__].__class__ = _OffsetsProxy
