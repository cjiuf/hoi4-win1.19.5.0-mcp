# -*- coding: utf-8 -*-
"""实时进程内存读取：州所有权映射、CProvince 对象扫描与存活国首都省集合。"""
from __future__ import annotations

import json
import struct
import sys

import session_state as _SS

from session_state import make_facade_hook as _mk_facade_hook
md_hook = _mk_facade_hook(("mapdata", "calling.mapdata"))
from .static_files import _MEM, load_state_provinces

# 进程内存结构字段偏移（与 PE 1.19.5.0 / Linux 构建对齐）
PROV_ID = 0xA4
PROV_STATE = 0xE0
# 2026-11-16：Windows PE 1.19.5.0 中 CState::id 位于 +0x58，Linux 为 +0x48
STATE_ID = 0x58 if sys.platform == "win32" else 0x48
CO_STATES = 0x460

# CProvince 虚表偏移与对象指针磁盘缓存配置
PROV_VT_OFF = 0x4390588
PROV_PTR_CACHE = _SS.state_path(_SS.PROV_PTRS_NAME)
PROV_MAX_ID = 30000

_CAP_PROV_CACHE = {}
_SS.register_cache("mapdata._CAP_PROV_CACHE", container=_CAP_PROV_CACHE)


def _collect_valid_countries(g, min_ptr=0):
    """一次性收集所有有效国家的 (tag, country_ptr) 列表，避免逐国重复读数组。"""
    g._load_tags()
    ptrs = g.country_ptrs() or []
    out = []
    for tid, tag in enumerate(g._tags):
        if not tag or tag == "---":
            continue
        try:
            ci = g._tag2idx[tid]
            if 0 <= ci < len(ptrs):
                cp = int(ptrs[ci]) if min_ptr > 0 else ptrs[ci]
                if min_ptr <= 0 or cp > min_ptr:
                    out.append((tag, cp))
        except Exception:
            continue
    return out


def _read_state_ptrs_batched(p, valid_countries, hdr_batch):
    """使用 fastmem 两轮批读解析各国 CO_STATES 中的 CState* 指针集合。"""
    import fastmem as _fm
    import offsets as _O

    pdx_data = getattr(_O, "PDXARRAY_DATA", 0)
    pdx_size = getattr(_O, "PDXARRAY_SIZE", 0x0C)
    min_hdr = max(pdx_data + 8, pdx_size + 4)
    arr_reqs, arr_tags = [], []
    for (tag, _cptr), raw in zip(valid_countries, hdr_batch):
        if not raw or len(raw) < min_hdr:
            continue
        d = struct.unpack_from("<Q", raw, pdx_data)[0]
        n = struct.unpack_from("<i", raw, pdx_size)[0]
        if d and 0 < n <= 100000 and d >= 0x10000:
            arr_reqs.append((d, 8 * n))
            arr_tags.append((tag, n))
    st2tag = {}
    arr_batch = _fm.read_batch(p, arr_reqs) if arr_reqs else []
    for (tag, n), raw in zip(arr_tags, arr_batch or ()):
        if not raw or len(raw) < 8 * n:
            continue
        for s in struct.unpack("<%dQ" % n, raw):
            st2tag.setdefault(s, tag)
    return st2tag


def _read_country_state_ptrs(p, valid_countries):
    """读取各国持有州指针映射 `{state_ptr: tag}`，批读不可用时回落逐国读取。"""
    import fastmem as _fm
    from domains._shared import _arr

    hdr_reqs = [(cptr + CO_STATES, 16) for _, cptr in valid_countries]
    hdr_batch = _fm.read_batch(p, hdr_reqs) if hdr_reqs else None
    if hdr_batch is not None:
        return _read_state_ptrs_batched(p, valid_countries, hdr_batch)
    st2tag = {}
    for tag, cptr in valid_countries:
        try:
            for s in _arr(p, cptr, CO_STATES):
                st2tag.setdefault(s, tag)
        except Exception:
            continue
    return st2tag


def _map_states_to_provinces(p, st2tag, st2p):
    """将 `{state_ptr: tag}` 经 CState::id 展开为静态归属省份表 `{prov_id: tag}`。"""
    import fastmem as _fm

    byid = {}
    st_items = list(st2tag.items())
    sid_batch = (
        _fm.read_batch(p, [(sptr + STATE_ID, 4) for sptr, _ in st_items])
        if st_items
        else None
    )
    if sid_batch is not None:
        for (_sptr, tag), raw in zip(st_items, sid_batch):
            if not raw or len(raw) < 4:
                continue
            sid = struct.unpack("<i", raw)[0]
            for q in st2p.get(sid, ()):
                byid[q] = tag
        return byid
    for sptr, tag in st_items:
        try:
            sid = p.i32(sptr + STATE_ID)
        except Exception:
            continue
        for q in st2p.get(sid, ()):
            byid[q] = tag
    return byid


def _map_province_ptrs(g, p, st2tag):
    """枚举 CProvince 实例并按 PROV_STATE 映射为 `{CProvince*: tag}`。"""
    import fastmem as _fm

    byptr = {}
    provs = list(g.oi.instances("CProvince"))
    ps_batch = (
        _fm.read_batch(p, [(pr + PROV_STATE, 8) for pr in provs])
        if provs
        else None
    )
    if ps_batch is not None:
        for pr, raw in zip(provs, ps_batch):
            if not raw or len(raw) < 8:
                continue
            t = st2tag.get(struct.unpack("<Q", raw)[0])
            if t is not None:
                byptr[pr] = t
        return byptr
    for pr in provs:
        try:
            t = st2tag.get(p.u64(pr + PROV_STATE))
            if t is not None:
                byptr[pr] = t
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('mapdata_sub.live_owners._map_province_ptrs', _diag_e)
    return byptr


def province_owner_map(g, with_ptrs=False):
    """实时读取各省州级所有权 `{province_id: tag}`；`with_ptrs=True` 时额外返回 `{CProvince*: tag}`。

    结合静态 history/states 州->省映射，仅实时读取各国州列表（~1,100 次读），
    避免全量遍历 26,826 个 CProvince 对象。
    """
    valid_countries = _collect_valid_countries(g, min_ptr=0)
    st2tag = _read_country_state_ptrs(g.p, valid_countries)
    st2p, _ = md_hook("load_state_provinces", load_state_provinces)()
    byid = _map_states_to_provinces(g.p, st2tag, st2p)
    if not with_ptrs:
        return byid, {}
    return byid, _map_province_ptrs(g, g.p, st2tag)


def _load_prov_ptr_disk_cache(cache_path, pid, base):
    """尝试读取同进程、同基址且有效条目 > 1000 的 CProvince 指针磁盘缓存。"""
    try:
        with open(cache_path, encoding="utf-8") as fh:
            c = json.load(fh)
        # 拒绝空缓存或主菜单残缺缓存，避免整局污染
        if c.get("pid") == pid and c.get("base") == base and len(c.get("ptrs") or {}) > 1000:
            return {int(k): int(v) for k, v in c["ptrs"].items()}
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('mapdata_sub.live_owners._load_prov_ptr_disk_cache', _diag_e)
    return None


def _save_prov_ptr_disk_cache(cache_path, pid, base, out):
    """将有效的 CProvince 对象指针映射写入磁盘 JSON 缓存。"""
    if len(out) <= 1000:
        return
    try:
        _SS.ensure_parent(cache_path)
        with open(cache_path, "w", encoding="utf-8") as fh:
            json.dump(
                {"pid": pid, "base": base, "ptrs": {str(k): v for k, v in out.items()}},
                fh,
            )
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('mapdata_sub.live_owners._save_prov_ptr_disk_cache', _diag_e)


def province_objects(g, force=False):
    """扫描全进程可读区获取 `{province_id: CProvince*}`（按进程与基址缓存）。"""
    mem = md_hook("_MEM", _MEM)
    key = ("prov_objs", g.p.pid, g.p.base)
    if not force and key in mem:
        return mem[key]
    cache_path = md_hook("PROV_PTR_CACHE", PROV_PTR_CACHE)
    cached = _load_prov_ptr_disk_cache(cache_path, g.p.pid, g.p.base)
    if cached is not None:
        mem[key] = cached
        return cached
    vt = g.p.base + PROV_VT_OFF
    needle = struct.pack("<Q", vt)
    hits = g.p.scan_value(needle, g.p.regions(writable=False))
    out = {}
    for h in hits:
        try:
            pid = g.p.i32(h + PROV_ID)
        except OSError:
            continue
        if 0 < pid < PROV_MAX_ID:
            out.setdefault(pid, h)
    _save_prov_ptr_disk_cache(cache_path, g.p.pid, g.p.base, out)
    mem[key] = out
    return out


def _capital_cache_key(g):
    """构造首都省缓存键 `(pid, save_epoch, day_str)`；离线轻量桩返回 None。"""
    p = getattr(g, "p", None)
    pid = getattr(p, "pid", None)
    if not (isinstance(pid, int) and pid > 0 and getattr(p, "base", None) is not None):
        return None
    day_str = ""
    try:
        if hasattr(g, "date"):
            day_str = str((g.date() or {}).get("text") or "")[:10]
    except Exception:
        day_str = ""
    return (pid, _SS.SESSION.save_epoch, day_str)


def _unpack_state_cnt_slot(raw, cur_cnt):
    """从 4 字节批读结果累加有效州数量（0..10000）。"""
    if not raw or len(raw) < 4:
        return cur_cnt
    v = struct.unpack("<i", raw)[0]
    if 0 <= v <= 10000:
        return (cur_cnt or 0) + v
    return cur_cnt


def _read_cap_batch(p, cands, cap_off, state_offs, arr_sz_off):
    """候选国较多时用 fastmem 批读首都州 ID 与州数量，失败返回 None。"""
    if len(cands) <= 8:
        return None
    try:
        import fastmem as _fm

        reqs = []
        for _tag, cp in cands:
            reqs.append((cp + cap_off, 4))
            for soff in state_offs:
                reqs.append((cp + soff + arr_sz_off, 4))
        batched = _fm.read_batch(p, reqs)
    except Exception:
        return None
    stride = 1 + len(state_offs)
    if batched is None or len(batched) != len(cands) * stride:
        return None
    any_alive_known = False
    parsed = []
    for idx, (tag, _cp) in enumerate(cands):
        base_i = idx * stride
        raw_sid = batched[base_i]
        if not raw_sid or len(raw_sid) < 4:
            continue
        sid = struct.unpack("<i", raw_sid)[0]
        if sid <= 0 or sid >= 100000:
            continue
        st_cnt = None
        for offset_i in range(len(state_offs)):
            st_cnt = _unpack_state_cnt_slot(batched[base_i + 1 + offset_i], st_cnt)
        if st_cnt is not None and st_cnt > 0:
            any_alive_known = True
        parsed.append((tag, sid, st_cnt))
    return parsed, any_alive_known


def _read_state_count_scalar(p, cp, state_offs, arr_sz_off):
    """逐项读取单个国家的 CO_STATES / CO_STATES_B 州数量之和。"""
    st_cnt = None
    for soff in state_offs:
        try:
            v = int(p.i32(cp + soff + arr_sz_off))
            if 0 <= v <= 10000:
                st_cnt = (st_cnt or 0) + v
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('mapdata_sub.live_owners._read_state_count_scalar', _diag_e)
    return st_cnt


def _read_cap_scalar(p, cands, cap_off, state_offs, arr_sz_off):
    """逐国标量读取首都州 ID 与州数量，兼容离线桩与无 fastmem 环境。"""
    any_alive_known = False
    parsed = []
    for tag, cp in cands:
        try:
            sid = int(p.i32(cp + cap_off))
            if sid <= 0 or sid >= 100000:
                continue
            st_cnt = _read_state_count_scalar(p, cp, state_offs, arr_sz_off)
            if st_cnt is not None and st_cnt > 0:
                any_alive_known = True
            parsed.append((tag, sid, st_cnt))
        except Exception:
            continue
    return parsed, any_alive_known


def _filter_living_capitals(parsed, any_alive_known):
    """若检测到存活国，则过滤掉无州已灭亡国家，返回 `{capital_state_id: tag}`。"""
    state_tag = {}
    for tag, sid, st_cnt in parsed:
        if any_alive_known and st_cnt is not None and st_cnt <= 0:
            continue
        state_tag.setdefault(sid, tag)
    return state_tag


def capital_provinces(g):
    """返回所有存活国家首都州内各省映射 `{province_id: tag}`（按会话/日期缓存）。

    Linux 读 `CCountry+0xFF0`；Windows PE 1.19.5.0 读 `CCountry+0x1018`（实测 GER=64 柏林、
    CHI=1037 重庆），同时过滤 `CO_STATES` 与 `CO_STATES_B` 均为空的亡国防止旧都覆盖存活国。
    """
    import offsets as _O

    cap_off = getattr(_O, "CO_CAPITAL_STATE", None)
    if cap_off is None:
        return {}
    cache = md_hook("_CAP_PROV_CACHE", _CAP_PROV_CACHE)
    key = _capital_cache_key(g)
    if key is not None and key in cache:
        return cache[key]

    out = {}
    try:
        cands = _collect_valid_countries(g, min_ptr=0x10000)
        st2p, _ = md_hook("load_state_provinces", load_state_provinces)()
        state_offs = [
            off
            for off in (getattr(_O, "CO_STATES", None), getattr(_O, "CO_STATES_B", None))
            if off is not None
        ]
        arr_sz_off = getattr(_O, "PDXARRAY_SIZE", 0x0C)
        p = getattr(g, "p", None)
        res = _read_cap_batch(p, cands, cap_off, state_offs, arr_sz_off)
        if res is None:
            res = _read_cap_scalar(p, cands, cap_off, state_offs, arr_sz_off)
        state_tag = _filter_living_capitals(*res)
        for sid, tag in state_tag.items():
            for q in st2p.get(sid, ()):
                out[q] = tag
    except Exception:
        out = {}

    if key is not None:
        if len(cache) >= 4:
            cache.clear()
        cache[key] = out
    return out
