# -*- coding: utf-8 -*-
"""事件本地化基础层：全量 yml 索引、scripted_loc 规则加载、国家显示名、`$key$` 展开与核心圈槽位。"""
from __future__ import annotations

import glob
import os
import re

import offsets_win as _OW

from . import constants as C
from ._facade import ew_hook
from .leaders import (
    _COUNTRY_LEADER_CACHE,
    _DEFAULT_START_IDEOLOGY,
    _collect_ideology_groups,
    _ideology_group_of,
    _ideology_types,
    _load_country_leaders,
    _strip_script_comments,
    _subtypes_of,
    _top_level_blocks,
)

_LOC_REEXPORTS = (
    _COUNTRY_LEADER_CACHE,
    _collect_ideology_groups,
    _ideology_group_of,
    _ideology_types,
    _strip_script_comments,
    _top_level_blocks,
)

_LOC_LINE_RE = re.compile(r'^\s*([A-Za-z0-9_.\-]+):\d*\s*"((?:[^"\\]|\\.)*)"\s*(?:#.*)?$')
_DOLLAR_REF_RE = re.compile(r"\$([A-Za-z0-9_.\-]+)\$")


def _lang(lang):
    """将语言参数规范化为 `"zh"` 或 `"en"`。"""
    return "zh" if str(lang).lower().startswith(("zh", "cn")) else "en"


def _extract_event_text_key(raw):
    """提取事件 title/desc 脚本键，兼容字符串与条件块 `[('text', key), ('trigger', ...)]`。"""
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, (list, tuple)) and len(item) == 2 and item[0] == "text" and isinstance(item[1], str):
                return item[1].strip()
    return ""


def _scan_loc_dir(sub, idx):
    """扫描单个 localisation 目录中的 `.yml` 文件并写入键值表。"""
    if not os.path.isdir(sub):
        return
    for fn in sorted(os.listdir(sub)):
        if not fn.lower().endswith(".yml"):
            continue
        try:
            with open(os.path.join(sub, fn), encoding="utf-8-sig", errors="replace") as fh:
                for ln in fh:
                    m = _LOC_LINE_RE.match(ln)
                    if m:
                        idx[m.group(1)] = m.group(2).replace('\\"', '"')
        except OSError:
            continue


def _load_full_loc(lg):
    """懒加载游戏目录 localisation/<lang>/*.yml 全量本地化键表（首次约 0.25s，内存常驻）。"""
    if lg in C._FULL_LOC_CACHE:
        return C._FULL_LOC_CACHE[lg]
    idx = {}
    try:
        import config as _cfg
        gd = _cfg.game_dir(required=False)
        if gd:
            lsub = "simp_chinese" if lg == "zh" else "english"
            ldir = os.path.join(gd, "localisation", lsub)
            for sub in (ldir, os.path.join(ldir, "replace")):
                _scan_loc_dir(sub, idx)
    except Exception:
        idx = {}
    C._FULL_LOC_CACHE[lg] = idx
    return idx


def _lookup_event_loc_fallback(key, lg):
    """当旧缓存 evdb 中条件标题/描述为空串或遇到 `$key$` 引用时，即时从本地化表兜底翻译。"""
    if not key:
        return ""
    val = ew_hook("_load_full_loc", _load_full_loc)(lg).get(key)
    if val:
        return val
    try:
        import loc as _loc
        v2 = _loc.get(key)
        if v2:
            return v2
    except Exception:
        pass
    return ""


def _extract_brace_block(text, start):
    """从 `{` 之后的索引 `start` 匹配到配对的 `}`，返回 `(内部文本, 闭合后索引)`。"""
    pos, depth = start, 1
    limit = len(text)
    while depth and pos < limit:
        ch = text[pos]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        pos += 1
    return text[start:pos - 1], pos


def _parse_scripted_loc_entries(body):
    """解析单个 `defined_text` 块内的全部 `text = { trigger = ... localization_key = ... }` 项。"""
    entries = []
    for tm in re.finditer(r"\btext\s*=\s*\{", body):
        tb, _ = _extract_brace_block(body, tm.end())
        lk_m = re.search(r"\blocalization_key\s*=\s*([A-Za-z0-9_.\-]+)", tb)
        if not lk_m:
            continue
        trig_txt = ""
        tr_m = re.search(r"\btrigger\s*=\s*\{", tb)
        if tr_m:
            trig_txt, _ = _extract_brace_block(tb, tr_m.end())
        entries.append((trig_txt, lk_m.group(1)))
    return entries


def _parse_scripted_loc_file(fp, defs):
    """读取并解析单个 scripted_localisation 脚本文件。"""
    try:
        with open(fp, encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
    except OSError:
        return
    clean = re.sub(r"#[^\n]*", "", raw)
    for m in re.finditer(r"\bdefined_text\s*=\s*\{", clean):
        body, _ = _extract_brace_block(clean, m.end())
        nm_m = re.search(r"\bname\s*=\s*([A-Za-z0-9_]+)", body)
        if not nm_m:
            continue
        entries = _parse_scripted_loc_entries(body)
        if entries:
            defs[nm_m.group(1)] = entries


def _load_scripted_loc_defs():
    """懒加载 common/scripted_localisation/*.txt 中高频 defined_text 规则（仅纯只读解析）。"""
    if "defs" in C._SCRIPTED_LOC_CACHE:
        return C._SCRIPTED_LOC_CACHE["defs"]
    defs = {}
    try:
        import config as _cfg
        gd = _cfg.game_dir(required=False)
        if gd:
            sdir = os.path.join(gd, "common", "scripted_localisation")
            if os.path.isdir(sdir):
                for fp in sorted(glob.glob(os.path.join(sdir, "*.txt"))):
                    _parse_scripted_loc_file(fp, defs)
    except Exception:
        defs = {}
    C._SCRIPTED_LOC_CACHE["defs"] = defs
    return defs


def _live_country_name(g, tu, is_adj):
    """从活进程零注入读取 CCountry 当前政体国名或形容词，不可用时返回 None。"""
    if g is None or getattr(g, "p", None) is None or not hasattr(g, "country"):
        return None
    try:
        from domains._shared import item_name as _it_nm
        co = g.country(tu)
        off = _OW.CO_ADJECTIVE if is_adj else _OW.CO_NAME
        live_nm = _it_nm(g.p, co.ptr + off)
        if live_nm and live_nm.strip():
            return live_nm.strip()
    except Exception:
        pass
    return None


def _country_loc_candidates(tu, is_adj, is_non_ideo):
    """按请求类型构造国家本地化候选键优先序。"""
    if is_adj:
        return [tu + "_ADJ", tu + "_fascism_ADJ", tu + "_democratic_ADJ", tu + "_communism_ADJ", tu + "_neutrality_ADJ"]
    if is_non_ideo:
        return [tu, tu + "_neutrality", tu + "_DEF", tu + "_neutrality_DEF"]
    return [tu + "_DEF", tu, tu + "_neutrality_DEF", tu + "_fascism_DEF", tu + "_democratic_DEF", tu + "_communism_DEF"]


def _country_display_name(tag, kind, lg, g=None):
    """获取国家实时名称或形容词（优先零注入读活进程 CCountry+CO_NAME/CO_ADJECTIVE）。"""
    tu = str(tag or "").strip().upper()
    if not tu or len(tu) != 3:
        return None
    # HOI4 内部脚本别名：SOU 为苏联动态标签别名
    if tu == "SOU":
        tu = "SOV"
    kind_l = str(kind or "").lower()
    is_adj = kind_l in ("getadjective", "getadj")
    is_non_ideo = kind_l in ("getnonideologyname", "getnonideologynamecap")
    if not is_non_ideo:
        live_nm = _live_country_name(g, tu, is_adj)
        if live_nm:
            return live_nm
    full_loc = ew_hook("_load_full_loc", _load_full_loc)(lg)
    if full_loc:
        for ck in _country_loc_candidates(tu, is_adj, is_non_ideo):
            v = full_loc.get(ck)
            if v:
                return v
    ent = C._BUILTIN_COUNTRY_NAMES.get(tu)
    if not ent:
        return None
    if lg == "zh":
        return ent[1] if is_adj else ent[0]
    res = ent[3] if is_adj else ent[2]
    if kind_l.endswith("cap") and res:
        res = res[0].upper() + res[1:]
    return res


# ---------------------------------------------------------------- GetLeader 宏
def _country_leader_name(tag, lg, g=None):
    """`[TAG.GetLeader]` 的可读文本：静态解析 + 执政意识形态匹配（0 注入）。"""
    leaders = _load_country_leaders(tag)
    if not leaders:
        return None
    ideo = None
    if g is not None:
        try:
            import legality as _leg_ld

            ideo = _leg_ld.ruling_ideology(g, tag)
        except Exception:
            try:
                pol = g.politics(tag) or {}
                ideo = pol.get("ruling_ideology")
            except Exception:
                ideo = None
    if not ideo:
        ideo = _DEFAULT_START_IDEOLOGY.get(str(tag or "").upper())
    ckey = None
    if ideo:
        key_l = str(ideo).strip().lower()
        ckey = leaders.get(key_l)
        if not ckey:
            subs = _subtypes_of(key_l)
            cands = [leaders.get(s) for s in subs if leaders.get(s)]
            if cands:
                ckey = cands[0]
    if not ckey and len(leaders) == 1:
        ckey = next(iter(leaders.values()))
    if not ckey:
        return None
    lookup = ew_hook("_lookup_event_loc_fallback", _lookup_event_loc_fallback)
    nm = lookup(ckey, lg)
    if nm:
        return _expand_dollar_refs(nm, lg) or nm
    return ckey


def _expand_dollar_refs(text, lg, max_depth=5):
    """递归展开本地化中的 `$key$` 引用（如 `$TOA_ven_blockade.1.t$`、`$todt$`）。"""
    if not text or "$" not in text:
        return text or ""
    cur = str(text)
    lookup = ew_hook("_lookup_event_loc_fallback", _lookup_event_loc_fallback)
    for _ in range(max_depth):
        changed = False

        def _rep(m):
            nonlocal changed
            val = lookup(m.group(1), lg)
            if val and val != m.group(0):
                changed = True
                return val
            return m.group(0)

        cur = _DOLLAR_REF_RE.sub(_rep, cur)
        if not changed or "$" not in cur:
            break
    return cur


def _decode_inner_circle_var(c_vars, var_name, lg):
    """将德国核心圈顾问变量值解码为 `{id, key, name}`。"""
    raw_v = c_vars.get(var_name)
    if raw_v is None:
        return None
    try:
        vid = int(round(float(raw_v)))
    except Exception:
        return None
    if vid <= 0:
        return None
    rec = C._GER_INNER_CIRCLE_MAP.get(vid)
    if not rec:
        return {"id": vid, "key": None, "name": "advisor#%d" % vid}
    ckey, zh_fb, en_fb = rec
    loc_nm = ew_hook("_lookup_event_loc_fallback", _lookup_event_loc_fallback)(ckey, lg)
    if loc_nm and "$" in loc_nm:
        loc_nm = _expand_dollar_refs(loc_nm, lg)
    return {"id": vid, "key": ckey, "name": loc_nm or (zh_fb if lg == "zh" else en_fb)}


def ger_inner_circle_slots(g, lang="zh", tag="GER"):
    """零注入解析德国核心圈当前正在崛起与已就位的 3 席顾问（供 GER_inner_circle.01 决策）。"""
    lg = _lang(lang)
    c_vars = {}
    if g is not None and hasattr(g, "country_variables"):
        try:
            c_vars = g.country_variables(tag) or {}
        except Exception:
            c_vars = {}
    if not c_vars:
        return None
    out = {
        "ascending": _decode_inner_circle_var(c_vars, "ger_ascending_advisor", lg),
        "slot_1": _decode_inner_circle_var(c_vars, "ger_ascended_advisor_1", lg),
        "slot_2": _decode_inner_circle_var(c_vars, "ger_ascended_advisor_2", lg),
        "slot_3": _decode_inner_circle_var(c_vars, "ger_ascended_advisor_3", lg),
    }
    return out if any(v is not None for v in out.values()) else None
