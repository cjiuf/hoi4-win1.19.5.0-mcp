# -*- coding: utf-8 -*-
"""战争借口解析、活动州数组修复、正当化报价与发起辅助逻辑（拆自 diplomacy_war.py）。"""
from __future__ import annotations

import struct
import sys

from ._shared import CO_STATES, ST_ID, _arr, item_name


def pick_target_state_id(g, target_tag):
    """选取目标国第一个有效州 ID（供调用方未指定州时兜底）。"""
    try:
        for st in _arr(g.p, g.country(target_tag).ptr, CO_STATES):
            sid = g.p.i32(st + ST_ID)
            if sid > 0:
                return sid
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return None


def ensure_wargoal_state_array(g, activity, state_id=None):
    """确保 CTimedWargoalActivity 持有非空州数组，防止完成提示读取 [-4] 崩在 +0xB2E62E。"""
    if not activity:
        return {"ok": False, "why": "no activity"}
    p = g.p
    raw = activity.get("ptr")
    try:
        a = int(raw, 16) if isinstance(raw, str) else int(raw)
    except (ValueError, TypeError):
        return {"ok": False, "why": "unreadable activity pointer"}
    try:
        size = p.i32(a + 0x74)
        cap = p.i32(a + 0x70)
        data = p.u64(a + 0x68)
    except Exception as e:
        return {"ok": False, "why": "read failed: %r" % (e,)}
    if size > 0 and 0x10000000000 < data < 0x7F0000000000:
        return {"ok": True, "repaired": False, "size": size, "capacity": cap}
    if state_id is None:
        return {
            "ok": False, "repaired": False, "size": size,
            "why": "state array is empty and no state id was available",
        }
    import cmdwin as _cw

    buf = _cw.alloc(g, 16)
    p.write(buf, struct.pack("<i", int(state_id)))
    p.write(a + 0x68, struct.pack("<Q", buf))
    p.write(a + 0x70, struct.pack("<i", 1))
    p.write(a + 0x74, struct.pack("<i", 1))
    return {
        "ok": True, "repaired": True, "size": p.i32(a + 0x74),
        "capacity": p.i32(a + 0x70), "data": hex(buf), "state": int(state_id),
        "reason": (
            "PE engine creates CTimedWargoalActivity with an empty state array; "
            "populated target state_id to prevent completion AV at hoi4.exe+0xB2E62E"
        ),
    }


def _extract_wg_name(p, it):
    nm = item_name(p, it + 0x18)
    if nm and 2 < len(nm) < 48:
        return nm
    for off in range(0, 0x120, 8):
        v2 = item_name(p, it + off)
        if v2 and v2.isprintable() and 2 < len(v2) < 48 and not v2.startswith("/"):
            return v2
    return None


def win_wargoal_types_map(g):
    """Windows 1.19.5.0 纯只读构建 {wargoal_name: CWarGoalType*} 映射并按 (pid, base) 缓存。"""
    p = getattr(g, "p", None)
    key = (getattr(p, "pid", None), getattr(p, "base", None))
    cached = getattr(g, "_win_wgt_cache", None)
    if getattr(g, "_win_wgt_cache_key", None) == key and cached:
        return cached
    found = {}
    try:
        db = g.oi.singleton("CWarGoalDatabase") if hasattr(g, "oi") else None
        if db:
            for it in _arr(p, db, 0x40):
                nm = _extract_wg_name(p, it)
                if nm and nm not in found:
                    found[nm] = it
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        found = {}
    if not found and hasattr(g, "win_scan_class"):
        try:
            for it in (g.win_scan_class("CWarGoalType") or ()):
                nm = _extract_wg_name(p, it)
                if nm and nm not in found:
                    found[nm] = it
        except (OSError, ValueError, TypeError, AttributeError):
            found = {}
    if found:
        g._win_wgt_cache_key = key
        g._win_wgt_cache = found
    return found


def resolve_wargoal_type(g, wargoal, target_tag=None):
    """解析宣战理由类型指针，返回 (ptr, valid_names, explicit_missing)。"""
    wg = str(wargoal or "").strip()
    if not wg:
        return 0, [], True
    wmap = g._win_wargoal_types_map() if sys.platform == "win32" else {}
    if wg in wmap:
        return int(wmap[wg]), sorted(wmap.keys()), False
    try:
        ptr = int(g.resolve("wargoal:" + wg, target_tag) or 0)
        if ptr:
            return ptr, sorted(wmap.keys()), False
    except KeyError:
        return 0, sorted(wmap.keys()), True
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
        ptr = 0
    if wmap:
        return 0, sorted(wmap.keys()), True
    if wg != "take_state":
        return 0, ["take_state", "take_claimed_state", "take_core_state", "topple_government"], True
    return 0, [], False


def _justify_dry_run(g, target_tag, wargoal, states, wgt):
    try:
        q = g.wargoal_quote(target_tag, wargoal, states)
    except Exception:
        q = {}
    pp = q.get("current_pp")
    need = q.get("estimated_upfront_pp", q.get("estimated_total_pp"))
    return {
        "ok": True, "dry_run": True, "posted": 0,
        "target": target_tag, "wargoal": wargoal,
        "wargoal_type_ptr": hex(wgt) if wgt else None,
        "wargoal_valid": True,
        "political_power": pp,
        "estimated_upfront_pp": need,
        "estimated_total_pp": q.get("estimated_total_pp"),
        "estimated_pp_shortfall": q.get("estimated_pp_shortfall"),
        "estimated_can_justify_now": q.get("estimated_can_justify_now"),
        "would_refuse": None if (pp is None or need is None) else bool(pp < float(need)),
        "quote": q,
        "note": "dry_run: no command built or posted",
    }


def _check_justify_guards(g, diplomacy, target_tag, wargoal, states, force):
    try:
        for j in diplomacy.justifying(g):
            if j.get("source_class") == "CTimedWargoalActivity" and str(j.get("target") or "").upper() == str(target_tag).upper():
                return None, {
                    "ok": False, "blocked_by": "already_justifying",
                    "error": "already justifying a war goal against %s" % target_tag,
                    "justifying": j,
                }
    except Exception:
        j = None
    try:
        q = g.wargoal_quote(target_tag, wargoal, states)
    except Exception:
        q = {}
    try:
        pp = int(g.player().political_power)
    except Exception:
        pp = None
    need = q.get("estimated_upfront_pp", q.get("estimated_total_pp"))
    if need is not None and pp is not None and pp < float(need):
        if not force:
            return None, {
                "ok": False, "blocked_by": "political_power",
                "error": (
                    "justifying against %s requires about %.0f upfront political "
                    "power (%s days x %.2f/day estimate) and you have %d. "
                    "The game's UI refuses starting without enough PP; the raw "
                    "command channel does not and drives PP negative (measured: -36), "
                    "in addition to daily %.2f PP drain while running. "
                    "Wait for PP, pick a cheaper goal, or pass force=true to override."
                    % (
                        target_tag, float(need), q.get("estimated_days"),
                        float(q.get("daily_pp_drain") or 0), pp,
                        float(q.get("daily_pp_drain") or 0),
                    )
                ),
                "political_power": pp, "estimated_upfront_pp": need,
                "estimated_pp_shortfall": round(max(0.0, float(need) - float(pp)), 1),
                "required_pp": need,
                "force_hint": "pass force=true to bypass the estimated upfront PP guard",
                "quote": q,
            }
        warn = (
            "force=true: PP %d is below estimated upfront ~%.0f PP; "
            "engine will deduct PP upfront (may go negative) and pause if PP < %.2f/day"
            % (pp, float(need), float(q.get("daily_pp_drain") or 0.2))
        )
        return warn, None
    return None, None


def _find_target_activity(g, diplomacy, target_tag):
    tgt_u = str(target_tag).upper()
    try:
        for item in diplomacy.justifying(g):
            if item.get("source_class") != "CTimedWargoalActivity":
                continue
            if str(item.get("target") or "").upper() == tgt_u:
                return item
    except Exception:
        return None
    return None


def _poll_and_repair_activity(g, diplomacy, target_tag):
    mine = None
    repaired = None
    for _ in range(10):
        g._settle(0.35)
        mine = _find_target_activity(g, diplomacy, target_tag)
        if mine:
            break
    if mine and int(mine.get("states_in_activity") or 0) <= 0:
        try:
            repaired = g.ensure_wargoal_state_array(mine, g._pick_target_state_id(target_tag))
        except Exception as exc:
            repaired = {"ok": False, "why": repr(exc)}
        if repaired and repaired.get("ok"):
            mine = _find_target_activity(g, diplomacy, target_tag) or mine
    if mine and mine.get("ptr"):
        diplomacy.track_activity_ptr(g, mine["ptr"])
    return mine, repaired


def justify_wargoal(g, target_tag, wargoal="take_state", states=None, dry_run=False, force=False, tag=None):
    """发起战争借口正当化（含 wargoal 类型校验、防负 PP 护栏与空州数组自动修复）。"""
    import diplomacy

    _ = tag
    if sys.platform != "win32":
        raise NotImplementedError("justify_wargoal requires Windows PE 1.19.5.0")
    wgt, valid_wgs, wg_missing = g._resolve_wargoal_type(wargoal, target_tag)
    if wg_missing:
        return {
            "ok": False, "dry_run": bool(dry_run), "posted": 0,
            "blocked_by": "unknown_wargoal", "target": target_tag,
            "wargoal": wargoal, "wargoal_type_ptr": None,
            "valid_wargoals": valid_wgs, "suggested_wargoal": "take_state",
            "error": (
                "unknown wargoal type %r (not found in CWarGoalDatabase). "
                "Use 'take_state' for standard diplomatic justification "
                "(available: %s). Nothing was posted."
                % (wargoal, ", ".join(valid_wgs) if valid_wgs else "take_state")
            ),
        }
    if dry_run:
        return _justify_dry_run(g, target_tag, wargoal, states, wgt)
    warn, blocked = _check_justify_guards(g, diplomacy, target_tag, wargoal, states, force)
    if blocked is not None:
        return blocked
    import cmdwin

    c = g._c(target_tag)
    r = cmdwin.justify_wargoal(g, c.tag_id, wgt, seconds=0.05)
    g._settle(0.6)
    mine, repaired = _poll_and_repair_activity(g, diplomacy, target_tag)
    ok_final = bool(r.get("ok")) and (mine is not None)
    out = {
        "ok": ok_final, "posted": r.get("posted"), "warning": warn,
        "target": target_tag, "target_id": c.tag_id, "wargoal": wargoal,
        "wargoal_type_ptr": hex(wgt) if wgt else None,
        "action": hex(r.get("act") or 0), "cmd": hex(r.get("cmd") or 0),
        "started": mine, "verified": mine is not None,
        "wargoal_state_repaired": repaired,
        "note": None if mine else (
            "command was posted but no CTimedWargoalActivity appeared; "
            "check hoi4_inspect(topic='war_readiness', target=%r) and ensure wargoal='take_state' "
            "and game clock can advance" % target_tag
        ),
    }
    if not ok_final and mine is None:
        out["blocked_by"] = "justification_not_started"
        out["error"] = (
            "justify_wargoal(%s, wargoal=%r) posted command but engine did not create "
            "a CTimedWargoalActivity (check war_readiness, target legality, world tension, or wargoal type)"
            % (target_tag, wargoal)
        )
    return out


def wargoal_quote(g, target_tag, wargoal="take_state", states=None, tag=None):
    """纯只读静态模型估算战争借口正当化所需 PP 与天数。"""
    import diplomacy as _D

    if sys.platform != "win32":
        raise NotImplementedError("wargoal_quote requires Windows PE 1.19.5.0")
    try:
        src = tag or g.player().tag
        _c = g.country(src)
        cur_pp = _c.political_power
        g.country(target_tag)
        acts = [
            x for x in _D.justifying_fast(g, tag=src)
            if x.get("from") == src and x.get("source_class") == "CTimedWargoalActivity"
        ]
        concurrent = len(acts)
        state_ids = [int(x) for x in (states or [])]
        if not state_ids and wargoal in _D.WARGOAL_NEEDS_STATES:
            state_ids = [s["id"] for s in g.states(target_tag)[:1]] if hasattr(g, "states") else [0]
        days = _D._estimate_days(max(1, len(state_ids)), concurrent)
        total_pp = round(days * _D.WARGOAL_DAILY_PP, 1)
        est_shortfall = round(max(0.0, float(total_pp) - float(cur_pp)), 1) if cur_pp is not None else None
        est_can_now = bool(float(cur_pp) >= float(total_pp)) if cur_pp is not None else None
        return {
            "ok": True, "mode": "pe-static-estimate",
            "source": src, "target": target_tag, "wargoal": wargoal,
            "states": state_ids, "current_pp": cur_pp,
            "required_pp": None, "pp_shortfall": None,
            "estimated_upfront_pp": total_pp,
            "estimated_pp_shortfall": est_shortfall,
            "estimated_can_justify_now": est_can_now,
            "justify_gate_note": (
                "hoi4_justify_wargoal defaults to guarding against negative PP using "
                "estimated_upfront_pp (~%.1f PP, matching game UI upfront check); "
                "pass force=true to override" % total_pp
            ),
            "required_pp_note": (
                "engine-exact PP threshold unavailable on PE: writing political power and calling "
                "the diplomatic validator both crash hoi4.exe (crashes #6/#7, 2026-11-16); "
                "use estimated_upfront_pp / estimated_can_justify_now"
            ),
            "can_justify_now": None,
            "can_justify_now_note": (
                "validator 0x11C2420 is fatal on this build; see estimated_can_justify_now "
                "for the static PP check used by hoi4_justify_wargoal"
            ),
            "allowed_by_rules": None, "daily_pp_drain": _D.WARGOAL_DAILY_PP,
            "concurrent_justifications": concurrent, "estimated_days": days,
            "estimated_completion_date": _D._add_game_days(g, days),
            "estimated_total_pp": total_pp,
            "estimate_source": (
                "00_invasion.txt: 200 base + 50/extra state, x1.5 per concurrent justification; "
                "0.2 PP/day (unmodified base; exact duration appears in CTimedWargoalActivity once started)"
            ),
            "note": "pure-read estimate; nothing was written or posted",
        }
    except Exception as e:
        return {
            "ok": False, "unsupported_on_windows": True,
            "error": "PE static quote failed: %s" % e,
            "target": target_tag, "wargoal": wargoal,
        }
