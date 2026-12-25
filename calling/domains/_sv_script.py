# -*- coding: utf-8 -*-
"""国家统计触发器/回退组装、PE 注册表遍历与脚本变量响应构建辅助模块。"""
from __future__ import annotations

import struct

import offsets as O

from ._shared import CO_ARMIES, _arr

# 触发器返回定点 1e5 值的统计键集合
_FIXED_TRIGGER_KEYS = frozenset({
    "command_power",
    "command_power_daily",
    "political_power_daily",
    "surrender_progress",
    "convoy_threat",
    "naval_mine_danger",
})

# 布尔触发器前缀（引擎返回 actual == expected，预期为 0 故需取反 bit0）
_BOOL_TRIGGER_PREFIXES = ("has_", "is_", "exists", "country_has")

# 需要额外参数（id/tag）而不宜无参调用的触发器前缀
_SKIP_TRIGGER_PREFIXES = (
    "owns_",
    "days_since",
    "has_decision",
    "has_rule",
    "has_terrain",
    "has_opinion_modifier",
    "has_country_leader_ideology",
    "has_completed_national_focus",
    "has_active_timed_decision",
    "country_has_cosmetic_tag",
    "has_attache",
)

# 内存回退模式下无法从纯内存读取的触发器字段清单
_UNAVAILABLE_FALLBACK_STATS = (
    "casualties",
    "surrender_progress",
    "convoy_threat",
    "naval_mine_danger",
    "days_since_capitulated",
)

# 表示某条触发器返回值应被忽略的内部哨兵对象
_OMIT_STAT = object()


def _format_trigger_value(name, value, raw):
    """按触发器类别格式化原始整数值；超出合理区间时返回 _OMIT_STAT。"""
    if raw:
        return value
    if name in _FIXED_TRIGGER_KEYS:
        return round(value / O.FIXED, 4)
    if name.startswith(_BOOL_TRIGGER_PREFIXES):
        return not bool(value & 1)
    if -10 ** 9 < value < 10 ** 9:
        return value
    return _OMIT_STAT


def _read_single_trigger(g, fn, tag):
    """安全调用单个国家作用域触发器函数，失败时返回 (False, None)。"""
    try:
        return True, g._scope_call(fn, tag)
    except Exception:
        return False, None


def collect_trigger_stats(g, tag, raw, allow):
    """遍历白名单允许的引擎触发器表并收集国家统计字典。"""
    import stats as _st
    table = _st.build()
    out = {}
    with g:
        for name, (fn, _cls) in sorted(table.items()):
            if (not raw and name.startswith(_SKIP_TRIGGER_PREFIXES)) or fn not in allow:
                continue
            ok, value = _read_single_trigger(g, fn, tag)
            if not ok:
                continue
            formatted = _format_trigger_value(name, value, raw)
            if formatted is not _OMIT_STAT:
                out[name] = formatted
    return out


def _fallback_summary(g, tag):
    """读取国家对象与 summary 字典；summary 失败时仍保留已获取的国家对象。"""
    co = None
    try:
        co = g._c(tag)
        return co, dict(co.summary() or {})
    except Exception:
        return co, {}


def _fallback_divisions(g, co, arr_fn):
    """读取国家在编师数；对象缺失或读取失败返回 None，调用方不写入该键。"""
    if co is None:
        return None
    try:
        return len(arr_fn(g.p, co.ptr, CO_ARMIES))
    except Exception:
        return None


def _fallback_at_war_via_wars(g, tag):
    """通过 g.wars(tag) 回退读取交战状态，失败时返回 None。"""
    try:
        return bool(g.wars(tag).get("at_war"))
    except Exception:
        return None


def _fallback_at_war(g, tag):
    """优先走轻量级 combat.at_war，失败时回退到 g.wars(tag)。"""
    try:
        import combat as _cb
        return bool(_cb.at_war(g, tag))
    except Exception:
        return _fallback_at_war_via_wars(g, tag)


def _fallback_is_major(g, co, arr_fn):
    """基于 gamestate 主要国家指针数组判断是否为主要国家。"""
    try:
        majors = set(arr_fn(g.p, g.gamestate, O.GS_MAJORS))
        return (co.ptr in majors) if co is not None else None
    except Exception:
        return None


def build_country_stats_fallback(g, tag, arr_fn=_arr):
    """触发器表被禁用或无结果时，构建纯内存国家统计回退字典。"""
    co, out = _fallback_summary(g, tag)
    div_cnt = _fallback_divisions(g, co, arr_fn)
    if div_cnt is not None:
        out["divisions"] = div_cnt
    out["at_war"] = _fallback_at_war(g, tag)
    out["is_major"] = _fallback_is_major(g, co, arr_fn)
    out["unavailable"] = list(_UNAVAILABLE_FALLBACK_STATS)
    out["unavailable_reason"] = (
        "these come from the 1.19.2 trigger table (stats.pkl), which is "
        "disabled on this build; the fields above are live memory reads"
    )
    out["source"] = (
        "memory-only: country summary + at_war / is_major / "
        "divisions; manpower is only reliable for the player "
        "country. NOT the 44-trigger statistics the tool name "
        "suggests"
    )
    return out


def walk_pe_var_registry(g):
    """遍历 PE 动态变量静态注册表链表，返回所有已解码的变量名。"""
    hdr = g.p.try_read(g.p.base + g.PE_VAR_REGISTRY, 0x40)
    if not hdr:
        return []
    sent = struct.unpack_from("<Q", hdr, 0x08)[0]
    node, seen, names = sent, set(), []
    while len(names) < 400:
        raw = g.p.try_read(node, 8)
        if not raw:
            break
        node = struct.unpack("<Q", raw)[0]
        if node == sent or node in seen:
            break
        seen.add(node)
        text = g._msvc_string(node + 0x10)
        if text:
            names.append(text)
    return names


def lookup_pe_label(g, key):
    """读取 PE 动态变量对应的本地化名称；与原键相同视作无词条。"""
    try:
        label = g._pe_dynamic_label(key)
        return (None if label == key else label), None
    except Exception as exc:
        return None, repr(exc)


def try_console_variable(g, key, low, known, label, names, native_val):
    """按 opt-in 控制台路径求值动态变量，返回 (直接响应或 None, console 尝试结果)。"""
    if low in g.CONSOLE_DENY:
        return {
            "ok": False,
            "name": key,
            "known": known,
            "error": (
                "refused: evaluating this variable outside its "
                "subsystem trips an engine assert and kills the "
                "process (see KNOWN_ISSUES #6)"
            ),
        }, None
    console_try = g._console_var(key)
    if not console_try.get("ok"):
        return None, console_try
    return {
        "ok": True,
        "name": key,
        "value": console_try["value"],
        "known": known,
        "loc_label": label,
        "registry_entries": len(names) or None,
        "source": console_try["source"],
        "native_value": native_val,
        "note": (
            "opt-in console path: value came from the developer "
            "command get_var, not a pure memory read"
        ),
    }, console_try


def build_native_var_result(key, value, known, label, names):
    """构造原生内存读取命中时的 script_variable 成功响应。"""
    out = {
        "ok": True,
        "name": key,
        "value": value,
        "known": known,
        "loc_label": label,
        "source": "native-memory",
        "registry_entries": len(names) or None,
        "note": (
            "value read from the country object; the engine's own "
            "name->value lookup is console-only on the PE build "
            "(see KNOWN_ISSUES #6)"
        ),
    }
    if known is False:
        out["alias"] = True
        out["note"] = (
            "legacy alias: this is not a registry name on the "
            "PE build, but it maps to the same quantity"
        )
    return out


def _attach_missing_reason(out, low, known, names):
    """按注册表存在性向未命中响应补充错误原因与相近名称候选。"""
    if known:
        out["error"] = "no native reader for this dynamic variable"
        out["detail"] = (
            "the name IS in the authoritative registry at "
            "0x33DF1D0; it is scope-dependent (state/leader/etc.) "
            "or simply not mapped yet"
        )
        return
    if known is False:
        out["error"] = (
            "not a documented dynamic variable: the engine's "
            "registry does not contain this name"
        )
        near = [n for n in names if low and (low in n or n in low)][:12]
        if near:
            out["similar"] = near
        return
    out["error"] = "no native mapping for this dynamic variable"


def build_missing_var_result(g, key, low, known, label, label_error, names, console_try):
    """构造原生与控制台均无法解析时的 script_variable 诊断响应。"""
    out = {
        "ok": False,
        "available": False,
        "name": key,
        "known": known,
        "registry_entries": len(names) or None,
        "loc_label": label,
        "mapped": list(g.NATIVE_VARS),
    }
    if console_try is not None:
        out["console"] = console_try
    _attach_missing_reason(out, low, known, names)
    if label_error:
        out["label_error"] = label_error
    return out
