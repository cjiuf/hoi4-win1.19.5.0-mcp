# -*- coding: utf-8 -*-
"""Windows PE 序列化器字段映射兼容入口（已全面切换至 `engine_abi.fieldmap_win`）。

彻底移除原上游残留的 Linux ELF 硬编码地址（`0x3471B20` / `0x4652AF0` / `0x4652B28`），
改为直接消费 `hoi4_recalc` v2 产出的 `profile["fieldmaps"]` 与 `calling/tokens.json.gz`。
"""
from __future__ import annotations

import os
import sys
from typing import Any, Dict, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from engine_abi.fieldmap_win import TokenTable, resolve_fieldmap_by_offset  # noqa: E402

TOKENS_GZ = os.path.join(HERE, "tokens.json.gz")
_TOKENS: Optional[TokenTable] = None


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
    import profile as _prof

    prof = _prof.load() or {}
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


def read_fields(g: Any, obj: int, fmap: Dict[int, Tuple[str, str]], keep=None) -> Dict[str, Any]:
    """按字段映射表从目标对象内存中读取结构体字段值。"""
    p = g.p
    out: Dict[str, Any] = {}
    for off, (name, kind) in sorted(fmap.items()):
        if keep and name not in keep:
            continue
        try:
            if kind in ("bool", "u8"):
                out[name] = bool(p.u8(obj + off))
            elif kind in ("int", "i32"):
                out[name] = p.i32(obj + off)
            elif kind in ("fixed", "i64"):
                out[name] = round(p.i64(obj + off) / 1e5, 3)
            elif kind == "handle":
                out[name] = [p.i32(obj + off), p.i32(obj + off + 4)]
            else:
                out[name] = hex(p.u64(obj + off))
        except OSError:
            pass
    return out
