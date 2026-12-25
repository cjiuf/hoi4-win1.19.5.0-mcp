# -*- coding: utf-8 -*-
"""Plan DSL 动作与查询规范加载、参数强校验与静态 Plan 校验。"""
from __future__ import annotations

import json
import os

MAX_ACTIONS_PER_TURN = 15
MAX_INSPECT_QUERIES = 3
MAX_MEMO_CHARS = 800

_SPEC_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "action_specs.json")


def _load_specs():
    """从数据文件加载动作白名单、深查主题与参数规范。"""
    with open(_SPEC_FILE, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    specs = {}
    for op, item in (raw.get("action_specs") or {}).items():
        clean = dict(item)
        for seq_key in ("required", "optional"):
            if seq_key in clean:
                clean[seq_key] = tuple(clean[seq_key])
        if "enums" in clean:
            clean["enums"] = {k: tuple(v) for k, v in clean["enums"].items()}
        if "list_enums" in clean:
            clean["list_enums"] = {k: tuple(v) for k, v in clean["list_enums"].items()}
        specs[op] = clean
    return (
        set(raw.get("allowed_actions") or ()),
        set(raw.get("allowed_inspect_topics") or ()),
        set(raw.get("no_foreground_needed") or ()),
        specs,
    )


ALLOWED_ACTIONS, ALLOWED_INSPECT_TOPICS, _NO_FOREGROUND_NEEDED, ACTION_SPECS = _load_specs()


# ===================================================================== 参数类型校验表
def _chk_int(kind, val):
    if isinstance(val, bool) or not isinstance(val, int):
        return False, val, "必须是整数"
    if kind == "nonneg_int" and val < 0:
        return False, val, "必须 >= 0"
    if kind == "pos_int" and val <= 0:
        return False, val, "必须 > 0"
    return True, int(val), None


def _chk_float(val):
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False, val, "必须是数值"
    return True, float(val), None


def _chk_str(val):
    if not isinstance(val, str) or not val.strip():
        return False, val, "必须是非空字符串"
    return True, val.strip(), None


def _chk_str_or_empty(val):
    if not isinstance(val, str):
        return False, val, "必须是字符串（允许空串）"
    return True, val.strip(), None


def _chk_int_or_str(val):
    if isinstance(val, bool):
        return False, val, "必须是整数或非空字符串"
    if isinstance(val, int):
        return True, int(val), None
    if isinstance(val, str) and val.strip():
        return True, val.strip(), None
    return False, val, "必须是整数或非空字符串"


def _chk_bool(val):
    if not isinstance(val, bool):
        return False, val, "必须是布尔值"
    return True, val, None


def _chk_bool_or_list_str(val):
    if isinstance(val, bool):
        return True, val, None
    if isinstance(val, list) and all(isinstance(x, str) and x.strip() for x in val):
        return True, [x.strip() for x in val], None
    return False, val, "必须是布尔值或非空字符串列表"


def _chk_list_str(val):
    if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val):
        return False, val, "必须是非空字符串列表"
    return True, [x.strip() for x in val], None


def _chk_list_int(val):
    if not isinstance(val, list) or not all(isinstance(x, int) and not isinstance(x, bool) for x in val):
        return False, val, "必须是整数列表"
    return True, [int(x) for x in val], None


def _chk_dict(val):
    if not isinstance(val, dict) or not val:
        return False, val, "必须是非空 JSON 对象"
    return True, val, None


def _chk_dict_or_empty(val):
    if not isinstance(val, dict):
        return False, val, "必须是 JSON 对象"
    return True, val, None


def _chk_variant_ref(val):
    if isinstance(val, bool):
        return False, val, "必须是变体名、整数句柄或 [70, id] 列表"
    if isinstance(val, int):
        return True, int(val), None
    if isinstance(val, str) and val.strip():
        return True, val.strip(), None
    if (
        isinstance(val, list)
        and len(val) == 2
        and all(isinstance(x, int) and not isinstance(x, bool) for x in val)
    ):
        return True, [int(val[0]), int(val[1])], None
    return False, val, "必须是变体名、整数句柄或 [70, id] 列表"


def _chk_handle_list(val):
    if not isinstance(val, list):
        return False, val, "必须是句柄/键名列表"
    coerced = []
    for item in val:
        ok_i, ci, _ = _chk_variant_ref(item)
        if not ok_i:
            return False, val, "列表元素必须是字符串、整数句柄或 [type, id]"
        coerced.append(ci)
    return True, coerced, None


_SIMPLE_CHECKERS = {
    "float": _chk_float,
    "str": _chk_str,
    "str_or_empty": _chk_str_or_empty,
    "int_or_str": _chk_int_or_str,
    "bool": _chk_bool,
    "bool_or_list_str": _chk_bool_or_list_str,
    "list_str": _chk_list_str,
    "list_int": _chk_list_int,
    "dict": _chk_dict,
    "dict_or_empty": _chk_dict_or_empty,
    "variant_ref": _chk_variant_ref,
    "handle_list": _chk_handle_list,
}


def _check_arg_type(kind, val):
    """校验并规范化单个参数类型，返回 (ok, coerced_val, err_msg)。"""
    if val is None:
        return True, None, None
    if kind in ("int", "nonneg_int", "pos_int"):
        return _chk_int(kind, val)
    fn = _SIMPLE_CHECKERS.get(kind)
    return fn(val) if fn is not None else (True, val, None)


# ===================================================================== 参数规范化
def _collect_canon_args(op, spec, raw_args, prefix):
    """解析参数别名、过滤未知参数并检测冲突别名。"""
    aliases = spec.get("aliases") or {}
    allowed_canon = set(spec.get("required") or ()) | set(spec.get("optional") or ()) | {"tag"}
    allowed_display = sorted(set(spec.get("required") or ()) | set(spec.get("optional") or ()))
    norm = {}
    errors = []
    pdot = prefix.rstrip(".")
    for k, v in raw_args.items():
        if not isinstance(k, str):
            errors.append("%sargs 键名必须是字符串 (%r)" % (prefix, k))
            continue
        canon = aliases.get(k, k)
        if canon not in allowed_canon:
            errors.append(
                "%s.%s 不支持参数 %r（允许参数: %s）"
                % (pdot, op, k, ", ".join(allowed_display) if allowed_display else "无")
            )
            continue
        if canon in norm and norm[canon] != v:
            errors.append("%s.%s 存在冲突的别名参数 %r 与 %r" % (pdot, op, k, canon))
            continue
        norm[canon] = v
    return norm, errors


def _validate_list_enum(op, k, values, allowed_vals, pdot):
    """校验列表枚举字段（含 peace_demands.kinds 常见误写提示）。"""
    if not values:
        return values, (
            "%s.%s.%s 不能为空列表（仅支持: %s；省略则用默认值）"
            % (pdot, op, k, ", ".join(allowed_vals))
        )
    norm_items = [str(x).strip().lower() for x in values]
    bad_items = [x for x in norm_items if x not in allowed_vals]
    if not bad_items:
        return norm_items, None
    extra_hint = ""
    if op == "peace_demands" and k == "kinds" and any(
        b in ("annex", "take_state", "take_states") for b in bad_items
    ):
        extra_hint = "；吞并地区请使用 'state' 或直接省略 kinds（默认 ['state']）"
    return values, (
        "%s.%s.%s 包含非法值 %r（仅支持: %s%s）"
        % (pdot, op, k, bad_items, ", ".join(allowed_vals), extra_hint)
    )


def _validate_arg_values(op, spec, norm, pdot):
    """按规范逐字段校验必填项、类型、枚举与跨字段约束。"""
    errors = []
    aliases = spec.get("aliases") or {}
    if "tag" in norm and norm["tag"] is not None:
        ok_t, val_t, err_t = _check_arg_type("str", norm["tag"])
        if not ok_t:
            errors.append("%s.%s.tag %s" % (pdot, op, err_t))
        else:
            norm["tag"] = val_t

    types_map = spec.get("types") or {}
    for req in spec.get("required") or ():
        allow_empty = types_map.get(req) == "str_or_empty"
        missing_str = isinstance(norm.get(req), str) and not norm[req].strip() and not allow_empty
        if req not in norm or norm[req] is None or missing_str:
            alias_hints = [ak for ak, av in aliases.items() if av == req]
            hint = ("（兼容别名: %s）" % "/".join(alias_hints)) if alias_hints else ""
            errors.append("%s.%s 缺少必填参数 %r%s" % (pdot, op, req, hint))

    enums_map = spec.get("enums") or {}
    list_enums_map = spec.get("list_enums") or {}
    for k, v in list(norm.items()):
        if k == "tag" or v is None:
            continue
        kind = types_map.get(k)
        if kind:
            ok_v, coerced, err_v = _check_arg_type(kind, v)
            if not ok_v:
                errors.append("%s.%s.%s %s（收到 %r）" % (pdot, op, k, err_v, v))
                continue
            norm[k] = coerced
        if k in enums_map and norm[k] not in enums_map[k]:
            errors.append(
                "%s.%s.%s=%r 无效（仅支持: %s）"
                % (pdot, op, k, norm[k], ", ".join(enums_map[k]))
            )
        if k in list_enums_map:
            new_vals, err_le = _validate_list_enum(op, k, norm[k], tuple(list_enums_map[k]), pdot)
            if err_le:
                errors.append(err_le)
            else:
                norm[k] = new_vals

    if op == "edit_template" and not norm.get("line") and not norm.get("support") and not norm.get("regimental_support"):
        errors.append("%s.%s 必须至少提供 'line'、'support' 或 'regimental_support' 之一" % (pdot, op))
    if op == "set_production" and norm.get("line") is None and not norm.get("equipment"):
        errors.append("%s.%s 必须至少提供 'line' 或 'equipment' 之一" % (pdot, op))
    return errors


def _normalize_action_args(op, raw_args, prefix=""):
    """将单条动作的 args 规范化到标准公开参数名并做强校验。"""
    spec = ACTION_SPECS.get(op)
    if spec is None:
        return {}, ["%sop=%r 缺少参数规范" % (prefix, op)]
    if raw_args is None:
        raw_args = {}
    if not isinstance(raw_args, dict):
        return {}, ["%sargs 必须是 JSON 对象" % prefix]
    norm, errors = _collect_canon_args(op, spec, raw_args, prefix)
    errors.extend(_validate_arg_values(op, spec, norm, prefix.rstrip(".")))
    return norm, errors


# ===================================================================== Plan 静态校验
def _validate_actions_block(actions):
    """校验 Plan.actions 列表长度、动作名、参数规范与 on_error。"""
    errors = []
    if actions is None:
        return errors
    if not isinstance(actions, list):
        return ["actions 必须是列表"]
    if len(actions) > MAX_ACTIONS_PER_TURN:
        errors.append("actions 超过单回合上限 %d（收到 %d）" % (MAX_ACTIONS_PER_TURN, len(actions)))
    for i, act in enumerate(actions):
        if not isinstance(act, dict):
            errors.append("actions[%d] 必须是对象" % i)
            continue
        op = act.get("op")
        if op not in ALLOWED_ACTIONS:
            errors.append("actions[%d].op=%r 不在白名单内" % (i, op))
        else:
            _, arg_errs = _normalize_action_args(op, act.get("args"), prefix="actions[%d]." % i)
            errors.extend(arg_errs)
        on_err = act.get("on_error", "continue")
        if on_err not in ("continue", "abort"):
            errors.append("actions[%d].on_error=%r 仅支持 continue/abort" % (i, on_err))
    return errors


def _validate_inspect_block(insp):
    """校验 Plan.inspect 深查查询列表。"""
    if insp is None:
        return []
    if not isinstance(insp, list):
        return ["inspect 必须是列表"]
    if len(insp) > MAX_INSPECT_QUERIES:
        return ["inspect 超过上限 %d" % MAX_INSPECT_QUERIES]
    errors = []
    for i, q in enumerate(insp):
        if not isinstance(q, dict) or not q.get("topic"):
            errors.append("inspect[%d] 必须是含 topic 的对象" % i)
            continue
        topic = str(q["topic"]).strip().lower()
        if topic not in ALLOWED_INSPECT_TOPICS:
            errors.append("inspect[%d].topic=%r 不在白名单内" % (i, topic))
        elif topic == "war_readiness" and not q.get("target"):
            errors.append("inspect[%d].war_readiness 缺少参数 target" % i)
        elif topic == "state" and q.get("state") is None and q.get("state_id") is None:
            errors.append("inspect[%d].state 缺少参数 state（或 state_id）" % i)
    return errors


def validate_plan(plan):
    """静态校验强模型输出的 Plan DSL 结构、参数规范与安全上限。"""
    if not isinstance(plan, dict):
        return False, ["plan 必须是 JSON 对象"]
    errors = []
    errors.extend(_validate_actions_block(plan.get("actions")))
    errors.extend(_validate_inspect_block(plan.get("inspect")))
    memo = plan.get("memo")
    if memo is not None and not isinstance(memo, str):
        errors.append("memo 必须是字符串")
    return len(errors) == 0, errors
