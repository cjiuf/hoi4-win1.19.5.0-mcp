# -*- coding: utf-8 -*-
"""Standing Orders 显式谓词树校验/求值与纯只读上下文采集。"""
from __future__ import annotations

from .registry import CORE_LAW_SLOTS, hook

_PRED_ATOMIC_SPECS = {
    "always": "bool", "at_war": "bool",
    "date_ge": "date_tuple", "date_lt": "date_tuple",
    "civ_ge": "nonneg_int", "civ_lt": "nonneg_int",
    "mil_ge": "nonneg_int", "mil_lt": "nonneg_int",
    "dock_ge": "nonneg_int",
    "pp_ge": "number", "pp_lt": "number",
    "war_support_ge": "unit_float", "stability_ge": "unit_float", "world_tension_ge": "unit_float",
    "manpower_ge": "nonneg_int", "manpower_lt": "nonneg_int",
    "divisions_ge": "nonneg_int", "divisions_lt": "nonneg_int",
    "fuel_ge": "number", "fuel_lt": "number",
    "army_xp_ge": "number", "navy_xp_ge": "number", "air_xp_ge": "number",
    "focus_completed": "str", "tech_researched": "str",
    "idea_active": "str", "enemy_exists": "str",
}
_PRED_COMPOUND_KEYS = frozenset({"all", "any", "not"})


def _check_date_tuple(val):
    if not isinstance(val, (list, tuple)) or len(val) not in (2, 3):
        return False
    if not all(isinstance(x, int) and not isinstance(x, bool) for x in val):
        return False
    yr, mo = val[0], val[1]
    day = val[2] if len(val) == 3 else 1
    return (1900 <= yr <= 2100) and (1 <= mo <= 12) and (1 <= day <= 31)


def _validate_atomic_pred(kind, key, val, path, errors, warnings, observable_tension):
    if kind == "bool" and not isinstance(val, bool):
        errors.append("%s.%s 必须是布尔值" % (path, key))
    elif kind == "date_tuple" and not _check_date_tuple(val):
        errors.append("%s.%s 必须是 [year, month] 或 [year, month, day] 合法日期数组" % (path, key))
    elif kind == "nonneg_int" and (isinstance(val, bool) or not isinstance(val, int) or val < 0):
        errors.append("%s.%s 必须是非负整数" % (path, key))
    elif kind == "number" and (isinstance(val, bool) or not isinstance(val, (int, float))):
        errors.append("%s.%s 必须是数值" % (path, key))
    elif kind == "unit_float":
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not (0.0 <= float(val) <= 1.0):
            errors.append("%s.%s 必须是 0.0..1.0 之间的小数（例如 25%% 请写 0.25）" % (path, key))
        elif key == "world_tension_ge" and not observable_tension:
            warnings.append(
                "%s.world_tension_ge: 当前引擎版本暂未解码 live world_tension（返回 None），"
                "该原子在运行时将恒为 False；请搭配 {\"any\": [...]} 备选条件或改用 date_ge / war_support_ge / at_war"
                % path
            )
    elif kind == "str" and (not isinstance(val, str) or not val.strip()):
        errors.append("%s.%s 必须是非空字符串" % (path, key))


def validate_predicate(node, path="predicate", errors=None, warnings=None, observable_tension=True):
    """递归静态校验显式谓词树，坚决拒绝隐式 and/or 与 `or_*` 键名。"""
    errors = [] if errors is None else errors
    warnings = [] if warnings is None else warnings
    if not isinstance(node, dict) or not node:
        errors.append("%s 必须是非空 JSON 对象" % path)
        return errors, warnings
    if len(node) > 1:
        bad_or = [k for k in node if str(k).startswith(("or_", "and_"))]
        if bad_or:
            errors.append(
                "%s 检测到禁止的隐式连接键 %s；必须使用显式谓词树 {\"any\": [...]} / {\"all\": [...]}"
                % (path, bad_or)
            )
        else:
            errors.append(
                "%s 包含多个并列键 %s（隐式 AND/OR 语义模糊）；请显式包裹在 {\"all\": [...]} 或 {\"any\": [...]}"
                % (path, sorted(node.keys()))
            )
        return errors, warnings

    key, val = next(iter(node.items()))
    if str(key).startswith(("or_", "and_")):
        errors.append(
            "%s 检测到禁止的隐式连接键 %r；必须改用显式 {\"any\": [...]} / {\"all\": [...]}"
            % (path, key)
        )
        return errors, warnings

    if key in ("all", "any"):
        if not isinstance(val, list) or not val:
            errors.append("%s.%s 必须是非空谓词列表" % (path, key))
            return errors, warnings
        for i, child in enumerate(val):
            validate_predicate(child, "%s.%s[%d]" % (path, key, i), errors, warnings, observable_tension=observable_tension)
        return errors, warnings
    if key == "not":
        validate_predicate(val, "%s.not" % path, errors, warnings, observable_tension=observable_tension)
        return errors, warnings

    kind = _PRED_ATOMIC_SPECS.get(key)
    if kind is None:
        allowed = ", ".join(sorted(set(_PRED_ATOMIC_SPECS) | _PRED_COMPOUND_KEYS))
        errors.append("%s 不支持谓词键 %r（允许键: %s）" % (path, key, allowed))
        return errors, warnings
    _validate_atomic_pred(kind, key, val, path, errors, warnings, observable_tension)
    return errors, warnings


def _date_ymd(val):
    return (int(val[0]), int(val[1]), int(val[2]) if len(val) >= 3 else 1)


def _opt_ge(ctx, field, val):
    v = ctx.get(field)
    return v is not None and float(v) >= float(val)


def _opt_lt(ctx, field, val):
    v = ctx.get(field)
    return v is not None and float(v) < float(val)


_ATOMIC_EVALS = {
    "always": lambda c, v: bool(v),
    "at_war": lambda c, v: bool(c.get("at_war")) is bool(v),
    "date_ge": lambda c, v: tuple(c.get("date_ymd") or (1936, 1, 1)) >= _date_ymd(v),
    "date_lt": lambda c, v: tuple(c.get("date_ymd") or (1936, 1, 1)) < _date_ymd(v),
    "civ_ge": lambda c, v: int(c.get("civ_total") or 0) >= int(v),
    "civ_lt": lambda c, v: int(c.get("civ_total") or 0) < int(v),
    "mil_ge": lambda c, v: int(c.get("mil_total") or 0) >= int(v),
    "mil_lt": lambda c, v: int(c.get("mil_total") or 0) < int(v),
    "dock_ge": lambda c, v: int(c.get("dock_total") or 0) >= int(v),
    "pp_ge": lambda c, v: float(c.get("political_power") or 0.0) >= float(v),
    "pp_lt": lambda c, v: float(c.get("political_power") or 0.0) < float(v),
    "war_support_ge": lambda c, v: _opt_ge(c, "war_support", v),
    "stability_ge": lambda c, v: _opt_ge(c, "stability", v),
    "world_tension_ge": lambda c, v: _opt_ge(c, "world_tension", v),
    "manpower_ge": lambda c, v: float(c.get("manpower") or 0.0) >= float(v),
    "manpower_lt": lambda c, v: float(c.get("manpower") or 0.0) < float(v),
    "divisions_ge": lambda c, v: int(c.get("divisions") or 0) >= int(v),
    "divisions_lt": lambda c, v: int(c.get("divisions") or 0) < int(v),
    "fuel_ge": lambda c, v: _opt_ge(c, "fuel", v),
    "fuel_lt": lambda c, v: _opt_lt(c, "fuel", v),
    "army_xp_ge": lambda c, v: _opt_ge(c, "army_xp", v),
    "navy_xp_ge": lambda c, v: _opt_ge(c, "navy_xp", v),
    "air_xp_ge": lambda c, v: _opt_ge(c, "air_xp", v),
    "focus_completed": lambda c, v: str(v) in (c.get("completed_focuses") or ()),
    "tech_researched": lambda c, v: str(v) in (c.get("researched") or ()),
    "idea_active": lambda c, v: str(v) in (c.get("active_ideas") or ()),
    "enemy_exists": lambda c, v: str(v).upper() in (c.get("enemies") or ()),
}


def eval_predicate(node, ctx):
    """在只读上下文快照 `ctx` 上确定性求值显式谓词树。"""
    if not isinstance(node, dict) or len(node) != 1:
        return False
    key, val = next(iter(node.items()))
    if key == "all":
        return all(eval_predicate(ch, ctx) for ch in (val or ()))
    if key == "any":
        return any(eval_predicate(ch, ctx) for ch in (val or ()))
    if key == "not":
        return not eval_predicate(val, ctx)
    fn = _ATOMIC_EVALS.get(key)
    return fn(ctx, val) if fn is not None else False


def _safe_date_default(g):
    try:
        d = g.date() or {}
        if isinstance(d, dict):
            return {
                "year": int(d.get("year") or 1936), "month": int(d.get("month") or 1),
                "day": int(d.get("day") or 1), "raw": d.get("raw"), "text": d.get("text"),
            }
    except Exception:
        pass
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
    fac = _safe_get(lambda: __import__("turnloop").factory_status(g) or {}, {})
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
