# -*- coding: utf-8 -*-
"""动态 Scripted Localization 求值与 `[TAG.Get*]` / `$key$` 文本解析。"""
from __future__ import annotations

import re

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
ew_hook = _mk_facade_hook(("events_win", "calling.events_win"))
from .loc import (
    _DEFAULT_START_IDEOLOGY,
    _country_display_name,
    _country_leader_name,
    _expand_dollar_refs,
    _ideology_group_of,
    _lang,
    _load_scripted_loc_defs,
    _lookup_event_loc_fallback,
)

_BRACKET_EXPR_RE = re.compile(r"\[([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*)\]")
_CHECK_VAR_RE = re.compile(
    r"check_variable\s*=\s*\{\s*([A-Za-z0-9_]+)\s*=\s*([-+]?\d+(?:\.\d+)?)\s*\}"
)
_IC_SCRIPTED_VAR_MAP = {
    "GetAscendingAdvisorName": "ger_ascending_advisor",
    "GetAscendedAdvisorName1": "ger_ascended_advisor_1",
    "GetAscendedAdvisorName2": "ger_ascended_advisor_2",
    "GetAscendedAdvisorName3": "ger_ascended_advisor_3",
}
_COUNTRY_NAME_FNS = frozenset({
    "getnamedef", "getnamedefcap", "getname", "getnamecap",
    "getadjective", "getadj", "getnonideologyname", "getnonideologynamecap",
})
# 这些事件以第三方目标国作为 ROOT 作用域触发（并非玩家自身）；若无显式战败/目标国上下文，
# 禁止把玩家国 tag 填进 [Root.GetName]，防止误报“联合王国已经停止抵抗”。
_ROOT_IS_THIRD_PARTY_PREFIXES = ("country_capitulated.",)
_UNHANDLED = object()


def _eval_inner_circle_scripted_loc(sname, eff_tag, lg, g):
    """高频专用：GER_inner_circle.01 核心圈顾问名称（支持离线 mock 的 country_variables）。"""
    var_key = _IC_SCRIPTED_VAR_MAP.get(sname)
    if not var_key:
        return _UNHANDLED
    c_vars = {}
    if g is not None and hasattr(g, "country_variables"):
        try:
            c_vars = g.country_variables(eff_tag) or {}
        except Exception:
            c_vars = {}
    vraw = c_vars.get(var_key)
    if vraw is None:
        return _UNHANDLED
    try:
        vid = int(round(float(vraw)))
    except Exception:
        vid = 0
    if vid == 0:
        return ""
    rec = C._GER_INNER_CIRCLE_MAP.get(vid)
    if not rec:
        return _UNHANDLED
    ckey, zh_fb, en_fb = rec
    loc_v = ew_hook("_lookup_event_loc_fallback", _lookup_event_loc_fallback)(ckey, lg)
    if loc_v:
        loc_v = _expand_dollar_refs(loc_v, lg)
    return loc_v or (zh_fb if lg == "zh" else en_fb)


def _eval_ussr_scripted_loc(sname, lg, g):
    """高频专用：GetTheUSSRName / GetMolotovRibbentropName。"""
    if sname not in ("GetTheUSSRName", "GetMolotovRibbentropName"):
        return _UNHANDLED
    sov_comm = True
    if g is not None:
        try:
            pol_s = g.politics("SOV") or {}
            ide = str(pol_s.get("ruling_ideology") or "").lower()
            if ide:
                sov_comm = (ide == "communism")
        except Exception:
            sov_comm = True
    if sname == "GetTheUSSRName":
        lkey = "SOV_THE_USSR_NAME_COMMUNIST" if sov_comm else "SOV_THE_USSR_NAME_EXILES"
        fb = ("苏联" if sov_comm else "俄罗斯") if lg == "zh" else ("the USSR" if sov_comm else "Russia")
    else:
        lkey = "SOV_MOLOTOV_RIBBENTROP_NAME_COMMUNIST" if sov_comm else "SOV_MOLOTOV_RIBBENTROP_NAME_EXILES"
        fb = ("莫洛托夫-里宾特洛甫条约" if sov_comm else "德俄互不侵犯条约") if lg == "zh" else "Molotov-Ribbentrop Pact"
    return ew_hook("_lookup_event_loc_fallback", _lookup_event_loc_fallback)(lkey, lg) or fb


def _read_completed_focus_keys(g, eff_tag):
    """只读读取指定国家已完成国策键集合。"""
    if g is None or not hasattr(g, "completed_focuses"):
        return set()
    try:
        rf = g.completed_focuses(eff_tag) or []
        if isinstance(rf, dict):
            rf = rf.get("focuses") or []
        return {f if isinstance(f, str) else f.get("key") for f in rf}
    except Exception:
        return set()


def _build_scripted_loc_leg_state(g, eff_tag):
    """构造 `legality._eval_tristate` 所需的只读国家状态字典。"""
    try:
        import legality as _leg_sl
    except Exception:
        return None, {}
    gov = None
    ideas = None
    if g is not None:
        try:
            pol_sl = g.politics(eff_tag) if hasattr(g, "politics") else None
            if isinstance(pol_sl, dict):
                gov = pol_sl.get("ruling_ideology")
                if pol_sl.get("active_ideas") is not None:
                    ideas = set(pol_sl.get("active_ideas") or ())
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('events_sub.loc_resolve._build_scripted_loc_leg_state', _diag_e)
        if gov is None:
            try:
                gov = _leg_sl.ruling_ideology(g, eff_tag)
            except Exception:
                gov = None
    if gov is None and eff_tag == "GER":
        gov = "fascism"
    return _leg_sl, {
        "tag": eff_tag,
        "government": gov,
        "focuses": _read_completed_focus_keys(g, eff_tag),
        "active_ideas": ideas,
    }


def _resolve_lkey_text(lkey, lg):
    """将命中的 scripted_loc `localization_key` 解析为展开后的文本。"""
    if lkey == "empty_key":
        return ""
    val = ew_hook("_lookup_event_loc_fallback", _lookup_event_loc_fallback)(lkey, lg)
    return _expand_dollar_refs(val, lg) if val else None


def _eval_scripted_loc_entry(trig_txt, lkey, eff_tag, lg, g, cache_box):
    """求值单条 `defined_text` 条目；命中则返回文本（可能为空串或 None），未命中返回 `_UNHANDLED`。"""
    t_clean = trig_txt.strip()
    if not t_clean:
        return _resolve_lkey_text(lkey, lg)
    m_cv = _CHECK_VAR_RE.fullmatch(t_clean)
    if m_cv:
        if g is None or not hasattr(g, "country_variables"):
            return _UNHANDLED
        if cache_box["c_vars"] is None:
            try:
                cache_box["c_vars"] = g.country_variables(eff_tag) or {}
            except Exception:
                cache_box["c_vars"] = {}
        got_v = cache_box["c_vars"].get(m_cv.group(1).lower())
        if got_v is not None and abs(float(got_v) - float(m_cv.group(2))) < 1e-3:
            return _resolve_lkey_text(lkey, lg)
        return _UNHANDLED
    if cache_box["leg_st"] is None:
        cache_box["leg_mod"], cache_box["leg_st"] = _build_scripted_loc_leg_state(g, eff_tag)
    lm, lst = cache_box["leg_mod"], cache_box["leg_st"]
    if lm is not None and lst and lm._eval_tristate(t_clean, lst, []) is True:
        return _resolve_lkey_text(lkey, lg)
    return _UNHANDLED


_ZH_IDEOLOGY_FALLBACK = {
    "fascism": "法西斯",
    "democratic": "民主主义",
    "communism": "共产主义",
    "neutrality": "中立主义",
}


def _eval_builtin_macro(sname, eff_tag, lg, g):
    """引擎内置宏：GetLeader / GetRulingIdeology 家族（不在 scripted_localisation）。"""
    if sname in ("GetLeader", "GetLeaderName"):
        return _country_leader_name(eff_tag, lg, g=g)
    if sname in ("GetRulingIdeology", "GetRulingIdeologyNoun", "GetIdeologyName",
                 "GetIdeologyNameWithCaps"):
        ideo = None
        if g is not None:
            try:
                import legality as _leg_ri

                ideo = _leg_ri.ruling_ideology(g, eff_tag)
            except Exception:
                try:
                    ideo = (g.politics(eff_tag) or {}).get("ruling_ideology")
                except Exception:
                    ideo = None
        if not ideo:
            ideo = _DEFAULT_START_IDEOLOGY.get(eff_tag)
        if ideo:
            key_l = str(ideo).strip().lower()
            grp = _ideology_group_of(key_l)
            lookup = ew_hook("_lookup_event_loc_fallback", _lookup_event_loc_fallback)
            cand_keys = [key_l, "ideology_" + key_l]
            if grp and grp != key_l:
                cand_keys.extend((grp, "ideology_" + grp))
            for lk in cand_keys:
                val = lookup(lk, lg)
                if val:
                    return val
            if lg == "zh":
                return _ZH_IDEOLOGY_FALLBACK.get(key_l) or _ZH_IDEOLOGY_FALLBACK.get(grp or "")
        return None
    return _UNHANDLED


def _eval_scripted_loc(name, scope_tag, lg, g=None, root_tag=None):
    """求值常见动态 Scripted Localization（德国核心圈变量 / 苏联国名 / 通用规则）。"""
    sname = str(name or "").strip()
    if not sname:
        return None
    eff_tag = str(scope_tag or root_tag or "GER").upper()

    builtin = _eval_builtin_macro(sname, eff_tag, lg, g)
    if builtin is not _UNHANDLED:
        return builtin

    ic_res = _eval_inner_circle_scripted_loc(sname, eff_tag, lg, g)
    if ic_res is not _UNHANDLED:
        return ic_res

    ussr_res = _eval_ussr_scripted_loc(sname, lg, g)
    if ussr_res is not _UNHANDLED:
        return ussr_res

    entries = _load_scripted_loc_defs().get(sname)
    if not entries:
        return None
    cache_box = {"c_vars": None, "leg_mod": None, "leg_st": None}
    for trig_txt, lkey in entries:
        res = _eval_scripted_loc_entry(trig_txt, lkey, eff_tag, lg, g, cache_box)
        if res is not _UNHANDLED:
            return res
    return None


def _infer_from_tag(event_id, root_u, lg, g):
    """在事件上下文未给出显式 FROM 时，从事件 ID 片段与 3 字母国别前缀启发式推导 FROM。"""
    if not event_id:
        return None
    eid_s = str(event_id)
    eid_low = eid_s.lower()
    for hint, htag in C._EVENT_ID_FROM_HINTS:
        if hint in eid_low and htag != root_u:
            return htag
    m_pref = re.match(r"^([A-Z]{3})_", eid_s)
    if not m_pref:
        return None
    cand_t = m_pref.group(1)
    if cand_t in C._NON_COUNTRY_PREFS or cand_t == root_u:
        return None
    if _country_display_name(cand_t, "GetName", lg, g=g):
        return cand_t
    return None


def _resolve_scope_chain(scope_parts, root_u, from_u, ff_u=None, is_operative_ev=False):
    """解析单层/多层事件作用域链（ROOT / FROM / FROM.FROM / TAG）。"""
    chain = [str(x).upper() for x in scope_parts]
    if len(chain) == 1:
        s0 = chain[0]
        if s0 == "ROOT":
            return root_u
        if s0 == "FROM":
            return from_u
        if len(s0) == 3 and s0.isalpha():
            return s0
        return None
    if len(chain) == 2:
        if chain == ["FROM", "FROM"]:
            return root_u if is_operative_ev else ff_u
        if chain[0] == "ROOT" and chain[1] == "FROM":
            return from_u
        if chain[0] == "FROM" and chain[1] == "ROOT":
            return root_u
    if len(chain) == 3:
        if chain == ["ROOT", "FROM", "FROM"]:
            return ff_u
        if chain == ["FROM", "FROM", "FROM"]:
            return None
    return None


def _scope_is_unresolved(scope_parts, root_u, from_u, ff_u, is_operative_ev):
    """作用域链形状合法但目标国读不到时返回 True（供语义化占位符降级）。"""
    chain = [str(x).upper() for x in scope_parts]
    if not chain:
        return False
    if not all(c in ("ROOT", "FROM") or (len(c) == 3 and c.isalpha()) for c in chain):
        return False
    return _resolve_scope_chain(scope_parts, root_u, from_u, ff_u, is_operative_ev) is None


def _fallback_dynamic_token(
    scope_parts, fn_name, lg, from_u, is_operative_ev, g, root_u=None, ff_u=None,
):
    """对无法零注入读取动态特工/发送方时的可读语义降级，避免满屏裸占位符。"""
    sc_l = [str(x).lower() for x in scope_parts]
    fn_l = str(fn_name or "").lower()
    if sc_l == ["this"]:
        if fn_l in ("getname", "getnamecap", "getnamedef", "getnamedefcap"):
            return ("该特工" if is_operative_ev else "当事方") if lg == "zh" else ("the operative" if is_operative_ev else "the subject")
        if fn_l in ("getshehe", "getheshe"):
            return "其" if lg == "zh" else "they"
        if fn_l in ("getherhis", "gethisher"):
            return "其" if lg == "zh" else "their"
        if fn_l in ("getherselfhimself", "gethimselfherself"):
            return "自己" if lg == "zh" else "themselves"
    if sc_l == ["from"]:
        if fn_l == "getagency":
            cn = _country_display_name(from_u, "GetAdjective", lg, g=g) if from_u else None
            if cn:
                return ("%s情报机构" % cn) if lg == "zh" else ("%s Intelligence" % cn)
            return "敌方情报机构" if lg == "zh" else "a foreign intelligence agency"
        if is_operative_ev and not from_u:
            if fn_l in ("getadjective", "getadj"):
                return "敌方" if lg == "zh" else "Foreign"
            if fn_l in ("getnamedef", "getnamedefcap", "getname", "getnamecap"):
                return "敌国" if lg == "zh" else "a foreign power"
    if fn_l in ("getname", "getnamecap", "getnamedef", "getnamedefcap",
                "getadjective", "getadj", "getnonideologyname", "getnonideologynamecap"):
        if _scope_is_unresolved(scope_parts, root_u, from_u, ff_u, is_operative_ev):
            return "某国" if lg == "zh" else "another country"
    if fn_l in ("getleader", "getleadername", "getrulingideology",
                "getrulingideologynoun", "getideologyname", "getideologynamewithcaps"):
        if _scope_is_unresolved(scope_parts, root_u, from_u, ff_u, is_operative_ev):
            if lg == "zh":
                return "另一位领导人" if fn_l.startswith("getleader") else "某种意识形态"
            return "another leader" if fn_l.startswith("getleader") else "some ideology"
    return None


def _replace_bracket_expr(expr, raw_match, root_u, from_u, ff_u, lg, is_operative_ev, g):
    """解析单个 `[...]` 本地化占位表达式，无法解析时原样返回 `raw_match`。"""
    parts = expr.split(".")
    if len(parts) == 1:
        ev = _eval_scripted_loc(parts[0], root_u, lg, g=g, root_tag=root_u)
        return ev if ev is not None else raw_match
    if len(parts) < 2:
        return raw_match
    scope_parts, fn = parts[:-1], parts[-1]
    if len(scope_parts) == 1 and scope_parts[0].isdigit() and fn.lower() in ("getname", "getnamecap"):
        st_name = ew_hook("_lookup_event_loc_fallback", _lookup_event_loc_fallback)(
            "STATE_" + scope_parts[0], lg
        )
        if st_name:
            return _expand_dollar_refs(st_name, lg)
    sc_tag = _resolve_scope_chain(scope_parts, root_u, from_u, ff_u, is_operative_ev)
    if fn.lower() in _COUNTRY_NAME_FNS:
        if sc_tag:
            nm = _country_display_name(sc_tag, fn, lg, g=g)
            if nm:
                return nm
        fb = _fallback_dynamic_token(
            scope_parts, fn, lg, from_u, is_operative_ev, g, root_u=root_u, ff_u=ff_u
        )
        return fb if fb is not None else raw_match
    fb = _fallback_dynamic_token(
        scope_parts, fn, lg, from_u, is_operative_ev, g, root_u=root_u, ff_u=ff_u
    )
    if fb is not None:
        return fb
    ev = _eval_scripted_loc(fn, sc_tag or root_u, lg, g=g, root_tag=root_u)
    return ev if ev is not None else raw_match


def resolve_loc_text(text, lang="zh", g=None, root_tag=None, from_tag=None, event_id=None,
                     from_from_tag=None):
    """将 HOI4 本地化文本中的 `$key$`、`[TAG.GetNameDef*]` 与动态 Scripted Loc 解析为可读文本。"""
    if not text:
        return ""
    lg = _lang(lang)
    cur = _expand_dollar_refs(str(text), lg)
    explicit_root = root_tag is not None
    if root_tag is None and g is not None:
        try:
            root_tag = g.player_tag()
        except Exception:
            root_tag = None
    root_u = str(root_tag or "GER").upper()
    from_u = str(from_tag).upper() if from_tag else _infer_from_tag(event_id, root_u, lg, g)
    ff_u = str(from_from_tag).upper() if from_from_tag else None

    if "[" in cur and "]" in cur:
        eid_low = str(event_id or "").lower()
        is_operative_ev = bool(event_id and "operative" in eid_low)
        # 仅当调用方未显式给出 root_tag 时，阻止把玩家国填入第三方投降新闻的 [Root.GetName]
        eff_root_u = (
            None
            if (not explicit_root and eid_low.startswith(_ROOT_IS_THIRD_PARTY_PREFIXES))
            else root_u
        )
        cur = _BRACKET_EXPR_RE.sub(
            lambda m: _replace_bracket_expr(
                m.group(1), m.group(0), eff_root_u, from_u, ff_u, lg, is_operative_ev, g
            ),
            cur,
        )
        if "$" in cur:
            cur = _expand_dollar_refs(cur, lg)
    return cur
