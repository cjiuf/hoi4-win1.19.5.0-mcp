# -*- coding: utf-8 -*-
"""`calling` 包统一兼容入口（零 `sys.path` 变异，消除双命名空间模块分裂）。

当外部以规范包名 `import calling.xxx` 导入时，内部历史代码仍可能使用顶层裸导入
（如 `import offsets_win`、`from cmdwin_sub import ...`）。本入口在 `sys.meta_path`
末尾挂载轻量只读别名查找器（优先级低于全部标准库与 `sys.path` 已有包）：
  - 绝不修改 `sys.path`（遵守架构守卫零 `sys.path` 变异红线）；
  - 绝不劫持任何 Python 标准库模块（如 `profile`）；
  - 将命中的裸模块名与 `calling.<name>` 指向同一 `sys.modules` 对象，根除双实例状态分裂。
"""
from __future__ import annotations

import importlib
import importlib.abc
import importlib.machinery
import importlib.util
import os
import sys
from typing import Optional, Sequence

_CALLING_DIR = os.path.dirname(os.path.abspath(__file__))
_STDLIB_NAMES = frozenset(getattr(sys, "stdlib_module_names", ()))


def _has_local_entry(top: str) -> bool:
    if not top or top == "calling" or top in _STDLIB_NAMES:
        return False
    if os.path.isfile(os.path.join(_CALLING_DIR, f"{top}.py")):
        return True
    pkg_dir = os.path.join(_CALLING_DIR, top)
    return os.path.isdir(pkg_dir) and os.path.isfile(os.path.join(pkg_dir, "__init__.py"))


class _AliasLoader(importlib.abc.Loader):
    """将顶层裸名代理至规范 `calling.<fullname>` 模块对象，保持单例语义。"""

    def __init__(self, target_name: str) -> None:
        self._target_name = target_name

    def create_module(self, spec: importlib.machinery.ModuleSpec):
        mod = importlib.import_module(self._target_name)
        sys.modules[spec.name] = mod
        return mod

    def exec_module(self, module) -> None:
        return None


class _CallingAliasFinder(importlib.abc.MetaPathFinder):
    """低优先级回退查找器：在 `calling/` 未加入 `sys.path` 时无缝解析包内裸导入。"""

    def __init__(self) -> None:
        self._active: set[str] = set()

    def find_spec(
        self,
        fullname: str,
        path: Optional[Sequence[str]],
        target=None,
    ) -> Optional[importlib.machinery.ModuleSpec]:
        if fullname.startswith("calling.") or fullname == "calling" or fullname in self._active:
            return None
        top = fullname.split(".", 1)[0]
        if not _has_local_entry(top):
            return None
        qualified = f"calling.{fullname}"
        self._active.add(fullname)
        try:
            real_spec = importlib.util.find_spec(qualified)
        finally:
            self._active.discard(fullname)
        if real_spec is None:
            return None
        is_pkg = real_spec.submodule_search_locations is not None
        spec = importlib.machinery.ModuleSpec(fullname, _AliasLoader(qualified), is_package=is_pkg)
        if is_pkg:
            spec.submodule_search_locations = list(real_spec.submodule_search_locations)
        return spec


def _install_alias_finder() -> None:
    if not any(isinstance(f, _CallingAliasFinder) for f in sys.meta_path):
        sys.meta_path.append(_CallingAliasFinder())


_install_alias_finder()
