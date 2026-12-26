# -*- coding: utf-8 -*-
"""C-L1 依赖倒置服务注册槽：解耦 `calling/domains/`（C-L1）对 C-L2 高层编排服务的反向导入。

设计模式与 `calling/autopilot_hooks.py` 一致：
  - C-L2 总装壳（`calling/game.py`）与各 C-L2 服务在加载时向本注册槽登记提供者或惰性加载器；
  - C-L1 领域 Mixin（`calling/domains/`）仅消费本模块的 `require_service(name)`，
    零反向 import `macros` / `movemicro` / `paradrop_sm` / `staff_supply`；
  - 若单元测试已通过 `sys.modules` 注入替身或调用 `register_service()`，优先命中测试替身。
"""
from __future__ import annotations

import sys
from typing import Any, Callable, Dict, Optional

_SERVICES: Dict[str, Any] = {}
_LOADERS: Dict[str, Callable[[], Any]] = {}


def register_service(name: str, provider: Any) -> None:
    """显式注册 C-L2 服务实例/模块（可用于运行期装配或单测依赖注入）。"""
    _SERVICES[name] = provider


def register_loader(name: str, loader: Callable[[], Any]) -> None:
    """由 C-L2 总装壳注册惰性加载回调，保持冷启动零额外开销。"""
    _LOADERS[name] = loader


def unregister_service(name: str) -> None:
    """注销已注册服务实例（保留惰性加载器，便于单元测试清理）。"""
    _SERVICES.pop(name, None)


def get_service(name: str) -> Optional[Any]:
    """按优先级解析 C-L2 服务：显式注册实例 > sys.modules 已加载/测试替身（含 calling.*）> 惰性加载器。"""
    if name in _SERVICES and _SERVICES[name] is not None:
        return _SERVICES[name]
    existing = sys.modules.get(name) or sys.modules.get(f"calling.{name}")
    if existing is not None:
        return existing
    loader = _LOADERS.get(name)
    if loader is not None:
        return loader()
    return None


def require_service(name: str) -> Any:
    """解析必选 C-L2 服务；尚未注册时抛出清晰 RuntimeError。"""
    svc = get_service(name)
    if svc is None:
        raise RuntimeError(
            f"C-L2 service {name!r} is not registered; import calling/game.py or call register_service()"
        )
    return svc
