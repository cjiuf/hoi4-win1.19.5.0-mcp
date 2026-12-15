# -*- coding: utf-8 -*-
"""Standing Orders 策略注册表参数规范化与类型校验。"""
from __future__ import annotations

import copy

from .registry import STRATEGY_REGISTRY


def _chk_num_param(pdef, val, is_int):
    ok_type = (isinstance(val, int) if is_int else isinstance(val, (int, float))) and not isinstance(val, bool)
    if not ok_type:
        return False, val, "必须是整数" if is_int else "必须是数值"
    num = int(val) if is_int else float(val)
    if "min" in pdef and num < pdef["min"]:
        return False, val, "不能小于 %s" % pdef["min"]
    if "max" in pdef and num > pdef["max"]:
        return False, val, "不能大于 %s" % pdef["max"]
    return True, num, None


def _chk_ratio_map(val):
    if not isinstance(val, dict) or not val:
        return False, val, '必须是非空比例映射（如 {"inf": 0.35, "art": 0.2, "armor": 0.2, "air": 0.25}）'
    out = {}
    for rk, rv in val.items():
        if rk not in ("inf", "art", "armor", "air"):
            return False, val, "包含未知装备分组 %r（仅支持 inf/art/armor/air）" % rk
        if isinstance(rv, bool) or not isinstance(rv, (int, float)) or float(rv) < 0:
            return False, val, "分组 %r 比例必须是非负数值" % rk
        out[rk] = float(rv)
    s = sum(out.values())
    if s <= 0:
        return False, val, "比例之和必须大于 0"
    return True, {k: round(v / s, 4) for k, v in out.items()}, None


def _chk_kv_map(val, kind):
    if not isinstance(val, dict):
        msg = {
            "int_map": "必须是键值整数映射",
            "float_map": "必须是键值数值映射",
            "str_list_map": "必须是 角色->字符串列表 映射",
        }[kind]
        return False, val, msg
    out = {}
    for rk, rv in val.items():
        if kind == "int_map":
            if isinstance(rv, bool) or not isinstance(rv, int) or rv < 0:
                return False, val, "%r 必须是非负整数" % rk
            out[str(rk)] = int(rv)
        elif kind == "float_map":
            if isinstance(rv, bool) or not isinstance(rv, (int, float)) or float(rv) < 0:
                return False, val, "%r 必须是非负数值" % rk
            out[str(rk)] = float(rv)
        else:
            if not isinstance(rv, list) or not all(isinstance(x, str) and x.strip() for x in rv):
                return False, val, "%r 必须是非空字符串列表" % rk
            out[str(rk)] = [x.strip() for x in rv]
    return True, out, None


def _check_param(pdef, val):
    """按参数定义校验并规范化单个策略参数。"""
    kind = pdef["type"]
    if kind in ("int", "float"):
        return _chk_num_param(pdef, val, kind == "int")
    if kind == "bool":
        return (True, val, None) if isinstance(val, bool) else (False, val, "必须是布尔值")
    if kind == "list_int":
        ok = isinstance(val, list) and all(isinstance(x, int) and not isinstance(x, bool) for x in val)
        return (True, [int(x) for x in val], None) if ok else (False, val, "必须是整数列表")
    if kind == "list_str":
        ok = isinstance(val, list) and all(isinstance(x, str) and x.strip() for x in val)
        return (True, [x.strip() for x in val], None) if ok else (False, val, "必须是非空字符串列表")
    if kind == "list_dict":
        ok = isinstance(val, list) and all(isinstance(x, dict) for x in val)
        return (True, copy.deepcopy(val), None) if ok else (False, val, "必须是对象列表")
    if kind == "ratio_map":
        return _chk_ratio_map(val)
    if kind in ("int_map", "float_map", "str_list_map"):
        return _chk_kv_map(val, kind)
    return True, val, None


def _normalize_strategy(domain, raw, default_name, path, errors):
    """校验并规范化单个策略配置为 `{"strategy": name, "params": {...}}`。"""
    reg = STRATEGY_REGISTRY[domain]
    if raw is None:
        spec = reg[default_name]
        return {"strategy": default_name, "params": {k: copy.deepcopy(v["default"]) for k, v in spec["params"].items() if "default" in v}}
    if isinstance(raw, bool):
        errors.append(
            '%s 禁止使用裸布尔值 %r；请改为显式策略对象 {"strategy": "<name>", "params": {...}} '
            "（可用策略: %s，详见 hoi4_inspect(topic='strategy_catalog')）" % (path, raw, ", ".join(sorted(reg)))
        )
        return {"strategy": default_name, "params": {}}
    if isinstance(raw, str):
        name, user_params = raw.strip(), {}
    elif isinstance(raw, dict):
        name = str(raw.get("strategy") or "").strip()
        if not name:
            errors.append("%s 缺少字段 'strategy'（可用策略: %s）" % (path, ", ".join(sorted(reg))))
            return {"strategy": default_name, "params": {}}
        if "params" in raw and not isinstance(raw["params"], dict):
            errors.append("%s.params 必须是 JSON 对象" % path)
            return {"strategy": name, "params": {}}
        user_params = dict(raw.get("params") or {})
        for ek in set(raw.keys()) - {"strategy", "params"}:
            user_params[ek] = raw[ek]
    else:
        errors.append('%s 必须是策略名字符串或 {"strategy": ..., "params": ...} 对象' % path)
        return {"strategy": default_name, "params": {}}

    if name not in reg:
        errors.append("%s 未知策略 %r（域 %s 仅支持: %s）" % (path, name, domain, ", ".join(sorted(reg))))
        return {"strategy": default_name, "params": {}}

    pspec = reg[name]["params"]
    norm_params = {}
    for k, v in user_params.items():
        if k not in pspec:
            errors.append("%s 策略 %r 不支持参数 %r（允许参数: %s）" % (path, name, k, ", ".join(sorted(pspec)) or "无"))
            continue
        ok_p, coerced, err_p = _check_param(pspec[k], v)
        if not ok_p:
            errors.append("%s.%s %s" % (path, k, err_p))
        else:
            norm_params[k] = coerced
    for k, pdef in pspec.items():
        if k not in norm_params:
            if pdef.get("required"):
                errors.append("%s 策略 %r 缺少必填参数 %r" % (path, name, k))
            elif "default" in pdef:
                norm_params[k] = copy.deepcopy(pdef["default"])
    return {"strategy": name, "params": norm_params}
