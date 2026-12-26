# -*- coding: utf-8 -*-
"""纯只读状态快照采集与唤醒信号差分器（拆解自原 calling/turnloop.py）。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn

import os

import combat
import offsets_win as _OW

CO_PRODUCTION = _OW.CO_PRODUCTION_STATUS
CO_DEPLOYMENT = _OW.CO_DEPLOYMENT_STATUS
PROD_MIL_LINES = _OW.PS_MIL_LINES
PROD_BLD_LINES = _OW.PS_CONSTRUCTION
DEP_QUEUE = _OW.CO_DEPLOYMENT_QUEUE
DEP_PROGRESS = 0x60
DEP_TARGET = 0x68

DEFAULT_WAIT_MAX_S = 26

ALL_SIGNALS = (
    "focus", "research", "decisions", "events", "production",
    "construction", "deployment", "war", "peace", "wargoal",
    "political_power", "housekeep",
)


def wait_max_seconds():
    """读取全工具链统一的 wait 实时上限（HOI4_WAIT_MAX_S，默认 26s，范围 5..120s）。"""
    raw = os.environ.get("HOI4_WAIT_MAX_S")
    if raw is None or str(raw).strip() == "":
        return DEFAULT_WAIT_MAX_S
    try:
        val = int(float(str(raw).strip()))
    except Exception:
        return DEFAULT_WAIT_MAX_S
    return max(5, min(120, val))


def resolve_wait_timeout(requested=None, default=None, max_s=None):
    """统一计算并回显 wait 工具的有效 timeout_seconds，消除多处硬编码互相截断。"""
    cap = int(wait_max_seconds() if max_s is None else max(5, min(120, int(max_s))))
    base_default = cap if default is None else min(int(default), cap)
    if requested is None:
        val, req_num = base_default, None
    else:
        try:
            req_num = int(float(requested))
            val = req_num
        except Exception:
            req_num, val = None, base_default
    eff = max(5, min(val, cap))
    return {
        "requested": req_num if requested is not None else None,
        "effective": eff,
        "max_s": cap,
        "clamped": bool(req_num is not None and eff != req_num),
    }


def _fx(p, a):
    return p.i64(a) / 1e5


def deployment_status(g):
    """只读统计部署队列中的训练师数量与就绪数量。"""
    from domains._shared import _arr
    p = g.p
    try:
        dep = p.u64(g.player().ptr + CO_DEPLOYMENT)
        q = _arr(p, dep, DEP_QUEUE)
    except Exception:
        return {"queued": 0, "ready": 0}
    ready = 0
    for d in q:
        try:
            prog, target = _fx(p, d + DEP_PROGRESS), _fx(p, d + DEP_TARGET)
            if target > 0 and prog >= target * 0.995:
                ready += 1
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\snapshot.deployment_status', _exc)
    return {"queued": len(q), "ready": ready}


def factory_status(g):
    """检测闲置军工/船坞/民工（优先引擎 CProductionStatus 精确分配口径）。"""
    c = g.player()
    try:
        lines = g.production_lines()
        mil_lines = len(lines)
    except Exception:
        lines, mil_lines = [], 0
    try:
        bld = g.construction_queue()
        bld_lines = len(bld)
        civ_used = sum(int(l.get("factories") or 0) for l in bld)
    except Exception:
        bld_lines = civ_used = 0

    alloc = None
    if hasattr(g, "factory_allocation"):
        try:
            alloc = g.factory_allocation()
        except Exception:
            alloc = None
    if isinstance(alloc, dict) and alloc.get("source") == "engine_production_status":
        civ_total = int(alloc.get("civilian_factories", c.civilian_factories))
        return {
            "military_available": int(alloc["military_available"]),
            "military_requested": int(alloc["military_used"]),
            "military_idle": int(alloc["military_idle"]),
            "naval_available": int(alloc["naval_available"]),
            "naval_requested": int(alloc["naval_used"]),
            "naval_idle": int(alloc["naval_idle"]),
            "naval_repair_dockyards": int(alloc.get("naval_repair_dockyards") or 0),
            "naval_refit_dockyards": int(alloc.get("naval_refit_used") or 0),
            "production_lines": mil_lines,
            "civilian_factories": civ_total,
            "civilian_in_construction": civ_used,
            "construction_queue": bld_lines,
            "civilian_idle": max(0, civ_total - civ_used),
            "civilian_idle_note": "includes consumer-goods and trade-export factories (not all free for construction)",
            "source": "engine_production_status",
        }

    try:
        requested = sum(int(l.get("factories") or 0) for l in lines if l.get("class") == "CMilitaryProductionLine")
        nav_requested = sum(
            int(l.get("factories") or 0) for l in lines
            if l.get("class") in ("CNavalProductionLine", "CShipRefitProductionLine")
        )
    except Exception:
        requested = nav_requested = 0
    avail = c.military_factories
    return {
        "military_available": avail, "military_requested": requested,
        "military_idle": max(0, avail - requested),
        "naval_available": c.naval_dockyards, "naval_requested": nav_requested,
        "naval_idle": max(0, c.naval_dockyards - nav_requested),
        "production_lines": mil_lines,
        "civilian_factories": c.civilian_factories,
        "civilian_in_construction": civ_used,
        "construction_queue": bld_lines,
        "civilian_idle": max(0, c.civilian_factories - civ_used),
        "civilian_idle_note": "includes consumer-goods and trade-export factories (not all free for construction)",
    }


def _snap_focus(g, s):
    try:
        f = g.current_focus()
        s["focus"] = f.get("key") if f else None
    except Exception:
        s["focus"] = None
    try:
        fp = g.focus_progress() or {}
        prog_val = fp.get("progress") if fp.get("progress") is not None else fp.get("raw_0x38")
        s["focus_progress"] = round(float(prog_val or 0.0), 3)
        if fp.get("days_left") is not None:
            s["focus_days_left"] = fp.get("days_left")
        if fp.get("percent") is not None:
            s["focus_percent"] = fp.get("percent")
    except Exception as _exc:
        _diag_warn('autopilot\\turnloop\\snapshot._snap_focus', _exc)


def _snap_wargoals(g, s):
    me = s.get("tag")
    enemies_now = set()
    try:
        src = s["enemies"] if ("enemies" in s and s["enemies"] is not None) else (combat.enemy_tags(g, me) or ())
        enemies_now = {str(x).upper() for x in src if x}
    except Exception as _exc:
        _diag_warn('autopilot\\turnloop\\snapshot._snap_wargoals', _exc)
    non_decl = set(enemies_now)
    try:
        import diplomacy as _dip
        non_decl |= set(_dip.non_declarable_friendly_tags(g, tag=me) or ())
    except Exception as _exc:
        _diag_warn('autopilot\\turnloop\\snapshot._snap_wargoals', _exc)
    try:
        import diplomacy as _dip
        wg_rows, wg_ok = _dip.country_wargoals_fast(g, tag=me, valid_only=True)
        if wg_ok:
            s["wargoals"] = frozenset(
                (str(r.get("target_tag") or "").upper(), str(r.get("wargoal") or "wargoal"))
                for r in (wg_rows or [])
                if r.get("target_tag") and str(r.get("target_tag") or "").upper() not in non_decl
            )
    except Exception as _exc:
        _diag_warn('autopilot\\turnloop\\snapshot._snap_wargoals', _exc)
    try:
        import diplomacy as _dip
        just_rows = _dip.justifying_fast(g, tag=me) or []
        s["justifying"] = frozenset(
            str(r.get("target") or "").upper()
            for r in just_rows
            if r.get("target") and str(r.get("target") or "").upper() not in non_decl
        )
    except Exception as _exc:
        _diag_warn('autopilot\\turnloop\\snapshot._snap_wargoals', _exc)


def _snap_misc_signals(g, s, signals):
    if "research" in signals:
        try:
            slots = g.research_slots()
            s["research"] = tuple(
                (sl.get("researching") or "<busy:%d>" % sl.get("slot", -1))
                if sl.get("slot_busy") else None for sl in slots
            )
            s["research_free"] = sum(1 for sl in slots if not sl.get("slot_busy"))
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\snapshot._snap_misc_signals', _exc)
    if "decisions" in signals:
        try:
            s["decisions"] = frozenset(
                d.get("key") for d in g.decisions(which="visible", rich=True) if d.get("mine", True)
            )
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\snapshot._snap_misc_signals', _exc)
    if "events" in signals:
        try:
            import events_win as _ew
            s["events"] = frozenset(str(r.get("event_id")) for r in (_ew.pending(g) or []) if r.get("event_id"))
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\snapshot._snap_misc_signals', _exc)
    if "production" in signals or "construction" in signals:
        try:
            s["factories"] = factory_status(g)
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\snapshot._snap_misc_signals', _exc)
    if "deployment" in signals:
        try:
            s["deployment"] = deployment_status(g)
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\snapshot._snap_misc_signals', _exc)


def _snap_war_and_housekeep(g, s, signals):
    if "war" in signals or "battles" in signals:
        try:
            s["enemies"] = frozenset(combat.enemy_tags(g))
            recs = combat.combats(g, only_mine=True)
            s["combats"] = len(recs)
            s["combat_provinces"] = frozenset(r["province"] for r in recs)
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\snapshot._snap_war_and_housekeep', _exc)
    if "peace" in signals or "war" in signals:
        try:
            import peacewin as _pw
            s["peace_open"] = bool(_pw.live_conference_readonly(g))
        except Exception:
            s["peace_open"] = False
    if "wargoal" in signals:
        _snap_wargoals(g, s)
    if "political_power" in signals:
        try:
            s["political_power"] = g.player().political_power
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\snapshot._snap_war_and_housekeep', _exc)
    if "housekeep" in signals:
        try:
            slots, fs = g.research_slots(), factory_status(g)
            s["housekeep"] = {
                "empty_research": sum(1 for x in slots if not x.get("slot_busy")),
                "focus": (g.current_focus() or {}).get("key"),
                "pp": g.player().political_power,
                "military_idle": fs.get("military_idle", 0),
                "construction_queue": fs.get("construction_queue", 0),
                "unassigned": len(g.unassigned_divisions()),
            }
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\snapshot._snap_war_and_housekeep', _exc)


def snapshot(g, signals=ALL_SIGNALS):
    """纯只读采集全部被监视信号的当前值。"""
    s = {"date": None, "tag": None}
    try:
        _d = g.date()
        s["date"] = _d.get("text")
        s["date_raw"] = _d.get("raw")
    except Exception:
        try:
            s["date_raw"] = g.date_raw()
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\snapshot.snapshot', _exc)
    try:
        s["tag"] = g.player_tag()
    except Exception:
        return s
    if "focus" in signals:
        _snap_focus(g, s)
    _snap_misc_signals(g, s, signals)
    _snap_war_and_housekeep(g, s, signals)
    return s


def _diff_wargoals_and_war(prev, cur, wake_on_battle):
    out = []
    if "enemies" in prev and "enemies" in cur:
        fresh, ended = cur["enemies"] - prev["enemies"], prev["enemies"] - cur["enemies"]
        if fresh:
            out.append("WAR: %s" % ", ".join(sorted(fresh)))
        if ended:
            out.append("war ended: %s" % ", ".join(sorted(ended)))
    if cur.get("peace_open") and not prev.get("peace_open"):
        out.append("peace conference opened")

    fresh_cb_targets = set()
    if "wargoals" in prev and "wargoals" in cur:
        for tgt, wg_name in sorted(cur["wargoals"] - prev["wargoals"]):
            fresh_cb_targets.add(tgt)
            out.append("wargoal ready (CB available): %s (%s)" % (tgt, wg_name))
    if "justifying" in prev and "justifying" in cur:
        cur_wg_targets = {tgt for tgt, _wg in (cur.get("wargoals") or ())}
        cur_enemies = cur.get("enemies") or frozenset()
        for tgt in sorted(prev["justifying"] - cur["justifying"]):
            if tgt in cur_wg_targets:
                if tgt not in fresh_cb_targets:
                    out.append("justification completed -> CB ready: %s" % tgt)
            elif tgt not in cur_enemies:
                out.append("JUSTIFY_LOST: justification against %s ended without producing a wargoal" % tgt)
    if wake_on_battle and "combat_provinces" in prev and "combat_provinces" in cur:
        fresh = cur["combat_provinces"] - prev["combat_provinces"]
        if fresh:
            out.append("new battle: %s" % ", ".join(str(x) for x in sorted(fresh)[:5]))
    return out


def wake_reasons(prev, cur, pp_threshold=None, wake_on_battle=False):
    """比对前后两帧快照，返回值得唤醒模型的信号变更列表。"""
    if not prev or not cur:
        return []
    if prev.get("tag") != cur.get("tag"):
        return ["played country changed: %s -> %s" % (prev.get("tag"), cur.get("tag"))]

    out = []
    if "focus" in prev and "focus" in cur and prev["focus"] != cur["focus"]:
        out.append("focus finished/changed: %s -> %s" % (prev["focus"], cur["focus"]))
    if "research" in prev and "research" in cur:
        done = [t for t in prev["research"] if t and t not in cur["research"]]
        if done:
            out.append("research finished: %s" % ", ".join(done))
        if cur.get("research_free", 0) > prev.get("research_free", 0):
            out.append("research slot freed (%d free)" % cur["research_free"])
    if "decisions" in prev and "decisions" in cur:
        fresh = cur["decisions"] - prev["decisions"]
        if fresh:
            out.append("new decision: %s" % ", ".join(sorted(fresh)[:5]))
    if "events" in prev and "events" in cur:
        fresh_ev = cur["events"] - prev["events"]
        if fresh_ev:
            out.append("new event: %s" % ", ".join(sorted(fresh_ev)[:5]))

    pf, cf = prev.get("factories"), cur.get("factories")
    if pf and cf:
        if cf["military_idle"] > 0 and cf["military_idle"] > pf["military_idle"]:
            out.append("idle military factories: %d" % cf["military_idle"])
        if cf["construction_queue"] == 0 and pf["construction_queue"] > 0:
            out.append("construction queue empty (%d civilian factories idle)" % cf["civilian_factories"])
    pd, cd = prev.get("deployment"), cur.get("deployment")
    if pd and cd and cd["ready"] > pd["ready"]:
        out.append("divisions ready to deploy: %d" % cd["ready"])

    out.extend(_diff_wargoals_and_war(prev, cur, wake_on_battle))
    if pp_threshold is not None and cur.get("political_power") is not None:
        if cur["political_power"] >= pp_threshold > (prev.get("political_power") or 0):
            out.append("political power reached %d" % cur["political_power"])
    return out


def _public(s):
    """将快照转为 JSON 友好格式（frozenset -> 排序列表 + 计数）。"""
    out = {}
    for k, v in s.items():
        if isinstance(v, (frozenset, set)):
            out[k] = sorted(v)[:20]
            out[k + "_count"] = len(v)
        elif isinstance(v, tuple):
            out[k] = list(v)
        else:
            out[k] = v
    return out
