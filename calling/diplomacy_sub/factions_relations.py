# -*- coding: utf-8 -*-
"""O(1) 实时阵营与外交关系快照读取（CFactionSystem + CDiplomacyStatus+0x20）。"""
from __future__ import annotations

import sys

from session_state import make_facade_hook as _mk_facade_hook
dip_hook = _mk_facade_hook(("diplomacy", "calling.diplomacy"))
# 1.19.5.0 PE 只读验证偏移：阵营系统与外交关系数组
WIN_GS_FACTION_SYSTEM = 0x3F8
WIN_FS_FACTIONS       = 0x20
WIN_FACTION_NAME      = 0x18
WIN_FACTION_MEMBERS   = 0x58

WIN_CO_DIPLO_STATUS   = 0xF88
WIN_DS_RELATIONS      = 0x20
REL_TYPE_ID_OFF       = 0x08
REL_FROM_OFF          = 0x10
REL_TO_OFF            = 0x14

REL_ID_WAR            = 14346
REL_ID_GUARANTEE      = 10458
REL_ID_SUBJECT        = 12497
REL_ID_NAP            = 12220
REL_ID_MIL_ACCESS     = 10548

_PTR_MIN = 0x10000
_PTR_MAX = 0x7FFFFFFFFFFF

_REL_CLASS_SUBSTRINGS = (
    ("Guarantee", "guarantee"),
    ("Subject", "subject"),
    ("NonAggression", "nap"),
    ("MilitaryAccess", "mil_access"),
    ("WarRelation", "war"),
)

_REL_TYPE_ID_MAP = {
    REL_ID_GUARANTEE: "guarantee",
    REL_ID_SUBJECT: "subject",
    REL_ID_NAP: "nap",
    REL_ID_MIL_ACCESS: "mil_access",
    REL_ID_WAR: "war",
}


def _fast_faction_ptrs(g):
    """O(1) 读取所有存活 CFaction* 指针；仅在无法读取 CFactionSystem 时退回旧路径。"""
    if sys.platform == "win32":
        try:
            from domains._shared import _arr
            p = g.p
            gs = g.gamestate
            if gs:
                fs = p.u64(gs + WIN_GS_FACTION_SYSTEM)
                if fs and _PTR_MIN < fs < _PTR_MAX:
                    arr = _arr(p, fs, WIN_FS_FACTIONS)
                    # 校验元素为合法堆指针，防止版本迁移后误读垃圾值
                    valid = [x for x in arr if _PTR_MIN < x < _PTR_MAX]
                    if len(valid) == len(arr) and len(arr) <= 128:
                        return valid
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('diplomacy_sub.factions_relations._fast_faction_ptrs', _diag_e)
    try:
        return list(g._faction_objects() or [])
    except Exception:
        return []


def _read_faction_name(p, fptr, item_name_fn):
    """读取 CFaction 名称，常规偏移不可读时扫描结构体前 0x120 字节回退。"""
    nm = item_name_fn(p, fptr + WIN_FACTION_NAME) or ""
    if nm and nm.isprintable():
        return nm
    for off in range(0x08, 0x120, 8):
        s = item_name_fn(p, fptr + off)
        if s and s.isprintable() and 2 < len(s) < 64 and not s.startswith(" "):
            return s
    return ""


def _read_faction_leader(g, p, fptr, fallback_tag):
    """读取阵营首领 TAG，读取失败时回退到成员列表首元素。"""
    try:
        lp = p.u64(fptr + WIN_FACTION_MEMBERS - 8)
        if lp and _PTR_MIN < lp < _PTR_MAX:
            lc = g.country_by_ptr(lp)
            if lc and getattr(lc, "tag", None):
                return str(lc.tag).upper()
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('diplomacy_sub.factions_relations._read_faction_leader', _diag_e)
    return fallback_tag


def _decode_faction_entry(g, p, fptr, arr_fn, item_name_fn):
    """将单个 CFaction* 指针解码为 {name, leader, members, ptr}，无有效成员返回 None。"""
    nm = _read_faction_name(p, fptr, item_name_fn)
    mems = []
    for mp in arr_fn(p, fptr, WIN_FACTION_MEMBERS):
        cc = g.country_by_ptr(mp)
        if cc and getattr(cc, "tag", None):
            mems.append(str(cc.tag).upper())
    if not mems:
        return None
    leader = _read_faction_leader(g, p, fptr, mems[0])
    return {
        "name": nm or leader,
        "leader": leader,
        "members": mems,
        "ptr": hex(fptr),
    }


def all_factions(g):
    """实时返回全图所有阵营：[{name, leader, members, ptr}, ...]。纯只读。"""
    custom = getattr(g, "_mock_factions", None)
    if callable(custom):
        return list(custom() or [])
    if isinstance(custom, list):
        return list(custom)

    from domains._shared import _arr, item_name
    p = g.p
    out = []
    for f in dip_hook("_fast_faction_ptrs", _fast_faction_ptrs)(g):
        try:
            entry = _decode_faction_entry(g, p, f, _arr, item_name)
            if entry is not None:
                out.append(entry)
        except Exception:
            continue
    return out


def _classify_relation(g, addr):
    """同时结合 RTTI 类名与关系 type_id 分类，避免冷缓存下 oi 漏判。"""
    cls = ""
    try:
        cls = g.oi.class_of(addr) or ""
    except Exception:
        cls = ""
    for needle, kind in _REL_CLASS_SUBSTRINGS:
        if needle in cls:
            return kind
    try:
        tid = int(g.p.i32(addr + REL_TYPE_ID_OFF))
    except Exception:
        tid = 0
    return _REL_TYPE_ID_MAP.get(tid, "")


def _empty_relations_snapshot(tag):
    """构造空白的外交关系快照字典。"""
    return {
        "tag": tag,
        "faction": None,
        "guaranteed_by": [],
        "guaranteeing": [],
        "overlord": None,
        "subjects": [],
        "non_aggression_pacts": [],
        "military_access_from": [],
        "military_access_to": [],
        "at_war_with": [],
    }


def _resolve_tag_faction(g, tag, factions_by_tag):
    """查出某国所属阵营的标准化字典（若无阵营则返回 None）。"""
    if factions_by_tag is None:
        factions_by_tag = {}
        for fac in dip_hook("all_factions", all_factions)(g):
            for m in fac.get("members") or []:
                factions_by_tag[m] = fac
    fac = factions_by_tag.get(tag)
    if not fac:
        return None
    return {
        "name": fac.get("name"),
        "leader": fac.get("leader"),
        "members": list(fac.get("members") or []),
    }


def _apply_directed_relation(kind, my_id, tag, from_id, to_id, from_tag, to_tag, buckets):
    """按有向/对称关系类型将单条 CRelation 归入对应集合桶。"""
    if kind in ("nap", "war"):
        key = "nap" if kind == "nap" else "war"
        other = to_tag if from_id == my_id else (from_tag if to_id == my_id else None)
        if other and other != tag:
            buckets[key].add(other)
        return
    if to_id == my_id and from_tag != tag:
        if kind == "subject":
            buckets["overlord"] = from_tag
        elif kind == "guarantee":
            buckets["g_by"].add(from_tag)
        elif kind == "mil_access":
            buckets["ma_from"].add(from_tag)
    elif from_id == my_id and to_tag != tag:
        if kind == "subject":
            buckets["subs"].add(to_tag)
        elif kind == "guarantee":
            buckets["g_to"].add(to_tag)
        elif kind == "mil_access":
            buckets["ma_to"].add(to_tag)


def _read_relation_endpoints(p, addr, id2tag):
    """读取单条 CRelation 的起止国家 ID 与 TAG，无效时返回 None。"""
    try:
        from_id = int(p.i32(addr + REL_FROM_OFF))
        to_id = int(p.i32(addr + REL_TO_OFF))
    except Exception:
        return None
    if not from_id or not to_id or from_id == to_id:
        return None
    from_tag = id2tag.get(from_id)
    to_tag = id2tag.get(to_id)
    if not from_tag or not to_tag:
        return None
    return from_id, to_id, from_tag, to_tag


def _populate_win_relations(g, tag, id2tag, out):
    """在 Windows PE 上直读 CDiplomacyStatus+0x20 关系数组并填充到 out。"""
    from domains._shared import _arr
    import combat
    p = g.p
    try:
        c = g.country(tag)
        my_id = int(p.i32(c.ptr + 8))
    except Exception:
        return
    if id2tag is None:
        id2tag = combat._country_id_map(g)
    try:
        dip = p.u64(c.ptr + WIN_CO_DIPLO_STATUS)
        arr = _arr(p, dip, WIN_DS_RELATIONS) if dip else []
    except Exception:
        arr = []

    buckets = {
        "g_by": set(), "g_to": set(), "subs": set(), "nap": set(),
        "ma_from": set(), "ma_to": set(), "war": set(), "overlord": None,
    }
    classify_fn = dip_hook("_classify_relation", _classify_relation)
    for addr in arr:
        if not addr:
            continue
        kind = classify_fn(g, addr)
        if not kind:
            continue
        ends = _read_relation_endpoints(p, addr, id2tag)
        if ends is not None:
            _apply_directed_relation(kind, my_id, tag, *ends, buckets)

    out["guaranteed_by"] = sorted(buckets["g_by"])
    out["guaranteeing"] = sorted(buckets["g_to"])
    out["overlord"] = buckets["overlord"]
    out["subjects"] = sorted(buckets["subs"])
    out["non_aggression_pacts"] = sorted(buckets["nap"])
    out["military_access_from"] = sorted(buckets["ma_from"])
    out["military_access_to"] = sorted(buckets["ma_to"])
    out["at_war_with"] = sorted(buckets["war"])


def country_relations(g, tag, _id2tag=None, _factions_by_tag=None):
    """O(1) 纯只读获取某国的外交关系快照：阵营、保独、宗主/附庸、互不侵犯、军事通行、交战。"""
    tag = str(tag).upper()
    custom = getattr(g, "_mock_relations", None)
    if callable(custom):
        res = custom(tag)
        if res is not None:
            return res
    elif isinstance(custom, dict) and tag in custom:
        return dict(custom[tag])

    out = _empty_relations_snapshot(tag)
    out["faction"] = _resolve_tag_faction(g, tag, _factions_by_tag)

    if sys.platform != "win32":
        try:
            import combat
            out["at_war_with"] = sorted(combat.enemy_tags(g, tag))
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('diplomacy_sub.factions_relations.country_relations', _diag_e)
        return out

    _populate_win_relations(g, tag, _id2tag, out)
    return out


def _collect_friendly_from_rel(rel, out):
    """将外交关系快照中的附庸、宗主与同阵营成员加入不可宣战集合。"""
    if not isinstance(rel, dict):
        return
    for s in rel.get("subjects") or ():
        if s:
            out.add(str(s).upper())
    ov = rel.get("overlord")
    if ov:
        out.add(str(ov).upper())
    fac = rel.get("faction")
    if isinstance(fac, dict):
        for m in fac.get("members") or ():
            if m:
                out.add(str(m).upper())


def non_declarable_friendly_tags(g, tag=None):
    """返回不可直接宣战的己方/友方国家 TAG 集合（本国、己方附庸、宗主国、同阵营盟友）。"""
    me = str(tag or "").upper()
    if not me:
        try:
            me = str(g.player_tag() or "").upper()
        except Exception:
            me = ""
    if not me:
        return set()
    out = {me}
    try:
        rel = dip_hook("country_relations", country_relations)(g, me) or {}
    except Exception:
        rel = {}
    _collect_friendly_from_rel(rel, out)
    return out
