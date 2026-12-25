# -*- coding: utf-8 -*-
"""事件本地化领导人与意识形态脚本解析（拆分自 `events_sub/loc.py`）。"""
from __future__ import annotations

import glob
import os
import re

_COUNTRY_LEADER_CACHE = {}
_IDEOLOGY_TYPES_CACHE = {}

_FALLBACK_SUBTYPE_GROUPS = {
    "nazism": "fascism", "gen_nazism": "fascism", "fascism_ideology": "fascism",
    "falangism": "fascism", "rexism": "fascism", "emperor_fascism": "fascism",
    "conservatism": "democratic", "liberalism": "democratic", "socialism": "democratic",
    "populism": "democratic", "marxism": "communism", "leninism": "communism",
    "stalinism": "communism", "anti_revisionism": "communism", "anarchist_communism": "communism",
    "despotism": "neutrality", "oligarchism": "neutrality", "anarchism": "neutrality",
    "moderatism": "neutrality", "centrism": "neutrality",
}

_DEFAULT_START_IDEOLOGY = {
    "GER": "nazism", "SOV": "stalinism", "ITA": "fascism_ideology",
    "JAP": "fascism_ideology", "ENG": "conservatism", "FRA": "liberalism",
    "USA": "liberalism", "CHI": "neutrality", "POL": "despotism",
    "ALB": "despotism", "HUN": "despotism", "ROM": "despotism",
    "BUL": "despotism", "YUG": "despotism", "GRE": "despotism",
    "TUR": "despotism", "SPA": "despotism", "POR": "despotism",
    "SWE": "conservatism", "NOR": "conservatism", "DEN": "conservatism",
    "FIN": "neutrality", "BEL": "liberalism", "HOL": "liberalism",
    "CZE": "conservatism", "AUS": "despotism", "LIT": "despotism",
    "LAT": "despotism", "EST": "despotism", "BRA": "despotism",
    "ARG": "despotism", "MEX": "despotism", "SPR": "despotism",
    "IND": "despotism", "SAF": "liberalism", "CAN": "liberalism",
    "AST": "liberalism", "NZL": "liberalism", "IRE": "liberalism",
}


def _strip_script_comments(text):
    """剥掉 Paradox 脚本的 `#` 行注释。"""
    return re.sub(r"#[^\n]*", "", text)


def _top_level_blocks(text):
    """递归产出 `(key, body, depth)`：所有 `key = { ... }` 块（正向括号配对）。"""
    out = []

    def _rec(txt, depth):
        i, n = 0, len(txt)
        while i < n:
            if txt[i] == "{":
                j = i - 1
                while j >= 0 and txt[j] in " \t\r\n=":
                    j -= 1
                k = j
                while k >= 0 and (txt[k].isalnum() or txt[k] in "_.-"):
                    k -= 1
                name = txt[k + 1:j + 1]
                d, start = 1, i + 1
                i += 1
                while d and i < n:
                    if txt[i] == "{":
                        d += 1
                    elif txt[i] == "}":
                        d -= 1
                    i += 1
                if d == 0:
                    body = txt[start:i - 1]
                    out.append((name, body, depth))
                    _rec(body, depth + 1)
                continue
            i += 1

    _rec(text, 0)
    return out


def _collect_ideology_groups(txt, out):
    """解析一个 ideologies 脚本的 group -> types 关系并累加到 out（仅认每层 depth==0）。"""
    for gkey, gbody, depth in _top_level_blocks(txt):
        if depth != 0 or gkey != "ideologies":
            continue
        for grp, gbody2, d2 in _top_level_blocks(gbody):
            if d2 != 0 or grp in ("types", "dynamic_faction_names", "rules", "modifiers",
                                  "faction_modifiers"):
                continue
            types = []
            for tkey, tbody, d3 in _top_level_blocks(gbody2):
                if d3 == 0 and tkey == "types":
                    types = [k for k, _b, d4 in _top_level_blocks(tbody) if d4 == 0 and k]
            if not types:
                continue
            grp_list = out.setdefault(grp, [])
            for t in types:
                if t not in grp_list:
                    grp_list.append(t)


def _ideology_types():
    """解析 `common/ideologies/*.txt`，返回 `{group: [subtype, ...]}`（按目录缓存）。"""
    try:
        import config as _cfg_i

        gdir = _cfg_i.game_dir(required=False)
    except Exception:
        gdir = None
    ideo_dir = os.path.join(gdir, "common", "ideologies") if gdir else None
    if not (ideo_dir and os.path.isdir(ideo_dir)):
        return {}
    cache_key = os.path.normcase(os.path.abspath(ideo_dir))
    cached = _IDEOLOGY_TYPES_CACHE.get(cache_key)
    if cached is not None:
        return cached
    out = {}
    try:
        paths = sorted(glob.glob(os.path.join(ideo_dir, "*.txt")))
    except Exception:
        paths = []
    for path in paths:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                txt = _strip_script_comments(f.read())
        except OSError:
            continue
        _collect_ideology_groups(txt, out)
    if out:
        _IDEOLOGY_TYPES_CACHE[cache_key] = out
    return out


def _subtypes_of(group):
    """意识形态组 -> 该组全部子意识形态（如 fascism -> [nazism, ...]）。"""
    return list(_ideology_types().get(str(group or "").strip().lower()) or ())


def _ideology_group_of(name):
    """子意识形态或组名 -> 所属主意识形态组（如 nazism -> fascism）。"""
    k = str(name or "").strip().lower()
    if not k:
        return None
    if k in ("fascism", "democratic", "communism", "neutrality"):
        return k
    for grp, subs in _ideology_types().items():
        if k in subs:
            return grp
    return _FALLBACK_SUBTYPE_GROUPS.get(k)


def _character_files_for_tag(char_dir, tu):
    """返回 `[(path, exact_tag_file)]`：精确 `<TAG>.txt` 优先，其余通配文件需按 `<TAG>_` 前缀过滤。"""
    try:
        names = sorted(os.listdir(char_dir))
    except OSError:
        return []
    exact_name = (tu + ".txt").lower()
    exact, extra = [], []
    for fn in names:
        fl = fn.lower()
        if not fl.endswith(".txt"):
            continue
        full = os.path.join(char_dir, fn)
        if fl == exact_name:
            exact.append((full, True))
        elif tu.lower() in fl:
            extra.append((full, False))
    return exact + extra


def _parse_leaders_from_file(path, tu, is_exact, out):
    """从单个角色脚本提取 `{ideology: character_key}`；非精确 TAG 文件仅收录 `<TAG>_` 前缀角色。"""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            txt = _strip_script_comments(f.read())
    except OSError:
        return
    pref = tu + "_"
    for ckey, body, depth in _top_level_blocks(txt):
        if depth != 1 or not ckey or not ckey[0].isalpha():
            continue
        if ckey in ("characters", "portraits", "traits"):
            continue
        if not is_exact and not ckey.upper().startswith(pref):
            continue
        for m in re.finditer(r"\bcountry_leader\s*=\s*\{", body):
            i, d2 = m.end(), 1
            while d2 and i < len(body):
                ch = body[i]
                d2 += 1 if ch == "{" else (-1 if ch == "}" else 0)
                i += 1
            mi = re.search(r"\bideology\s*=\s*([A-Za-z0-9_]+)", body[m.end():i - 1])
            if mi:
                out.setdefault(mi.group(1).lower(), ckey)


def _load_country_leaders(tag):
    """从 `common/characters/<TAG>.txt` 解析 `{ideology: character_key}`（进程内缓存）。"""
    tu = str(tag or "").strip().upper()
    if not tu or len(tu) != 3:
        return {}
    if tu in _COUNTRY_LEADER_CACHE:
        return _COUNTRY_LEADER_CACHE[tu]
    try:
        import config as _cfg_l

        gdir = _cfg_l.game_dir(required=False)
    except Exception:
        gdir = None
    char_dir = os.path.join(gdir, "common", "characters") if gdir else None
    if not (char_dir and os.path.isdir(char_dir)):
        return {}
    out = {}
    for path, is_exact in _character_files_for_tag(char_dir, tu):
        _parse_leaders_from_file(path, tu, is_exact, out)
    _COUNTRY_LEADER_CACHE[tu] = out
    return out


__all__ = [
    "_COUNTRY_LEADER_CACHE",
    "_DEFAULT_START_IDEOLOGY",
    "_FALLBACK_SUBTYPE_GROUPS",
    "_IDEOLOGY_TYPES_CACHE",
    "_character_files_for_tag",
    "_collect_ideology_groups",
    "_ideology_group_of",
    "_ideology_types",
    "_load_country_leaders",
    "_parse_leaders_from_file",
    "_strip_script_comments",
    "_subtypes_of",
    "_top_level_blocks",
]
