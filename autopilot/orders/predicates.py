# -*- coding: utf-8 -*-
"""Standing Orders 显式谓词树校验/求值与纯只读上下文采集。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn

from predicates import (
    _ATOMIC_EVALS,
    _PRED_ATOMIC_SPECS,
    _PRED_COMPOUND_KEYS,
    _check_date_tuple,
    _date_ymd,
    _opt_ge,
    _opt_lt,
    _validate_atomic_pred,
    eval_predicate,
    validate_predicate,
)
from .registry import CORE_LAW_SLOTS, hook

_PREDICATE_REEXPORTS = (
    _ATOMIC_EVALS, _PRED_ATOMIC_SPECS, _PRED_COMPOUND_KEYS, _check_date_tuple,
    _date_ymd, _opt_ge, _opt_lt, _validate_atomic_pred, eval_predicate, validate_predicate,
)


def _safe_date_default(g):
    try:
        d = g.date() or {}
        if isinstance(d, dict):
            return {
                "year": int(d.get("year") or 1936), "month": int(d.get("month") or 1),
                "day": int(d.get("day") or 1), "raw": d.get("raw"), "text": d.get("text"),
            }
    except Exception as _exc:
        _diag_warn('autopilot\\orders\\predicates._safe_date_default', _exc)
    try:
        raw = g.date_raw()
    except Exception:
        raw = None
    return {"year": 1936, "month": 1, "day": 1, "raw": raw, "text": None}


def _safe_get(fn, default):
    try:
        v = fn()
        return default if v is None else v
    except Exception:
        return default


def _read_xp_map(summary, c):
    xp_map = summary.get("experience") if isinstance(summary.get("experience"), dict) else None
    if xp_map is None and c is not None:
        raw_xp = getattr(c, "experience", None)
        if callable(raw_xp):
            raw_xp = _safe_get(raw_xp, None)
        if isinstance(raw_xp, dict):
            xp_map = raw_xp
    xp_map = xp_map or {}
    return (
        float(xp_map["army"]) if xp_map.get("army") is not None else None,
        float(xp_map["navy"]) if xp_map.get("navy") is not None else None,
        float(xp_map["air"]) if xp_map.get("air") is not None else None,
    )


def _read_country_num(summary, c, attr, key, default=0.0):
    v = summary.get(key)
    if v is None and c is not None:
        v = getattr(c, attr, None)
        if callable(v):
            v = _safe_get(v, None)
    return default if v is None else v


def _read_div_count(g, my_tag):
    try:
        return int((g.divisions(my_tag, limit=1) or {}).get("count") or 0)
    except Exception:
        return _safe_get(lambda: int((g.armies(my_tag) or {}).get("count") or 0), 0)


def collect_context(g, tag=None):
    """纯只读采集 Standing Orders 评估所需的全量轻量上下文（0 注入）。"""
    d = hook("_safe_date", _safe_date_default)(g)
    c = _safe_get(lambda: g._c(tag) if hasattr(g, "_c") else g.player(), None)
    my_tag = getattr(c, "tag", None) or tag or _safe_get(lambda: g.player_tag(), None) or "GER"
    summary = _safe_get(lambda: c.summary() or {}, {}) if (c is not None and hasattr(c, "summary")) else {}
    fac = _safe_get(
        lambda: __import__("autopilot.turnloop.loop", fromlist=["factory_status"]).factory_status(g) or {},
        {},
    )
    enemies = {str(x).upper() for x in _safe_get(lambda: __import__("combat").enemy_tags(g, my_tag) or (), ())}
    pol = _safe_get(lambda: g.politics(my_tag) or {}, {})
    cf = _safe_get(lambda: g.current_focus(my_tag), None)
    cur_focus = cf.get("key") if isinstance(cf, dict) else cf
    army_xp, navy_xp, air_xp = _read_xp_map(summary, c)
    pp_val = pol.get("political_power")
    if pp_val is None:
        pp_val = _read_country_num(summary, c, "political_power", "political_power", 0.0)
    pp_daily = summary.get("political_power_daily")
    wt = _safe_get(lambda: g.world_tension(), None) if hasattr(g, "world_tension") else None

    return {
        "tag": str(my_tag).upper(),
        "date": d.get("text"), "date_raw": d.get("raw"),
        "date_ymd": (d["year"], d["month"], d["day"]),
        "year": d["year"], "month": d["month"], "day": d["day"],
        "political_power": float(pp_val or 0.0),
        "political_power_daily": float(pp_daily) if pp_daily is not None else None,
        "stability": _read_country_num(summary, c, "stability", "stability", None),
        "war_support": _read_country_num(summary, c, "war_support", "war_support", None),
        "manpower": float(_read_country_num(summary, c, "manpower", "manpower", 0.0) or 0.0),
        "fuel": _read_country_num(summary, c, "fuel", "fuel", None),
        "army_xp": army_xp, "navy_xp": navy_xp, "air_xp": air_xp,
        "civ_total": int(fac["civilian_factories"] if fac.get("civilian_factories") is not None else _read_country_num(summary, c, "civilian_factories", "civilian_factories", 0)),
        "mil_total": int(fac["military_available"] if fac.get("military_available") is not None else _read_country_num(summary, c, "military_factories", "military_factories", 0)),
        "mil_idle": int(fac.get("military_idle") or 0),
        "dock_total": int(fac["naval_available"] if fac.get("naval_available") is not None else _read_country_num(summary, c, "naval_dockyards", "naval_dockyards", 0)),
        "dock_idle": int(fac.get("naval_idle") or 0),
        "construction_queue_len": int(fac.get("construction_queue") or 0),
        "at_war": bool(enemies), "enemies": enemies,
        "ruling_ideology": pol.get("ruling_ideology"),
        "active_ideas": set(pol.get("active_ideas") or ()),
        "current_focus": cur_focus,
        "completed_focuses": set(_safe_get(lambda: g.completed_focuses(my_tag) or (), ())),
        "researched": set(_safe_get(lambda: g.researched(my_tag) or (), ())),
        "research_slots": _safe_get(lambda: g.research_slots(my_tag) or [], []),
        "divisions": _read_div_count(g, my_tag),
        "world_tension": wt,
    }


def _extract_core_laws(active_ideas):
    """从当前 active_ideas 中提取经济 / 征兵 / 贸易三大核心法案，用于检测外部变动。"""
    cat = _safe_get(lambda: __import__("advisors").load_ideas_catalog(), {})
    out = {}
    for k in sorted(active_ideas or ()):
        meta = cat.get(k)
        if meta and meta.get("slot") in CORE_LAW_SLOTS:
            out[meta["slot"]] = k
    return out
