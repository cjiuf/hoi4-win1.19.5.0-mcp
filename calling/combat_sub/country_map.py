# -*- coding: utf-8 -*-
"""国家 ID 映射纯只读叶节点（供 combat_sub.battles 与 combat_sub.war_status 单向共享）。"""
from __future__ import annotations

import struct

from combat_sub import constants as C
from session_state import make_facade_hook as _mk_facade_hook
cb_hook = _mk_facade_hook(("combat", "calling.combat"))
def _load_tags_and_ptrs(g):
    """获取国家 TAG 列表及可选的底层 CCountry* 指针列表。"""
    tags = None
    ptrs = None
    if hasattr(g, "_load_tags") and hasattr(g, "country_ptrs"):
        try:
            g._load_tags()
            tags = getattr(g, "_tags", None)
            ptrs = g.country_ptrs() or []
        except Exception:
            tags, ptrs = None, None
    if tags is None:
        try:
            tags = list(g.tags() or ())
        except Exception:
            return None, None
    return tags, ptrs


def _read_country_ids_batch(p, ptrs):
    """优先使用 fastmem.read_batch 一次性批量读出全部 CCountry+0x08 (i32)。"""
    try:
        import fastmem as _fm
        raw_ids = _fm.read_batch(p, [(int(q) + 8, 4) for q in ptrs])
    except Exception:
        return None, None
    if raw_ids is None or len(raw_ids) != len(ptrs):
        return None, None
    ptr_ids = []
    id_set = set()
    for r in raw_ids:
        if r and len(r) >= 4:
            v = struct.unpack("<i", r)[0]
            ptr_ids.append(v)
            id_set.add(v)
        else:
            ptr_ids.append(None)
    return ptr_ids, id_set


def _build_id_map_from_batch(tags, t2i, ptr_ids, id_set):
    """结合 _tag2idx 与批量读出的国家 ID 构建 country_id -> TAG 映射。"""
    out = {}
    for tid, tag in enumerate(tags):
        if not tag or tag == "---":
            continue
        ci = t2i[tid] if tid < len(t2i) else -1
        if 0 <= ci < len(ptr_ids) and ptr_ids[ci] is not None:
            cid = ptr_ids[ci]
            if cid == tid:
                out[cid] = tag
            elif tid in id_set:
                out[tid] = tag
            else:
                out[cid] = tag
        elif tid in id_set:
            out[tid] = tag
    return out


def _build_id_map_fallback(g, p, tags):
    """批量路径不可用时，回退逐国读取 CCountry+0x08 构建映射。"""
    out = {}
    iter_tags = g.tags() if hasattr(g, "tags") else tags
    for t in iter_tags:
        if not t or t == "---":
            continue
        try:
            out[p.i32(g.country(t).ptr + 8)] = t
        except Exception:
            continue
    return out


def _country_id_map(g):
    """构建 country_id -> TAG 映射（纯只读，会话级缓存 + fastmem 批量冷构建）。"""
    p = getattr(g, "p", None)
    if p is None:
        return {}
    pid = getattr(p, "pid", None)
    base = getattr(p, "base", None)
    use_cache = isinstance(pid, int) and pid > 0 and base is not None

    tags, ptrs = _load_tags_and_ptrs(g)
    if tags is None:
        return {}

    n_tags = len(tags)
    n_ptrs = len(ptrs) if ptrs is not None else n_tags
    cache_key = (pid, base, C._SS.SESSION.save_epoch, n_tags, n_ptrs) if use_cache else None
    cache = cb_hook("_COUNTRY_ID_MAP_CACHE", C._COUNTRY_ID_MAP_CACHE)
    if cache_key is not None:
        hit = cache.get(cache_key)
        if hit is not None:
            return dict(hit)

    out = {}
    t2i = getattr(g, "_tag2idx", None)
    if ptrs and t2i is not None and len(ptrs) > 0:
        ptr_ids, id_set = _read_country_ids_batch(p, ptrs)
        if ptr_ids is not None:
            out = _build_id_map_from_batch(tags, t2i, ptr_ids, id_set)

    if not out:
        out = _build_id_map_fallback(g, p, tags)

    if cache_key is not None and out:
        if len(cache) >= 4:
            cache.clear()
        cache[cache_key] = dict(out)
    return out
