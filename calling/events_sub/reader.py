# -*- coding: utf-8 -*-
"""活进程事件只读扫描：CEvent 对象解码、CGameState 待决事件队列、open_events 与 CEventWindow 查找。"""
from __future__ import annotations

import struct

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
ew_hook = _mk_facade_hook(("events_win", "calling.events_win"))
from .db import info


def _mfcstr(p, addr, cap_max=8192):
    """读取 MSVC std::string（`{buf[16] | ptr, size, capacity}`）。"""
    try:
        ptr = p.u64(addr)
        size = p.u64(addr + 0x10)
        cap = p.u64(addr + 0x18)
    except Exception:
        return None
    if size > cap_max or cap > cap_max:
        return None
    base = ptr if cap >= 0x10 else addr
    try:
        raw = p.read(base, size) if size else b""
    except Exception:
        return None
    return raw.decode("utf-8", "replace")


def read_event_obj(g, ev):
    """将活进程中的 `CEvent*` 解码为 `{event_ptr, event_id, option_count, option_ptrs}`。"""
    p = g.p
    out = {"event_ptr": hex(ev) if ev else None}
    if not ev:
        return out
    try:
        vt = p.u64(ev) - p.base
    except Exception:
        return out
    if vt not in C.EVT_VTS:
        out["error"] = "not a CEvent (vt rva 0x%X)" % vt
        return out
    out["event_id"] = _mfcstr(p, ev + C.EVT_OFF_ID)
    try:
        out["option_count"] = p.u32(ev + C.EVT_OFF_COUNT)
        arr = p.u64(ev + C.EVT_OFF_OPTS)
        ptrs = []
        if arr and 0 < out["option_count"] <= 20:
            for i in range(out["option_count"]):
                ptrs.append(p.u64(arr + i * 8))
        out["option_ptrs"] = [hex(x) for x in ptrs]
    except Exception as e:
        out["read_error"] = repr(e)
    return out


def _pool_scan(g, lo, hi, needles, chunk=8 << 20):
    """在内存区间 `[lo, hi)` 中按 8 字节对齐扫描任意虚表指针字节串。"""
    p = g.p
    hits = []
    pos = lo
    while pos < hi:
        m = min(chunk, hi - pos)
        try:
            d = p.read(pos, m)
        except Exception:
            d = b""
        if not d:
            pos += m
            continue
        for nd in needles:
            i = d.find(nd)
            while i >= 0:
                if i % 8 == 0:
                    hits.append(pos + i)
                i = d.find(nd, i + 1)
        pos += m
    return hits


def _wnd_needles(g):
    """构造 `CEventWindow` 四个虚表的 8 字节扫描模式列表。"""
    return [struct.pack("<Q", g.p.base + r) for r in C.WND_VTS]


def _read_player_tag_info(g):
    """只读读取当前玩家的 `(player_tid, tags_list)`，供过滤 AI 国家事件。"""
    player_tid = None
    tags_list = []
    try:
        if hasattr(g, "_load_tags"):
            g._load_tags()
        tags_list = getattr(g, "_tags", None) or []
        c_pl = g.player()
        if c_pl is not None and getattr(c_pl, "tag_id", None) is not None:
            player_tid = int(c_pl.tag_id)
    except Exception:
        player_tid = None
    return player_tid, tags_list


def _read_scope_owner_tid(p, sc, scope_vt_va):
    """从待决记录的 `CEventScope*` (+0x08 i32) 解析接收国 tag_id。"""
    if not (0x10000 < sc < 0x7F0000000000):
        return None
    try:
        if p.u64(sc) == scope_vt_va:
            tid_raw = int(p.i32(sc + 0x08))
            if 0 < tid_raw < 4096:
                return tid_raw
    except Exception:
        return None
    return None


def _scope_tag_id_candidates(p, sc, owner_tid):
    """保守扫描 CEventScope 内的小整数 tag_id 诊断候选（跳过 64 位堆指针高半字）。"""
    out = []
    try:
        upper = min(C.SCOPE_SCAN_LEN, C.SEL_SCOPE_SIZE)
        off = 0x10
        while off + 4 <= upper:
            # 8 字节对齐槽若呈现合法 64 位用户态指针，则跳过整 8 字节，避免把指针高 32 位误当 tag_id
            if (off & 7) == 0 and off + 8 <= upper:
                q = int(p.u64(sc + off))
                if 0x100000000 <= q < 0x7F0000000000:
                    off += 8
                    continue
            v = int(p.i32(sc + off))
            if 0 < v < 4096 and v != owner_tid and v not in out:
                out.append(v)
            off += 4
    except (OSError, AttributeError, TypeError, ValueError):
        pass
    return out[:8]


def pending(g, only_player=True):
    """直读 `CGameState` 待决事件数组（+0x560）；默认过滤 AI 国家瞬时事件。"""
    p = g.p
    gs = p.u64(p.base + C.GS_HANDLE_RVA)
    if not gs:
        return []
    arr = p.u64(gs + C.GS_PENDING)
    n = p.u32(gs + C.GS_PENDING_N)
    rows = []
    if not arr or n <= 0 or n > 256:
        return rows

    player_tid, tags_list = _read_player_tag_info(g)
    scope_vt_va = p.base + C.SCOPE_VT
    read_ev = ew_hook("read_event_obj", read_event_obj)
    for i in range(n):
        e = arr + i * C.PEND_STRIDE
        try:
            row = {"slot": p.u32(e), "record": hex(e)}
            ev = p.u64(e + 0x08)
            sc = p.u64(e + 0x10)
            row["scope"] = hex(sc)
        except Exception:
            continue
        owner_tid = _read_scope_owner_tid(p, sc, scope_vt_va)
        if 0x10000 < sc < 0x7F0000000000:
            cands = _scope_tag_id_candidates(p, sc, owner_tid)
            if cands:
                row["scope_tag_id_candidates"] = cands
        if owner_tid is not None:
            row["owner_tag_id"] = owner_tid
            if 0 <= owner_tid < len(tags_list):
                row["owner_tag"] = tags_list[owner_tid]
            if only_player and player_tid is not None and owner_tid != player_tid:
                continue
        # CEventScope 的 FROM/FROM.FROM 字段偏移尚未反汇编实证，仅输出诊断候选，
        # 绝不自动写入 from_tag/from_from_tag，以免枚举/州 ID 覆盖可靠的 _infer_from_tag。
        cands = row.get("scope_tag_id_candidates") or []
        mapped = [tags_list[c] for c in cands if 0 <= c < len(tags_list)]
        if mapped:
            row["scope_tag_candidates"] = mapped
        row.update(read_ev(g, ev))
        rows.append(row)
    return rows


def _enrich_open_event(r, g, lang, pl_tag):
    """用事件数据库本地化信息补全单条待决事件记录。"""
    info_fn = ew_hook("info", info)
    try:
        d = info_fn(r["event_id"], lang=lang, g=g, tag=r.get("owner_tag") or pl_tag,
                    from_tag=r.get("from_tag"), from_from_tag=r.get("from_from_tag"))
    except TypeError:
        d = info_fn(r["event_id"], lang=lang)
    if not d.get("ok"):
        return
    r["title"] = d["title"]
    r["desc"] = d["desc"]
    r["options"] = d["options"]
    r["kind"] = d["kind"]
    r["major"] = d["major"]
    r["script_option_count"] = len(d["options"])
    if d.get("scope"):
        r["loc_scope"] = d["scope"]
    if d.get("inner_circle_slots"):
        r["inner_circle_slots"] = d["inner_circle_slots"]


def open_events(g, with_db=True, lang="zh", deep=False):
    """读取全部待决事件并关联事件数据库；`deep=True` 额外扫描屏幕上的 `CEventWindow`。"""
    try:
        rows = ew_hook("pending", pending)(g)
    except Exception as e:
        return {"ok": False, "error": repr(e), "open": 0, "events": []}
    pl_tag = None
    try:
        pl_tag = g.player_tag()
    except Exception:
        pl_tag = None
    out_rows = []
    for r in rows:
        if with_db and r.get("event_id"):
            _enrich_open_event(r, g, lang, pl_tag)
        out_rows.append(r)
    out = {
        "ok": True,
        "open": len(out_rows),
        "events": out_rows,
        "pending_source": "CGameState pending-event array (events_win.pending)",
    }
    if deep:
        try:
            out["windows"] = [hex(w) for w in ew_hook("find_windows", find_windows)(g, deep=True)]
        except Exception as e:
            out["windows_error"] = repr(e)
    return out


def find_windows(g, deep=False):
    """扫描活进程中的 `CEventWindow` 对象（优先命中上次缓存地址与 8 MB 邻区）。"""
    p = g.p
    needles = _wnd_needles(g)
    hits = []
    hint = getattr(g, "_event_win_hint", None)
    if hint:
        try:
            if p.u64(hint) - p.base in C.WND_VTS:
                hits.append(hint)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('events_sub.reader.find_windows', _diag_e)
    zone = getattr(g, "_event_win_zone", None)
    if not hits and zone:
        try:
            hits = _pool_scan(g, zone[0], zone[1], needles)
        except Exception:
            hits = []
    if not hits and deep:
        for m in p.regions(writable=True):
            hits.extend(_pool_scan(g, m["start"], m["end"], needles))
    if hits:
        a = hits[0]
        g._event_win_hint = a
        z0 = max(0, a & ~0x7FFFFF)
        g._event_win_zone = (z0, z0 + (8 << 20))
    elif deep:
        g._event_win_hint = None
    return hits
