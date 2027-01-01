# -*- coding: utf-8 -*-
"""Paradox 触发器三值求值引擎（Kleene 三值逻辑 / NOR / IF-ELSE 链 / 标量分派器）。"""
from __future__ import annotations

import re

from session_state import make_facade_hook as _mk_facade_hook
leg_hook = _mk_facade_hook(("legality", "calling.legality"))
from .constants import KNOWN_PROBED_DLCS
from .syntax import _parse_top_items, _split_top, _unquote


def _eval_char_hired(char_key, inner, st, unknown):
    """求值 `<CHAR_KEY> = { is_hired_as_advisor = yes|no }`。"""
    m = re.search(r"\bis_hired_as_advisor\s*=\s*(yes|no)\b", inner)
    if not m:
        return None, False
    want_hired = (m.group(1) == "yes")
    adv_set = st.get("active_advisors")
    if adv_set is None:
        unknown.append("%s.is_hired_as_advisor=%s" % (char_key, m.group(1)))
        return None, True
    ck_low = str(char_key).lower()
    pref = str(st.get("tag") or "").lower() + "_"
    ck_short = ck_low[len(pref):] if (pref != "_" and ck_low.startswith(pref)) else ck_low
    is_hired = (ck_low in adv_set) or (ck_short in adv_set)
    return (is_hired if want_hired else (not is_hired)), True


# ------------------------------------------------------------------ 标量条件处理器
def _eval_always(key, val, st, unknown):
    """求值 `always = yes|no`。"""
    return val.lower() == "yes"


def _eval_has_government(key, val, st, unknown):
    """求值 `has_government = <ideology>`；执政意识形态未知时记入 `unknown` 返回 None。"""
    gov = st.get("government")
    if gov is None:
        unknown.append("has_government = %s" % val)
        return None
    return str(gov).lower() == val.lower()


def _eval_country_tag(key, val, st, unknown):
    """求值 `tag` / `original_tag` / `is_country`。"""
    return str(st.get("tag") or "").upper() == val.upper()


def _eval_has_completed_focus(key, val, st, unknown):
    """求值 `has_completed_focus = <focus_key>`。"""
    return val in (st.get("focuses") or ())


def _eval_has_idea(key, val, st, unknown):
    """求值 `has_idea = <idea_key>`；活跃理念集未探测时记入 `unknown` 返回 None。"""
    active_ideas = st.get("active_ideas")
    if active_ideas is None:
        unknown.append("has_idea = %s" % val)
        return None
    return val in active_ideas


def _eval_has_dlc(key, val, st, unknown):
    """求值 `has_dlc = "..."`：已激活放行；已知零注入探测且未启用判 False；其余温和跳过。"""
    dlc_name = _unquote(val)
    dlcs = st.get("active_dlcs")
    if dlcs is None or dlc_name in dlcs:
        return True
    if dlc_name in KNOWN_PROBED_DLCS:
        return False
    return True


def _eval_noop(key, val, st, unknown):
    """忽略纯提示类标量键（如 `tooltip`），视为满足。"""
    return True


_SCALAR_HANDLERS = {
    "always": _eval_always,
    "has_government": _eval_has_government,
    "tag": _eval_country_tag,
    "original_tag": _eval_country_tag,
    "is_country": _eval_country_tag,
    "has_completed_focus": _eval_has_completed_focus,
    "has_idea": _eval_has_idea,
    "has_dlc": _eval_has_dlc,
    "tooltip": _eval_noop,
}


def _eval_scalar_item(key, val, st, unknown):
    """分派求值单个标量触发条件，无法识别的键记入 `unknown` 并返回 None。"""
    handler = _SCALAR_HANDLERS.get(key.lower())
    if handler is not None:
        return handler(key, val, st, unknown)
    unknown.append("%s = %s" % (key, val))
    return None


# ------------------------------------------------------------------ IF / ELSE_IF / ELSE 链
def _split_if_limit_and_body(branch_inner):
    """将单个 `IF`/`ELSE_IF` 块拆分为 `(limit_body, body_txt)`。"""
    parse_fn = leg_hook("_parse_top_items", _parse_top_items)
    limit_body = None
    rest_parts = []
    for sk, sv, is_blk in parse_fn(branch_inner):
        if is_blk and sk.lower() == "limit" and limit_body is None:
            limit_body = sv
            continue
        fmt = "%s = { %s }" if is_blk else "%s = %s"
        rest_parts.append(fmt % (sk, sv))
    return limit_body, "\n".join(rest_parts)


def _eval_if_branch(branch_inner, st, u_list):
    """拆分并求值单个 `IF`/`ELSE_IF` 分支，返回 `(limit_val, body_val)`。"""
    eval_fn = leg_hook("_eval_tristate", _eval_tristate)
    limit_body, body_txt = _split_if_limit_and_body(branch_inner)
    if limit_body is None:
        return True, eval_fn(body_txt, st, u_list)
    lim_unk = []
    lim_val = eval_fn(limit_body, st, lim_unk)
    if lim_val is True:
        return True, eval_fn(body_txt, st, u_list)
    if lim_val is False:
        return False, True
    # limit 未知时仍求值正文，供 if/else 所有分支皆假或皆真时合流定论
    b_unk = []
    b_val = eval_fn(body_txt, st, b_unk)
    u_list.extend(lim_unk)
    u_list.extend(b_unk)
    return None, b_val


def _collect_if_chain(items, start_idx):
    """从 `start_idx` 处的 `if` 块起收集连续的 `if / else_if / else` 链及下一索引。"""
    chain = [("if", items[start_idx][1])]
    j = start_idx + 1
    n = len(items)
    while j < n and items[j][2] and items[j][0].lower() in ("else_if", "else"):
        chain.append((items[j][0].lower(), items[j][1]))
        j += 1
    return chain, j


def _merge_ambiguous_chain(ambiguous_vals, exhaustive):
    """汇总含未知 `limit` 的条件链各分支结果：完备覆盖且同真/同假则定论，否则 None。"""
    if not exhaustive:
        return None
    if all(v is False for v in ambiguous_vals):
        return False
    if all(v is True for v in ambiguous_vals):
        return True
    return None


def _eval_if_chain(chain, st, unknown):
    """按三值语义求值连续的 `IF / ELSE_IF / ELSE` 条件链。"""
    eval_fn = leg_hook("_eval_tristate", _eval_tristate)
    ambiguous_vals = []
    for kind, cbody in chain:
        if kind == "else":
            if not ambiguous_vals:
                return eval_fn(cbody, st, unknown)
            ev_u = []
            ambiguous_vals.append(eval_fn(cbody, st, ev_u))
            unknown.extend(ev_u)
            return _merge_ambiguous_chain(ambiguous_vals, exhaustive=True)
        lim_v, body_v = _eval_if_branch(cbody, st, unknown)
        if lim_v is False:
            continue
        if lim_v is True:
            if not ambiguous_vals:
                return body_v
            ambiguous_vals.append(body_v)
            return _merge_ambiguous_chain(ambiguous_vals, exhaustive=True)
        ambiguous_vals.append(body_v)
    return _merge_ambiguous_chain(ambiguous_vals, exhaustive=False) if ambiguous_vals else True


# ------------------------------------------------------------------ 复合块处理器
def _eval_not_block(val, st, unknown):
    """按 Paradox NOR 语义求值 `NOT = { A B }`：任一子句 True -> False；全 False -> True；否则 None。"""
    split_fn = leg_hook("_split_top", _split_top)
    sub_parts = split_fn(val)
    if not sub_parts:
        return True
    eval_fn = leg_hook("_eval_tristate", _eval_tristate)
    any_unknown = False
    for sp in sub_parts:
        sp_unk = []
        sv = eval_fn(sp, st, sp_unk)
        if sv is True:
            return False
        if sv is None:
            any_unknown = True
            unknown.extend(sp_unk)
    return None if any_unknown else True


def _eval_or_block(val, st, unknown):
    """求值 `OR = { A B }`：任一子句 True -> True；含未知 -> None 并汇总 unknown；全 False -> False。"""
    split_fn = leg_hook("_split_top", _split_top)
    sub_parts = split_fn(val)
    if not sub_parts:
        return True
    eval_fn = leg_hook("_eval_tristate", _eval_tristate)
    or_unk = []
    any_none = False
    for sp in sub_parts:
        sv = eval_fn(sp, st, or_unk)
        if sv is True:
            return True
        if sv is None:
            any_none = True
    if any_none:
        unknown.extend(or_unk)
        return None
    return False


def _eval_and_block(val, st, unknown):
    """求值 `AND` / `hidden_trigger` / `custom_trigger_tooltip` 透明合取块。"""
    eval_fn = leg_hook("_eval_tristate", _eval_tristate)
    return eval_fn(val, st, unknown)


def _eval_other_block(key, val, st, unknown):
    """求值角色顾问在职判定块；非角色块记入 `unknown` 返回 None。"""
    char_fn = leg_hook("_eval_char_hired", _eval_char_hired)
    ch_val, matched_char = char_fn(key, val, st, unknown)
    if matched_char:
        return ch_val
    unknown.append(key)
    return None


_BLOCK_HANDLERS = {
    "not": _eval_not_block,
    "or": _eval_or_block,
    "and": _eval_and_block,
    "hidden_trigger": _eval_and_block,
    "custom_trigger_tooltip": _eval_and_block,
}


def _eval_non_if_block(key, val, st, unknown):
    """分派求值非 `IF` 的块级触发器。"""
    handler = _BLOCK_HANDLERS.get(key.lower())
    if handler is not None:
        return handler(val, st, unknown)
    return _eval_other_block(key, val, st, unknown)


# ------------------------------------------------------------------ 顶层求值入口
def _eval_tristate(block, st, unknown):
    """三值求值 Paradox 触发器块：True（确定满足）/ False（确定不满足）/ None（含未核验项）。

    遵循 Paradox 与 Kleene 三值语义：
      1. `NOT = { A B }` 按 NOR（`NOT(A OR B)`）求值，任一子句确定 True 即返回 False；
      2. 支持 `<CHAR> = { is_hired_as_advisor = yes|no }`、`has_idea`、带引号 `has_dlc`
         及连续 `IF / ELSE_IF / ELSE` 条件链；
      3. 合取块中只要任意确定子句为 False，即使同块含未知项也立即返回 False。
    """
    parse_fn = leg_hook("_parse_top_items", _parse_top_items)
    items = parse_fn(block or "")
    has_unknown = False
    idx = 0
    n = len(items)
    while idx < n:
        key, val, is_block = items[idx]
        if is_block and key.lower() == "if":
            chain, idx = _collect_if_chain(items, idx)
            res = _eval_if_chain(chain, st, unknown)
        else:
            idx += 1
            res = (
                _eval_non_if_block(key, val, st, unknown)
                if is_block
                else _eval_scalar_item(key, val, st, unknown)
            )
        if res is False:
            return False
        if res is None:
            has_unknown = True
    return None if has_unknown else True


def _eval(block, st, unknown):
    """按历史布尔约定求值 `visible`/`available` 块，无法解析的条件写入 `unknown`。

    历史返回约定：
      - 确定满足返回 True；确定不满足返回 False；
      - 仅因 `has_government` 未知（government=None）导致无法判定时返回 True（不误拒，
        兼顾 `NOT { has_government = communism }` 回归契约）；其余未核验条件返回 False。
    若需精确区分确定 False 与未核验 None，请直接调用 `_eval_tristate(block, st, unknown)`。
    """
    u_before = len(unknown)
    eval_fn = leg_hook("_eval_tristate", _eval_tristate)
    tri = eval_fn(block, st, unknown)
    if tri is True:
        return True
    if tri is False:
        return False
    added = unknown[u_before:]
    if added and all(str(u).startswith("has_government") for u in added):
        return True
    return False
