# -*- coding: utf-8 -*-
"""显式状态谓词树静态校验与纯函数求值器（L1 纯叶节点，供 milestones 与 autopilot 共用）。"""
from __future__ import annotations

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
            validate_predicate(
                child, "%s.%s[%d]" % (path, key, i), errors, warnings, observable_tension=observable_tension
            )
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
