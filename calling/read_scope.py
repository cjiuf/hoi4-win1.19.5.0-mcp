# -*- coding: utf-8 -*-
"""只读作用域帧内缓存原语（纯标准库叶节点，供 api 与 domains._shared 单向复用）。"""
from __future__ import annotations

import contextlib
import copy
import functools

_IMMUTABLE_SCALARS = (int, float, str, bool, bytes, type(None))


def _clone_cached(val):
    """快速隔离只读缓存返回值，防止调用方原地修改容器污染同帧缓存。"""
    t = type(val)
    if t in _IMMUTABLE_SCALARS:
        return val
    if t is dict:
        return {k: _clone_cached(v) for k, v in val.items()}
    if t is list:
        return [_clone_cached(v) for v in val]
    if t is set:
        return {_clone_cached(v) for v in val}
    if t is tuple:
        return tuple(_clone_cached(v) for v in val)
    try:
        return copy.copy(val)
    except Exception:
        return val


def read_scoped(name, key_fn=None):
    """在 `with g.read_scope():` 作用域内复用只读方法结果；作用域外零开销直接透传。"""
    def deco(fn):
        @functools.wraps(fn)
        def wrapped(self, *args, **kwargs):
            cache = getattr(self, "_rs_cache", None)
            if cache is None:
                return fn(self, *args, **kwargs)
            key = (name,) + (
                key_fn(self, *args, **kwargs)
                if key_fn is not None
                else (args, tuple(sorted(kwargs.items())))
            )
            if key in cache:
                return _clone_cached(cache[key])
            res = fn(self, *args, **kwargs)
            if getattr(self, "_rs_cache", None) is cache:
                cache[key] = _clone_cached(res)
            return res
        return wrapped
    return deco


def enter_read_scope(g):
    """安全进入 `g.read_scope()`；无该方法的测试替身自动降级为 nullcontext。"""
    fn = getattr(g, "read_scope", None)
    return fn() if callable(fn) else contextlib.nullcontext()
