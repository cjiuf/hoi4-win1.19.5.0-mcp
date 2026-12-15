# -*- coding: utf-8 -*-
"""Windows PE 序列化器字段映射兼容入口（已全面切换至 `engine_abi.fieldmap_win`）。

彻底移除原上游残留的 Linux ELF 硬编码地址（`0x3471B20` / `0x4652AF0` / `0x4652B28`），
改为直接消费 `hoi4_recalc` v2 产出的 `profile["fieldmaps"]` 与 `calling/tokens.json.gz`。
"""
from __future__ import annotations

import importlib.util
import os
import sys
from typing import Any, Dict, Iterable, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from engine_abi.fieldmap_win import TokenTable, resolve_fieldmap_by_offset  # noqa: E402

TOKENS_GZ = os.path.join(HERE, "tokens.json.gz")
_TOKENS: Optional[TokenTable] = None

# 已核实的 Clausewitz CFixedPoint (Q1e5) 64 位字段名；其余 i64 按原始整数直读避免误除 1e5
DEFAULT_FIXED_FIELDS = frozenset({
    "organisation",
    "strength",
    "experience",
    "dig_in",
    "dig_in_cap",
    "fuel",
    "max_supply",
    "army_current_supply_ratio",
    "out_of_supply_days",
    "str_damage",
    "org_damage",
    "killed",
})


def _load_local_profile():
    """安全加载项目内置 calling/profile.py，避免命中 Python 标准库 Lib/profile.py。"""
    existing = sys.modules.get("profile")
    if existing is not None and hasattr(existing, "load"):
        return existing
    prof_path = os.path.join(HERE, "profile.py")
    spec = importlib.util.spec_from_file_location("profile", prof_path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["profile"] = mod
    spec.loader.exec_module(mod)
    return mod


def _tokens() -> TokenTable:
    global _TOKENS
    if _TOKENS is None:
        _TOKENS = TokenTable.load_gz(TOKENS_GZ)
    return _TOKENS


def token_name(g: Any, tok: int) -> Optional[str]:
    """根据 LexerToken ID 查询字段名（纯本地只读查表，零内存越界与注入风险）。"""
    return _tokens().name_of(int(tok))


def token_id(name: str) -> Optional[int]:
    """根据字段/秘密行动名反查 LexerToken ID。"""
    return _tokens().id_of(str(name))


def resolve_tokens(g: Any, tokmap: Dict[int, Tuple[int, str]]) -> Dict[int, Tuple[str, str]]:
    out: Dict[int, Tuple[str, str]] = {}
    tbl = _tokens()
    for off, (tok, kind) in sorted(tokmap.items()):
        nm = tbl.name_of(int(tok))
        if nm:
            out[int(off)] = (nm, kind)
    return out


def field_map(g: Any, class_name: str, force: bool = False) -> Dict[int, Tuple[str, str]]:
    """返回指定类的 `{offset: (field_name, kind)}` 序列化字段映射。"""
    _prof = _load_local_profile()
    prof = (_prof.load() or {}) if _prof is not None else {}
    res = resolve_fieldmap_by_offset(prof, _tokens(), class_name)
    if res:
        return res
    # 兼容极少数离线老缓存
    import safe_cache

    cache_p = os.path.join(HERE, "fieldmaps.pkl")
    if safe_cache.exists(cache_p):
        try:
            cached = safe_cache.load(cache_p) or {}
            if class_name in cached:
                return cached[class_name]
        except Exception:
            pass
    return {}


def read_fields(
    g: Any,
    obj: int,
    fmap: Dict[int, Tuple[str, str]],
    keep=None,
    fixed_fields: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """按字段映射表从目标对象内存中读取结构体字段值（区分显式 fixed 与原始 i64）。"""
    p = g.p
    out: Dict[str, Any] = {}
    fixed_set = DEFAULT_FIXED_FIELDS if fixed_fields is None else frozenset(fixed_fields)
    for off, (name, kind) in sorted(fmap.items()):
        if keep and name not in keep:
            continue
        try:
            if kind in ("bool", "u8"):
                out[name] = bool(p.u8(obj + off))
            elif kind in ("int", "i32"):
                out[name] = p.i32(obj + off)
            elif kind == "fixed" or (kind == "i64" and name in fixed_set):
                out[name] = round(p.i64(obj + off) / 1e5, 3)
            elif kind == "i64":
                out[name] = p.i64(obj + off)
            elif kind == "handle":
                out[name] = [p.i32(obj + off), p.i32(obj + off + 4)]
            else:
                out[name] = hex(p.u64(obj + off))
        except OSError:
            pass
    return out
