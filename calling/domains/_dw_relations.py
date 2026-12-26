# -*- coding: utf-8 -*-
"""外交关系、阵营、贸易路线与战争状态辅助逻辑（拆自 diplomacy_war.py）。"""
from __future__ import annotations

import sys

from ._shared import (
    CO_RELATIONS_ARR,
    CO_TRADE_ROUTES,
    FACTION_MEMBERS,
    REL_INDEX,
    _arr,
    _count,
    item_name,
)


def relations(g, tag=None, limit=60):
    """读取与各国的外交关系指针列表。"""
    p = g.p
    c = g._c(tag)
    g._load_tags()
    idx_to_tag = {}
    for tid, t in enumerate(g._tags):
        if t and t != "---":
            idx_to_tag[g._tag2idx[tid]] = t
    if sys.platform == "win32":
        dip = p.u64(c.ptr + g.WIN_CO_DIPLO_STATUS)
        rows = _arr(p, dip, g.WIN_DIPLO_RELATIONS_OFF) if dip else []
    else:
        rows = _arr(p, c.ptr, CO_RELATIONS_ARR)
    out = []
    for i, r in enumerate(rows):
        t = idx_to_tag.get(i)
        if not t:
            continue
        idx = i if sys.platform == "win32" else p.i32(r + REL_INDEX)
        out.append({"tag": t, "ptr": hex(r), "index": idx})
        if len(out) >= limit:
            break
    return out


def faction_objects(g):
    """枚举活体 NFactions::CFaction 对象（Windows 优先 O(1) 直读 CFactionSystem）。"""
    if sys.platform == "win32":
        try:
            p = g.p
            gs = g.gamestate
            if gs:
                fs = p.u64(gs + 0x3F8)
                if fs and 0x10000 < fs < 0x7FFFFFFFFFFF:
                    arr = _arr(p, fs, 0x20)
                    valid = [x for x in arr if 0x10000 < x < 0x7FFFFFFFFFFF]
                    if len(valid) == len(arr) and len(arr) <= 128:
                        return valid
        except (OSError, ValueError, TypeError, AttributeError):
            valid = []
    pid = g.p.pid
    cache = getattr(g, "_faction_objects_cache", None)
    if cache and cache[0] == pid:
        return cache[1]
    hits = g.win_scan_class("CFaction")
    g._faction_objects_cache = (pid, hits)
    return hits


def faction_ptr(g, tag=None):
    """返回国家所属 CFaction 指针，未入阵营返回 0。"""
    p = g.p
    c = g._c(tag)
    if sys.platform != "win32":
        cache = getattr(g, "_faction_ptr_cache", None)
        key = (p.pid, c.tag)
        if cache and cache[0] == key:
            return cache[1]
    found = 0
    for f in g._faction_objects():
        try:
            if c.ptr in _arr(p, f, FACTION_MEMBERS):
                found = f
                break
        except (OSError, ValueError, TypeError):
            continue
    if sys.platform != "win32":
        g._faction_ptr_cache = ((p.pid, c.tag), found)
    return found


def faction(g, tag=None):
    p = g.p
    f = g._faction_ptr(tag)
    if not f:
        return None
    nm = None
    for off in range(0, 0x200, 8):
        s = item_name(p, f + off)
        if s and s.isprintable() and 2 < len(s) < 48 and " " not in s[:1]:
            nm = s
            break
    members = []
    for m in _arr(p, f, FACTION_MEMBERS):
        cc = g.country_by_ptr(m)
        members.append(cc.tag if cc else hex(m))
    leader = 0
    try:
        leader = p.u64(f + FACTION_MEMBERS - 8)
    except (OSError, ValueError, TypeError):
        leader = 0
    lc = g.country_by_ptr(leader) if leader else None
    return {
        "ptr": hex(f),
        "name": nm,
        "class": g.oi.class_of(f),
        "members": members,
        "leader": lc.tag if lc else (members[0] if members else None),
    }


def faction_members(g, tag=None):
    info = g.faction(tag)
    if not info:
        return {"faction": None, "members": []}
    return {
        "faction": info.get("name"),
        "leader": info.get("leader"),
        "members": info.get("members") or [],
    }


def create_trade(g, partner, resource, amount=None, factories=None, tag=None, dry_run=False):
    """建立、调整或取消资源进口贸易协定（PE 1.19.5.0 原生 CCreateTradeCommand）。"""
    if sys.platform != "win32":
        return {"ok": False, "error": "create_trade is currently implemented on Windows PE 1.19.5.0"}
    if amount is None:
        amount = int(factories) * 8 if factories is not None else 8
    import trade_win as TW

    return TW.create_trade(
        g,
        exporter_tag=partner,
        resource=resource,
        amount=int(amount),
        importer_tag=tag,
        dry_run=bool(dry_run),
    )


def trade_routes(g, tag=None, limit=40, world=False):
    """读取本国或全球进出口贸易路线。"""
    if sys.platform == "win32":
        import trade_win as TW

        try:
            lim = int(limit or 40)
            if world:
                rows = TW.world_trades(g)
                return {
                    "ok": True, "available": True, "world": True,
                    "count": len(rows), "returned": min(len(rows), lim),
                    "routes": rows[:lim], "resource_index_order": TW.RESOURCE_NAMES,
                }
            c = g._c(tag)
            info = TW.country_trades(g, tag)
            exp, imp = info["exports"], info["imports"]
            net = {}
            for r in exp:
                net[r["resource"]] = net.get(r["resource"], 0) - r["amount"]
            for r in imp:
                net[r["resource"]] = net.get(r["resource"], 0) + r["amount"]
            return {
                "ok": True, "available": True, "country": c.tag,
                "export_count": len(exp), "import_count": len(imp),
                "export_units": round(sum(r["amount"] for r in exp), 2),
                "import_units": round(sum(r["amount"] for r in imp), 2),
                "net": {k: round(v, 2) for k, v in sorted(net.items())},
                "exports": exp[:lim], "imports": imp[:lim],
                "truncated": len(exp) > lim or len(imp) > lim,
                "scanned_countries": info["scanned_countries"],
                "direction_note": (
                    "a deal is stored on the SUPPLIER's side only; `exports` is read, "
                    "`imports` is derived by scanning every other country's export book"
                ),
                "resource_index_order": TW.RESOURCE_NAMES,
            }
        except Exception as e:
            return {"ok": False, "available": False, "routes": [], "error": "%s: %s" % (type(e).__name__, e)}
    p = g.p
    out = [{"ptr": hex(r), "class": g.oi.class_of(r)} for r in _arr(p, g._c(tag).ptr, CO_TRADE_ROUTES)[:limit]]
    return {"count": _count(p, g._c(tag).ptr, CO_TRADE_ROUTES), "routes": out}


def wars(g, tag=None):
    """纯只读战争状态与参战师数汇总。"""
    import combat

    c = g._c(tag)
    enemies = combat.enemy_tags(g, c.tag)
    try:
        recs = combat.combats(g, only_mine=True, me=c.tag)
    except Exception:
        recs = []
    mine = sum((r.get("us") or {}).get("front") or 0 for r in recs)
    return {
        "at_war": bool(enemies),
        "enemies": enemies,
        "active_combats": len(recs),
        "divisions_in_combat": mine,
        "active_combats_source": "combat.combats(only_mine=True, me=%s)" % c.tag,
        "armies_in_combat": None,
        "armies_in_combat_note": (
            "CCountry+0x12F0 is dead on the PE build (0 for ITA/ETH while they had 6/1 divisions "
            "fighting); use divisions_in_combat"
        ),
    }


def diplomatic_action_info(g):
    """返回外交动作类列表与收件箱命令说明。"""
    cls_info = g.diplomatic_action_classes() or {}
    actions = cls_info.get("actions")
    if actions is None:
        actions = cls_info.get("classes") or []
    try:
        incoming = g.command_help("CIncomingDiplomaticActionActingCommand")
    except Exception as e:
        incoming = {"error": repr(e)}
    out = {
        "ok": bool(cls_info.get("ok", True)),
        "count": len(actions),
        "actions": actions,
        "how": (
            "CDiplomaticActionCommand carries a CDiplomaticAction at +0x28. "
            "These are polymorphic structures of 0x90+ bytes containing embedded sub-objects; "
            "generic diplomatic actions are not wrapped on Windows (use hoi4_justify_wargoal / "
            "hoi4_declare_war). To answer incoming diplomatic offers, "
            "CIncomingDiplomaticActionActingCommand can be used."
        ),
        "incoming_command": incoming,
    }
    if cls_info.get("source"):
        out["source"] = cls_info["source"]
    if cls_info.get("note"):
        out["note"] = cls_info["note"]
    return out
