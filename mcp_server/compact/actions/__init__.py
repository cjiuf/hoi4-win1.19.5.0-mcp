# -*- coding: utf-8 -*-
"""Plan DSL 动作处理器注册表（按领域拆分，彻底取代 711 行巨型 _dispatch_action）。"""
from __future__ import annotations

from ..specs import _normalize_action_args

ACTION_HANDLERS = {}


def register_action(name):
    """装饰器：将 Plan DSL 动作处理器注册到全局动作表。"""
    def _wrap(fn):
        ACTION_HANDLERS[name] = fn
        return fn
    return _wrap


def resolve_og_ptr(g, og_raw, tag):
    """将 orders_group 参数（指针/名称/索引）解析为整数指针，失败返回错误字典。"""
    if hasattr(g, "_resolve_orders_group"):
        og_ptr, og_err, og_cands = g._resolve_orders_group(og_raw, tag=tag)
        if not og_ptr:
            out_e = {"ok": False, "blocked_by": "invalid_orders_group", "error": og_err}
            if og_cands:
                out_e["available_order_groups"] = og_cands[:20]
            return None, out_e
        return og_ptr, None
    og_ptr = int(og_raw, 16) if isinstance(og_raw, str) and og_raw.lower().startswith("0x") else int(og_raw)
    return og_ptr, None


def parse_ptr_list(divs_raw):
    """将可选师指针列表（十六进制字符串或整数）转为整数列表。"""
    if not divs_raw:
        return None
    return [
        int(x, 16) if isinstance(x, str) and x.lower().startswith("0x") else int(x)
        for x in divs_raw
    ]


def _dispatch_l1_registry(reg, g, op, args, tag, *, capabilities=None):
    """通过 L1 `game_model.REGISTRY` 分发动作，并自动为写命令绑定默认 cmdwin 通道。"""
    spec = reg.action_spec(op)
    args_with_tag = dict(args)
    if tag and not args_with_tag.get("tag"):
        args_with_tag["tag"] = tag
    backend = None
    if spec is not None and spec.write:
        import cmdwin
        backend = cmdwin
    return reg.dispatch_action(g, op, args_with_tag, capabilities=capabilities, backend=backend)


def dispatch_action(g, op, args, tag, *, capabilities=None):
    """将单条高层 Plan 动词归一化校验后路由至对应领域处理器。"""
    norm, errs = _normalize_action_args(op, args)
    if errs:
        return {"ok": False, "blocked_by": "invalid_args", "error": "; ".join(errs)}
    t = norm.get("tag") or tag
    fn = ACTION_HANDLERS.get(op)
    if fn is not None:
        return fn(g, norm, t)
    # 统一 L1 game_model `@operation` 注册表路由（兼容动态注册动作）
    try:
        from game_model import ensure_operations_loaded
        reg = ensure_operations_loaded()
    except ImportError:
        reg = None
    if reg is not None and reg.action_spec(op) is not None:
        return _dispatch_l1_registry(reg, g, op, norm, t, capabilities=capabilities)
    raise ValueError("unsupported op: %s" % op)


def _bind_l1_registry_actions() -> None:
    """将 L1 `game_model.REGISTRY` 已声明的 Compact 动作自动桥接至 `ACTION_HANDLERS` 单源。"""
    try:
        from game_model import ensure_operations_loaded
        reg = ensure_operations_loaded()
    except ImportError:
        return
    for action_name in reg.action_names():
        if action_name in ACTION_HANDLERS:
            continue

        def _bridge(g, args, t, _op=action_name, _reg=reg):
            return _dispatch_l1_registry(_reg, g, _op, args, t)

        ACTION_HANDLERS[action_name] = _bridge


# 导入各领域子模块触发装饰器注册，并桥接 L1 `@operation` 声明式动作
from . import diplomacy, economy, extended_parity, military, politics, system  # noqa: F401
_bind_l1_registry_actions()

__all__ = [
    "ACTION_HANDLERS",
    "register_action",
    "resolve_og_ptr",
    "parse_ptr_list",
    "dispatch_action",
    "diplomacy",
    "economy",
    "extended_parity",
    "military",
    "politics",
    "system",
]
