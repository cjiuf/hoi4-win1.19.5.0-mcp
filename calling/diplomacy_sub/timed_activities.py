# -*- coding: utf-8 -*-
"""定时正当化活动（CTimedWargoalActivity）指针追踪、工期模型与 Windows PE O(1) 直读。"""
from __future__ import annotations

import struct
import sys

import session_state as _SS
from session_state import make_facade_hook as _mk_facade_hook
dip_hook = _mk_facade_hook(("diplomacy", "calling.diplomacy"))
from diplomacy_sub.factions_relations import WIN_CO_DIPLO_STATUS

# 进程级已知 CTimedWargoalActivity* 指针追踪集（用于 1.5s 轮询零深扫感知正当化结束）
# key = int(pid) -> set[int]
_TRACKED_ACTIVITIES = {}
_SS.register_cache("diplomacy._TRACKED_ACTIVITIES", container=_TRACKED_ACTIVITIES)

# 1.19.5.0 工期模型常量（common/wargoals/00_invasion.txt & common/defines/00_defines.lua）
WARGOAL_BASE_COST = 200.0
WARGOAL_PER_STATE_COST = 50.0
WARGOAL_PRODUCTION_TERM = 0.0   # 保留符号兼容外部引用；非天数项，已归零
WARGOAL_PER_COUNTRY = 1.5
WARGOAL_DAILY_PP = 0.2
POLITICAL_POWER_CAP = 2000.0

# PE 1.19.5.0 国家正当化与定时活动 O(1) 直读偏移
WIN_CO_POL_STATUS       = 0xF90
WIN_DS_JUSTIFYING_TAGS  = 0xE0
WIN_PS_TIMED_ACTIVITIES = 0x08

_PTR_MIN = 0x10000
_PTR_MAX = 0x7F0000000000


def _is_valid_ptr(addr):
    """校验地址是否落在合理用户态指针区间内。"""
    return _PTR_MIN < addr < _PTR_MAX


def _valid_pdx_bounds(sz, cap):
    """校验小型 CPdxArray 的 size/capacity 是否合法，防止误读脏内存。"""
    return 0 <= sz <= 64 and 0 <= cap <= 4096 and sz <= max(cap, 0)


def track_activity_ptr(g, ptr):
    """登记已知的 CTimedWargoalActivity* 指针，供 justifying_fast O(1) 跟踪其完成/消失。"""
    try:
        pid = int(getattr(getattr(g, "p", None), "pid", 0) or 0)
        addr = int(ptr, 16) if isinstance(ptr, str) else int(ptr)
    except Exception:
        return
    if not _is_valid_ptr(addr):
        return
    tracked = dip_hook("_TRACKED_ACTIVITIES", _TRACKED_ACTIVITIES)
    bucket = tracked.setdefault(pid, set())
    if len(bucket) >= 32:
        bucket.clear()
    bucket.add(addr)


def _add_game_days(g, days):
    """当前游戏日期 + days 天 -> 'YYYY.MM.DD'。"""
    try:
        from api_clock_scan import date_to_parts
        y, m, d, _h = date_to_parts(int(g.date_raw() + float(days) * 24))
        return "%04d.%02d.%02d" % (y, m, d)
    except Exception:
        return None


def _estimate_days(n_states, n_concurrent):
    """按 1.19.5.0 原生公式估算正当化基础天数。"""
    base = WARGOAL_BASE_COST + WARGOAL_PER_STATE_COST * max(0, int(n_states) - 1)
    return round(base * (WARGOAL_PER_COUNTRY ** max(0, int(n_concurrent))), 1)


def _collect_batch_country_pairs(g):
    """收集用于 fastmem 批读的 (tag, cptr) 列表。"""
    g._load_tags()
    cptrs = g.country_ptrs() or []
    gtags = getattr(g, "_tags", None) or []
    t2i = getattr(g, "_tag2idx", None) or []
    pairs = []
    for tid, tag in enumerate(gtags):
        if not tag or tag == "---" or tid >= len(t2i):
            continue
        ci = t2i[tid]
        if 0 <= ci < len(cptrs):
            cp = int(cptrs[ci])
            if _is_valid_ptr(cp):
                pairs.append((tag, cp))
    return pairs


def _build_batch_sub_reqs(pairs, hdrs):
    """从第一趟 16B 批读结果提取有效的 (dip, pol) 指针并构造第二趟批读请求。"""
    valid_tags = []
    sub_reqs = []
    for (tag, _cp), raw in zip(pairs, hdrs):
        if not raw or len(raw) < 16:
            continue
        dip, pol = struct.unpack("<QQ", raw)
        if _is_valid_ptr(dip) and _is_valid_ptr(pol):
            valid_tags.append(tag)
            # dip+0xE8: (j_cap, j_sz) 8B; pol+0x08: (a_data, a_cap, a_sz) 16B
            sub_reqs.append((dip + WIN_DS_JUSTIFYING_TAGS + 0x08, 8))
            sub_reqs.append((pol + WIN_PS_TIMED_ACTIVITIES, 16))
    return valid_tags, sub_reqs


def _append_batch_activity_ptrs(p, a_data, a_sz, tag, seen, ptrs):
    """读取单个国家 CPoliticalStatus+0x08 下的所有定时活动指针。"""
    if a_sz <= 0 or not _is_valid_ptr(a_data):
        return
    try:
        ap_raw = p.read(a_data, a_sz * 8)
        for ap in struct.unpack("<%dQ" % a_sz, ap_raw):
            if _is_valid_ptr(ap) and ap not in seen:
                seen.add(ap)
                ptrs.append((tag, ap))
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('diplomacy_sub.timed_activities._append_batch_activity_ptrs', _diag_e)


def _parse_batch_sub_results(p, valid_tags, sub_raw):
    """解析第二趟批读结果，返回 (ptrs, has_flag, checked)。"""
    ptrs = []
    seen = set()
    has_flag = False
    checked = 0
    for idx, tag in enumerate(valid_tags):
        j_raw = sub_raw[idx * 2]
        a_raw = sub_raw[idx * 2 + 1]
        if not j_raw or len(j_raw) < 8 or not a_raw or len(a_raw) < 16:
            continue
        j_cap, j_sz = struct.unpack("<ii", j_raw)
        a_data, a_cap, a_sz = struct.unpack("<Qii", a_raw)
        if not _valid_pdx_bounds(j_sz, j_cap) or not _valid_pdx_bounds(a_sz, a_cap):
            continue
        checked += 1
        if j_sz > 0:
            has_flag = True
        _append_batch_activity_ptrs(p, a_data, a_sz, tag, seen, ptrs)
    return ptrs, has_flag, checked


def _win_batch_timed_activities(g, p):
    """两趟 fastmem.read_batch 扫描全图国家（<1ms），失败或 0 命中返回 None 以回退单读。"""
    try:
        import fastmem as _fm
        pairs = _collect_batch_country_pairs(g)
        if not pairs:
            return None
        # WIN_CO_DIPLO_STATUS (0xF88) 与 WIN_CO_POL_STATUS (0xF90) 紧邻，一次读 16B
        hdrs = _fm.read_batch(p, [(cp + WIN_CO_DIPLO_STATUS, 16) for _, cp in pairs])
        if hdrs is None or len(hdrs) != len(pairs):
            return None
        valid_tags, sub_reqs = _build_batch_sub_reqs(pairs, hdrs)
        sub_raw = _fm.read_batch(p, sub_reqs) if sub_reqs else []
        if sub_raw is None or len(sub_raw) != len(sub_reqs):
            return None
        ptrs, has_flag, checked = _parse_batch_sub_results(p, valid_tags, sub_raw)
        if checked > 0:
            return ptrs, has_flag, True
    except Exception:
        return None
    return None


def _read_single_country_activities(g, p, tag, seen, ptrs):
    """逐字段读取单个国家的正当化标记与定时活动指针，返回 (checked_ok, has_flag)。"""
    co = g.country(tag)
    cptr = getattr(co, "ptr", 0)
    if not _is_valid_ptr(int(cptr)):
        return False, False
    dip = p.u64(cptr + WIN_CO_DIPLO_STATUS)
    pol = p.u64(cptr + WIN_CO_POL_STATUS)
    if not (_is_valid_ptr(dip) and _is_valid_ptr(pol)):
        return False, False
    j_sz = p.i32(dip + WIN_DS_JUSTIFYING_TAGS + 0x0C)
    j_cap = p.i32(dip + WIN_DS_JUSTIFYING_TAGS + 0x08)
    a_sz = p.i32(pol + WIN_PS_TIMED_ACTIVITIES + 0x0C)
    a_cap = p.i32(pol + WIN_PS_TIMED_ACTIVITIES + 0x08)
    if not _valid_pdx_bounds(j_sz, j_cap) or not _valid_pdx_bounds(a_sz, a_cap):
        return False, False
    if a_sz > 0:
        a_data = p.u64(pol + WIN_PS_TIMED_ACTIVITIES)
        if _is_valid_ptr(a_data):
            for i in range(a_sz):
                ap = p.u64(a_data + i * 8)
                if _is_valid_ptr(ap) and ap not in seen:
                    seen.add(ap)
                    ptrs.append((tag, ap))
    return True, (j_sz > 0)


def _win_direct_timed_activities(g, want=None):
    """Windows PE 纯只读 O(1) 读 CPoliticalStatus+0x08 与 CDiplomacyStatus+0xE0。

    返回 (ptrs, has_justifying_flag, direct_ok)：
      - ptrs: [(owner_tag, activity_ptr), ...]
      - has_justifying_flag: 任意被检国家 CDiplomacyStatus+0xE0 的 size > 0
      - direct_ok: 是否成功通过引擎结构体完成校验（离线 mock 或无效内存时返回 False 以走兜底）
    """
    p = getattr(g, "p", None)
    if p is None or not hasattr(g, "country"):
        return [], False, False
    if want:
        tags = [str(want).upper()]
    else:
        try:
            tags = list(g.tags() or ())
        except Exception:
            return [], False, False
    if not tags:
        return [], False, False

    if not want and len(tags) > 8 and hasattr(g, "_load_tags") and hasattr(g, "country_ptrs"):
        batch_res = _win_batch_timed_activities(g, p)
        if batch_res is not None:
            return batch_res

    ptrs = []
    seen = set()
    has_flag = False
    checked = 0
    for tag in tags:
        try:
            ok, flagged = _read_single_country_activities(g, p, tag, seen, ptrs)
            if ok:
                checked += 1
            if flagged:
                has_flag = True
        except Exception:
            continue
    return ptrs, has_flag, (checked > 0)


def _country_timed_activities(g):
    """从国家 CPoliticalStatus+0x08 直接读取 CTimedWargoalActivity*，零正当化时立即短路。"""
    if sys.platform == "win32":
        direct_fn = dip_hook("_win_direct_timed_activities", _win_direct_timed_activities)
        direct, has_flag, direct_ok = direct_fn(g, want=None)
        if direct:
            return direct
        if direct_ok and not has_flag:
            return []
        try:
            return [(None, a) for a in g.oi.instances("CTimedWargoalActivity")]
        except Exception:
            return []
    return []
