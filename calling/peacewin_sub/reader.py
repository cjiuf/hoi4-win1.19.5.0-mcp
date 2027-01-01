# -*- coding: utf-8 -*-
"""和平会议只读探测与内存结构解析模块（零注入 O(1) 读取、参与者汇总、州拥有集合与红黑树查找）。"""
from __future__ import annotations

import offsets_win as _OW

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
pw_hook = _mk_facade_hook(("peacewin", "calling.peacewin"))
def conference(g):
    """扫描可写内存区域，返回当前全部存活的 CPeaceConference*（通常为 0 或 1 个）。"""
    from objindex import _scan_regions_for_vptrs
    p = g.p
    tgt = p.base + C.VT_PEACE_CONFERENCE
    return _scan_regions_for_vptrs(
        p, p.regions(writable=True, min_size=4096), [tgt], max_hits=8, chunk_size=8 << 20
    )


def _tag_by_idx(g):
    """纯只读构建 {country_idx: TAG} 映射（兼容离线 mock）。"""
    out = {}
    try:
        for t in (g.tags() or ()):
            try:
                out[int(g._c(t).tag_id)] = str(t).upper()
            except Exception:
                continue
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('peacewin_sub.reader._tag_by_idx', _diag_e)
    return out


def _action_key(p, act):
    """提取每条 CPeaceAction 的去重键 `(type, loser_idx, state_id)`。"""
    try:
        atype = int(p.i32(act + 8))
    except Exception:
        atype = C.ACT_TYPE_TAKE_STATE
    try:
        lidx = int(p.i32(act + 0x34))
    except Exception:
        lidx = 0
    try:
        sid = int(p.i32(act + 0x48))
    except Exception:
        sid = 0
    return (atype, lidx, sid)


def _action_cost(p, act):
    """读取 CPeaceAction + ACT_COST (i32) 结算分值（TurnCost 实证）。"""
    try:
        return int(p.i32(act + C.ACT_COST))
    except Exception:
        return 0


def _read_turn_actions(p, turn_ptr):
    """纯只读解析单个 CPeaceBiddingTurn* 中已排队的全部有效 CPeaceAction*。"""
    if not (0x10000 < turn_ptr < 0x7F0000000000):
        return []
    adata = p.u64(turn_ptr + 0x10)
    asize = p.i32(turn_ptr + 0x1C)
    if not (0x10000 < adata < 0x7F0000000000) or not (0 < asize <= 4096):
        return []
    acts = []
    for j in range(asize):
        a = p.u64(adata + 8 * j)
        if 0x10000 < a < 0x7F0000000000 and (a & 7) == 0:
            acts.append(a)
    return acts


def _read_existing_turn_actions(p, conf, winner_idx, map_off=C.CONF_SUBMIT_MAP):
    """纯只读收集 conf+map_off 中该战胜国当前已排队的全部 CPeaceAction*。"""
    try:
        node = pw_hook("_map_find", _map_find)(p, conf, map_off, int(winner_idx))
    except Exception:
        return []
    if not node:
        return []
    try:
        tdata = p.u64(node + 0x28)
        tsize = p.i32(node + 0x34)
    except Exception:
        return []
    if not (0x10000 < tdata < 0x7F0000000000) or not (0 < tsize <= 16):
        return []
    acts = []
    for i in range(tsize):
        try:
            turn_ptr = p.u64(tdata + 8 * i)
            acts.extend(_read_turn_actions(p, turn_ptr))
        except Exception:
            continue
    return acts


def _winner_score_info(g, winner_idx):
    """从当前和会参与者表中读取 winner_idx 的 `(score_now, score_total)`。"""
    try:
        s = pw_hook("summary", summary)(g)
        for pt in (s.get("participants") or ()):
            if int(pt.get("country") or -1) == int(winner_idx):
                return pt.get("score_now"), pt.get("score")
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('peacewin_sub.reader._winner_score_info', _diag_e)
    return None, None


def _owned_state_ids_direct(g, tag):
    """Windows 直读 CCountry+CO_STATES_B（法理拥有州），不可直读时返回 None。"""
    p = getattr(g, "p", None)
    if p is None or not (hasattr(p, "u64") and hasattr(p, "i32") and hasattr(g, "_c")):
        return None
    try:
        co = g._c(tag)
        cptr = getattr(co, "ptr", 0)
        b_off = getattr(_OW, "CO_STATES_B", None)
        st_id_off = getattr(_OW, "ST_ID", None)
        if not (cptr and cptr > 0x10000 and b_off is not None and st_id_off is not None):
            return None
        data = p.u64(cptr + b_off)
        size = p.i32(cptr + b_off + 0x0C)
        if 0x10000 < data < 0x7F0000000000 and 0 <= size <= 2048:
            out = set()
            for i in range(size):
                sp = p.u64(data + 8 * i)
                if 0x10000 < sp < 0x7F0000000000:
                    sid = int(p.i32(sp + st_id_off))
                    if sid > 0:
                        out.add(sid)
            return out
        if size == 0:
            return set()
    except Exception:
        return None
    return None


def _owned_state_ids_fallback(g, tag):
    """离线 mock 回退路径：通过 g.states(tag) 收集州 ID 集合。"""
    try:
        rows = g.states(tag)
    except Exception:
        return None
    if rows is None:
        return None
    out = set()
    for st in rows:
        try:
            sid = int(st.get("id") if isinstance(st, dict) else st)
            if sid > 0:
                out.add(sid)
        except Exception:
            continue
    return out


def _owned_state_ids(g, tag=None):
    """纯只读收集指定国家当前法理拥有（owned）的州 ID 集合；不可读时返回 None。

    2026-11-26 (P3-10 根治):
      实证 `CCountry+0x460 (CO_STATES)` 是战时控制州，`CCountry+0x478 (CO_STATES_B)` 才是法理拥有州。
      优先直读 `CO_STATES_B`，离线 mock 再回退 `g.states(tag)`。
    """
    direct = _owned_state_ids_direct(g, tag)
    if direct is not None:
        return direct
    return _owned_state_ids_fallback(g, tag)


def _is_finalized_conference(p, conf):
    """纯只读判定 CPeaceConference 是否已执行完毕收尾（条约已应用、仅剩界面/对象待释放）。

    实证：
      - 会议打开未提交时：+0xDD == 0, +0x1C8 == 0, +0x1F8 == 0
      - 提交要求后：+0xDD == 0, +0x1F8 >= 1
      - 执行 Done 且条约已应用、州易主后：+0xDD == 1, +0x1C8 >= 1, +0x1F8 == 0
    """
    try:
        done_flag = bool(p.read(conf + 0xDD, 1)[0])
        if not done_flag:
            return False
        c8 = int(p.u64(conf + 0x1C8 + 8))
        f8 = int(p.u64(conf + 0x1F8 + 8))
        return c8 > 0 and f8 == 0
    except Exception:
        return False


def live_conference_readonly(g, include_finalized=False):
    """0 注入纯只读 O(1) 读取当前进行中的 CPeaceConference*，无和会（或已结算收尾）返回 None。"""
    p = getattr(g, "p", None)
    if p is None:
        return None
    gs_rva = _OW.G_GAMESTATE
    try:
        gs = p.u64(p.base + gs_rva)
        if not (0x10000 < gs < 0x7F0000000000):
            return None
        mgr = gs + C.GS_PEACE_CONF
        cnt = p.i32(mgr + 0x14)
        if cnt <= 0 or cnt > 16:
            return None
        arr = p.u64(mgr + 0x08)
        if not (0x10000 < arr < 0x7F0000000000):
            return None
        conf = p.u64(arr)
        if 0x10000 < conf < 0x7F0000000000:
            if not include_finalized and _is_finalized_conference(p, conf):
                return None
            return conf
    except Exception:
        return None
    return None


def live_conference(g, include_finalized=False):
    """O(1) 获取当前活跃和会指针：优先走 0 注入纯只读直读，失败时回退引擎 getter。"""
    ro_fn = pw_hook("live_conference_readonly", live_conference_readonly)
    v = ro_fn(g, include_finalized=include_finalized)
    if v:
        return v
    # 若纯只读确认 G_GAMESTATE 有效且无未结算和会（计数为 0 或仅剩已结算残留对象），直接返回 None
    p = getattr(g, "p", None)
    if p is not None:
        try:
            gs = p.u64(p.base + _OW.G_GAMESTATE)
            if 0x10000 < gs < 0x7F0000000000:
                cnt = p.i32(gs + C.GS_PEACE_CONF + 0x14)
                if cnt == 0:
                    return None
                if not include_finalized and ro_fn(g, include_finalized=True):
                    return None
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('peacewin_sub.reader.live_conference', _diag_e)
    try:
        v = g.call(g.p.base + C.GET_CONF, (), absolute=True, force=True)
    except Exception:
        v = 0
    if v and 0x10000 < v < 0x7F0000000000:
        if not include_finalized and p is not None and _is_finalized_conference(p, v):
            return None
        return v
    return None


def _read_participants(p, conf):
    """读取和会参与者数组（最多 8 个战胜国），返回包含 country/score/score_now 的列表。"""
    parts = []
    data = p.u64(conf + 0xF8)
    n = p.i32(conf + 0x104)
    if 0x10000 < data < 0x7F0000000000:
        for i in range(max(0, min(n, 8))):
            o = p.u64(data + 8 * i)
            if not (0x10000 < o < 0x7F0000000000):
                continue
            parts.append({
                "country": p.i32(o + 0x08),
                "score": p.i32(o + 0x4C),
                "score_now": p.i32(o + 0x48),
            })
    return parts


def summary(g):
    """生成当前活跃和会的摘要字典（供 MCP 工具与日志使用）。"""
    p = g.p
    pid = getattr(p, "pid", None)
    conf = pw_hook("live_conference", live_conference)(g, include_finalized=True)
    if not conf:
        out = {"open": False}
        last = C._LAST_CONFERENCE.get(pid)
        if last:
            out["last_conference"] = last
        out["note"] = (
            "no active peace conference; note that a capitulated/losing player does not "
            "receive a bidding turn (only victors submit peace demands)"
        )
        return out
    map_sizes = {
        "%#x" % off: int(p.u64(conf + off + 8))
        for off in (0x1B8, 0x1C8, 0x1D8, 0x1E8, 0x1F8)
    }
    parts = _read_participants(p, conf)
    started_flag = bool(p.read(conf + 0xDD, 1)[0])
    no_bid_flag = bool(p.read(conf + 0xDC, 1)[0])
    finalized = bool(started_flag and map_sizes.get("0x1c8", 0) > 0 and map_sizes.get("0x1f8", 0) == 0)
    cur = {
        "open": not finalized,
        "conf": conf,
        "maps": map_sizes,
        "participants": parts,
        "started": started_flag,
        "no_bid": no_bid_flag,
        "finalized": finalized,
        "treaty_applied": finalized,
    }
    if finalized:
        cur["conference_closing"] = True
        cur["note"] = (
            "peace treaty has already been applied (+0xDD=1, +0x1C8>0, +0x1F8=0); "
            "the residual conference object clears on the next unpaused game tick "
            "(if the clock stays paused on the treaty summary popup, call resume / "
            "dismiss_popups_and_unpause or wait_and_brief(fast_forward=true))."
        )
    try:
        cur_date = g.date().get("text")
    except Exception:
        cur_date = None
    C._LAST_CONFERENCE[pid] = {
        "conf": hex(conf),
        "seen_date": cur_date,
        "participants": parts,
        "started": cur["started"],
        "finalized": finalized,
    }
    return cur


def map_size(g, conf, off):
    """读取和会对象指定偏移处 std::map 的元素个数。"""
    return g.p.u64(conf + off + 8)


def maps(g, conf=None):
    """读取和会内部五张内联回合 map 的大小字典。"""
    conf = conf or pw_hook("live_conference", live_conference)(g)
    if not conf:
        return {}
    ms_fn = pw_hook("map_size", map_size)
    return {hex(off): ms_fn(g, conf, off) for off in (0x1B8, 0x1C8, 0x1D8, 0x1E8, 0x1F8)}


def _map_find(p, conf, off, key):
    """在和会对象指定偏移的 MSVC std::map 红黑树中按整型 key 查找节点指针。"""
    head = p.u64(conf + off)
    if not head:
        return None
    cur = p.u64(head + 8)
    while cur and cur != head:
        k = p.i32(cur + 0x20)
        if k == key:
            return cur
        cur = p.u64(cur) if key < k else p.u64(cur + 0x10)
    return None
