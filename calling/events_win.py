# -*- coding: utf-8 -*-
"""Event tooling for the PE (Windows) build of HOI4 1.19.5.

Two halves
----------
static : research/windows/evdb_win.pkl -- every country_event / news_event /
         state_event / unit_leader_event in the game's own scripts, with its
         options, their effects, ai_chance and trigger, plus the localized
         title/description/option text for English and Simplified Chinese.
         Rebuild with:  python research/windows/wevdb.py build

live   : a `CEventWindow` object is created on demand when a popup is shown.
         Its constructor stores the pending `CEvent*` at +0x68:

             CEventWindow  +0x58  owner
                           +0x60  int
                           +0x68  CEvent*        <- the event being shown
             CEvent        +0x20  std::string id  ("GER_rhineland")
                           +0x368 CPdxArray<CEventOption*> data
                           +0x370 u32 count, +0x374 u32 capacity

         (All of this is disassembly-verified: CEventWindow ctor 0x12C5D88,
          CEvent ctor 0x120BD50, option array cross-checked against a 1-option
          and a 3-option event.)

Nothing here writes to the game: the reader is pure ReadProcessMemory.
"""
import os
import pickle
import struct
import subprocess
import sys

import offsets_win as _OW

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

EVT_VTS = _OW.EVENT_EVT_VTS        # CEvent primary / secondary vtable
WND_VTS = _OW.EVENT_WND_VTS        # CEventWindow's four vtables
WND_OFF_EVENT = _OW.EVENT_WND_OFF_EVENT  # CEventWindow -> CEvent*
EVT_OFF_ID = _OW.EVENT_OFF_ID            # CEvent -> std::string id
EVT_OFF_OPTS = _OW.EVENT_OFF_OPTS        # CEvent -> CPdxArray<CEventOption*>
EVT_OFF_COUNT = _OW.EVENT_OFF_COUNT      # u32 option count (+0x370 is NOT the count)

_DB = None


def db_path():
    return os.path.join(ROOT, "research", "windows", "evdb_win.pkl")


def build_db(quiet=True):
    """Regenerate the pickle from the installed game files."""
    script = os.path.join(ROOT, "research", "windows", "wevdb.py")
    r = subprocess.run([sys.executable, script, "build"],
                       cwd=os.path.dirname(script),
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("wevdb build failed: %s" % (r.stderr or r.stdout)[-400:])
    return r.stdout.strip()


def load_db(auto_build=True):
    global _DB
    if _DB is not None:
        return _DB
    import safe_cache
    path = db_path()
    if not safe_cache.exists(path):
        if not auto_build:
            raise RuntimeError("event db missing: run `python research/windows/wevdb.py build`")
        build_db()
    _DB = safe_cache.load(path)
    return _DB


def _lang(lang):
    return "zh" if str(lang).lower().startswith(("zh", "cn")) else "en"


_EXTRA_LOC_CACHE = {}
_FULL_LOC_CACHE = {}
_SCRIPTED_LOC_CACHE = {}

# 德国核心圈 7 位顾问 ID -> (脚本键, 中文名, 英文名)（来源: common/scripted_localisation/WUW_GER_scripted_loc.txt）
_GER_INNER_CIRCLE_MAP = {
    1: ("GER_fritz_todt", "弗里茨·托特", "Fritz Todt"),
    2: ("GER_albert_speer", "阿尔伯特·施佩尔", "Albert Speer"),
    3: ("GER_hermann_goring", "赫尔曼·戈林", "Hermann Göring"),
    4: ("GER_heinrich_himmler", "海因里希·希姆莱", "Heinrich Himmler"),
    5: ("GER_joseph_goebbels", "约瑟夫·戈培尔", "Joseph Goebbels"),
    6: ("GER_rudolf_hess", "鲁道夫·赫斯", "Rudolf Hess"),
    7: ("GER_martin_bormann", "马丁·鲍曼", "Martin Bormann"),
}

# 离线无游戏目录/无活内存时的常见国家中英文显示名兜底
_BUILTIN_COUNTRY_NAMES = {
    "GER": ("德国", "德国的", "Germany", "German"),
    "SOV": ("苏联", "苏联的", "the Soviet Union", "Soviet"),
    "JAP": ("日本", "日本的", "Japan", "Japanese"),
    "USA": ("美国", "美国的", "the United States", "American"),
    "ENG": ("英国", "英国的", "the United Kingdom", "British"),
    "FRA": ("法国", "法国的", "France", "French"),
    "ITA": ("意大利", "意大利的", "Italy", "Italian"),
    "POL": ("波兰", "波兰的", "Poland", "Polish"),
    "SWI": ("瑞士", "瑞士的", "Switzerland", "Swiss"),
    "PER": ("伊朗", "伊朗的", "Iran", "Iranian"),
    "VEN": ("委内瑞拉", "委内瑞拉的", "Venezuela", "Venezuelan"),
    "CHI": ("中国", "中国的", "China", "Chinese"),
    "ROM": ("罗马尼亚", "罗马尼亚的", "Romania", "Romanian"),
    "HUN": ("匈牙利", "匈牙利的", "Hungary", "Hungarian"),
    "FIN": ("芬兰", "芬兰的", "Finland", "Finnish"),
    "SPA": ("西班牙", "西班牙的", "Spain", "Spanish"),
    "TUR": ("土耳其", "土耳其的", "Turkey", "Turkish"),
    "SWE": ("瑞典", "瑞典的", "Sweden", "Swedish"),
}

# 从事件 ID 片段启发式推断常见 FROM 国家（仅在事件上下文未给出显式 FROM 且不等于本国时启用）
_EVENT_ID_FROM_HINTS = (
    ("switzerland", "SWI"),
    ("toa_ven_", "VEN"),
    ("ven_blockade", "VEN"),
    ("per_imperial", "PER"),
    ("persia", "PER"),
    ("japan", "JAP"),
    ("soviet", "SOV"),
    ("turkey", "TUR"),
    ("greece", "GRE"),
    ("bulgaria", "BUL"),
    ("czech", "CZE"),
    ("poland", "POL"),
    ("austria", "AUS"),
    ("hungary", "HUN"),
    ("romania", "ROM"),
    ("italy", "ITA"),
    ("france", "FRA"),
    ("britain", "ENG"),
    ("spain", "SPR"),
    ("finland", "FIN"),
    ("sweden", "SWE"),
    ("norway", "NOR"),
    ("denmark", "DEN"),
    ("china", "CHI"),
)


def _extract_event_text_key(raw):
    """提取事件 title/desc 脚本键，兼容字符串与条件块 `[('text', key), ('trigger', ...)]`。"""
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, (list, tuple)) and len(item) == 2 and item[0] == "text" and isinstance(item[1], str):
                return item[1].strip()
    return ""


def _load_full_loc(lg):
    """懒加载游戏目录 localisation/<lang>/*.yml 全量本地化键表（首次约 0.25s，内存常驻）。"""
    if lg in _FULL_LOC_CACHE:
        return _FULL_LOC_CACHE[lg]
    idx = {}
    try:
        import config as _cfg
        import re as _re
        gd = _cfg.game_dir(required=False)
        if gd:
            lsub = "simp_chinese" if lg == "zh" else "english"
            ldir = os.path.join(gd, "localisation", lsub)
            # 允许引号后带行尾 `# 注释`（如 `STATE_152: "上奥地利" #was Upper Austria`）
            line_re = _re.compile(r'^\s*([A-Za-z0-9_.\-]+):\d*\s*"((?:[^"\\]|\\.)*)"\s*(?:#.*)?$')
            for sub in (ldir, os.path.join(ldir, "replace")):
                if not os.path.isdir(sub):
                    continue
                for fn in sorted(os.listdir(sub)):
                    if not fn.lower().endswith(".yml"):
                        continue
                    try:
                        with open(os.path.join(sub, fn), encoding="utf-8-sig", errors="replace") as fh:
                            for ln in fh:
                                m = line_re.match(ln)
                                if m:
                                    idx[m.group(1)] = m.group(2).replace('\\"', '"')
                    except OSError:
                        continue
    except Exception:
        idx = {}
    _FULL_LOC_CACHE[lg] = idx
    return idx


def _lookup_event_loc_fallback(key, lg):
    """当旧缓存 evdb 中条件标题/描述为空串或遇到 `$key$` 引用时，即时从本地化表兜底翻译。"""
    if not key:
        return ""
    val = _load_full_loc(lg).get(key)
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


def _load_scripted_loc_defs():
    """懒加载 common/scripted_localisation/*.txt 中高频 defined_text 规则（仅纯只读解析）。"""
    if "defs" in _SCRIPTED_LOC_CACHE:
        return _SCRIPTED_LOC_CACHE["defs"]
    defs = {}
    try:
        import config as _cfg
        import glob as _glob
        import re as _re
        gd = _cfg.game_dir(required=False)
        if gd:
            sdir = os.path.join(gd, "common", "scripted_localisation")
            if os.path.isdir(sdir):
                for fp in sorted(_glob.glob(os.path.join(sdir, "*.txt"))):
                    try:
                        with open(fp, encoding="utf-8", errors="replace") as _fh:
                            raw = _fh.read()
                    except OSError:
                        continue
                    clean = _re.sub(r"#[^\n]*", "", raw)
                    for m in _re.finditer(r"\bdefined_text\s*=\s*\{", clean):
                        i, d = m.end(), 1
                        while d and i < len(clean):
                            d += 1 if clean[i] == "{" else (-1 if clean[i] == "}" else 0)
                            i += 1
                        body = clean[m.end():i - 1]
                        nm_m = _re.search(r"\bname\s*=\s*([A-Za-z0-9_]+)", body)
                        if not nm_m:
                            continue
                        name = nm_m.group(1)
                        entries = []
                        for tm in _re.finditer(r"\btext\s*=\s*\{", body):
                            j, d2 = tm.end(), 1
                            while d2 and j < len(body):
                                d2 += 1 if body[j] == "{" else (-1 if body[j] == "}" else 0)
                                j += 1
                            tb = body[tm.end():j - 1]
                            lk_m = _re.search(r"\blocalization_key\s*=\s*([A-Za-z0-9_.\-]+)", tb)
                            if not lk_m:
                                continue
                            trig_txt = ""
                            tr_m = _re.search(r"\btrigger\s*=\s*\{", tb)
                            if tr_m:
                                k2, d3 = tr_m.end(), 1
                                while d3 and k2 < len(tb):
                                    d3 += 1 if tb[k2] == "{" else (-1 if tb[k2] == "}" else 0)
                                    k2 += 1
                                trig_txt = tb[tr_m.end():k2 - 1]
                            entries.append((trig_txt, lk_m.group(1)))
                        if entries:
                            defs[name] = entries
    except Exception:
        defs = {}
    _SCRIPTED_LOC_CACHE["defs"] = defs
    return defs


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
    # 1) 活进程零注入读取（精确反映当前政体/意识形态国名；non-ideology 跳过直接读基础国名）
    if not is_non_ideo and g is not None and getattr(g, "p", None) is not None and hasattr(g, "country"):
        try:
            from domains._shared import item_name as _it_nm
            co = g.country(tu)
            off = getattr(_OW, "CO_ADJECTIVE", 0x30) if is_adj else getattr(_OW, "CO_NAME", 0x10)
            live_nm = _it_nm(g.p, co.ptr + off)
            if live_nm and live_nm.strip():
                return live_nm.strip()
        except Exception:
            pass
    # 2) 游戏本地化表（含政体后缀优先）
    full_loc = _load_full_loc(lg)
    if full_loc:
        if is_adj:
            cand_keys = [tu + "_ADJ", tu + "_fascism_ADJ", tu + "_democratic_ADJ", tu + "_communism_ADJ", tu + "_neutrality_ADJ"]
        elif is_non_ideo:
            cand_keys = [tu, tu + "_neutrality", tu + "_DEF", tu + "_neutrality_DEF"]
        else:
            cand_keys = [tu + "_DEF", tu, tu + "_neutrality_DEF", tu + "_fascism_DEF", tu + "_democratic_DEF", tu + "_communism_DEF"]
        for ck in cand_keys:
            v = full_loc.get(ck)
            if v:
                return v
    # 3) 内置常用国家中英文兜底
    ent = _BUILTIN_COUNTRY_NAMES.get(tu)
    if ent:
        if lg == "zh":
            return ent[1] if is_adj else ent[0]
        res = ent[3] if is_adj else ent[2]
        if kind.lower().endswith("cap") and res:
            res = res[0].upper() + res[1:]
        return res
    return None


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

    def _decode(var_name):
        raw_v = c_vars.get(var_name)
        if raw_v is None:
            return None
        try:
            vid = int(round(float(raw_v)))
        except Exception:
            return None
        if vid <= 0:
            return None
        rec = _GER_INNER_CIRCLE_MAP.get(vid)
        if not rec:
            return {"id": vid, "key": None, "name": "advisor#%d" % vid}
        ckey, zh_fb, en_fb = rec
        # 优先从游戏本地化展开（支持 $todt$ 等二级引用）
        loc_nm = _lookup_event_loc_fallback(ckey, lg)
        if loc_nm and "$" in loc_nm:
            loc_nm = _expand_dollar_refs(loc_nm, lg)
        name = loc_nm or (zh_fb if lg == "zh" else en_fb)
        return {"id": vid, "key": ckey, "name": name}

    out = {
        "ascending": _decode("ger_ascending_advisor"),
        "slot_1": _decode("ger_ascended_advisor_1"),
        "slot_2": _decode("ger_ascended_advisor_2"),
        "slot_3": _decode("ger_ascended_advisor_3"),
    }
    if any(v is not None for v in out.values()):
        return out
    return None


def _expand_dollar_refs(text, lg, max_depth=5):
    """递归展开本地化中的 `$key$` 引用（如 `$TOA_ven_blockade.1.t$`、`$todt$`）。"""
    import re as _re
    if not text or "$" not in text:
        return text or ""
    cur = str(text)
    pat = _re.compile(r"\$([A-Za-z0-9_.\-]+)\$")
    for _ in range(max_depth):
        changed = False

        def _rep(m):
            nonlocal changed
            k = m.group(1)
            val = _lookup_event_loc_fallback(k, lg)
            if val and val != m.group(0):
                changed = True
                return val
            return m.group(0)

        nxt = pat.sub(_rep, cur)
        cur = nxt
        if not changed or "$" not in cur:
            break
    return cur


def _eval_scripted_loc(name, scope_tag, lg, g=None, root_tag=None):
    """求值常见动态 Scripted Localization（德国核心圈变量 / 苏联国名 / 通用 check_variable）。"""
    import re as _re
    sname = str(name or "").strip()
    if not sname:
        return None
    eff_tag = str(scope_tag or root_tag or "GER").upper()

    # 1) 高频专用：GER_inner_circle.01 核心圈顾问名称（支持离线 mock 的 country_variables）
    _ic_var_map = {
        "GetAscendingAdvisorName": "ger_ascending_advisor",
        "GetAscendedAdvisorName1": "ger_ascended_advisor_1",
        "GetAscendedAdvisorName2": "ger_ascended_advisor_2",
        "GetAscendedAdvisorName3": "ger_ascended_advisor_3",
    }
    if sname in _ic_var_map:
        c_vars = {}
        if g is not None and hasattr(g, "country_variables"):
            try:
                c_vars = g.country_variables(eff_tag) or {}
            except Exception:
                c_vars = {}
        vraw = c_vars.get(_ic_var_map[sname])
        if vraw is not None:
            try:
                vid = int(round(float(vraw)))
            except Exception:
                vid = 0
            if vid == 0:
                return ""
            rec = _GER_INNER_CIRCLE_MAP.get(vid)
            if rec:
                ckey, zh_fb, en_fb = rec
                loc_v = _lookup_event_loc_fallback(ckey, lg)
                if loc_v:
                    loc_v = _expand_dollar_refs(loc_v, lg)
                return loc_v or (zh_fb if lg == "zh" else en_fb)

    # 2) 高频专用：GetTheUSSRName / GetMolotovRibbentropName
    if sname in ("GetTheUSSRName", "GetMolotovRibbentropName"):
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
        return _lookup_event_loc_fallback(lkey, lg) or fb

    # 3) 通用 common/scripted_localisation/*.txt 规则求值
    # 2026-12-07: 同时支持 check_variable 与完整 legality._eval_tristate
    # （覆盖 has_government / has_completed_focus / OR / NOT，如 GetAutobahnName /
    # GetStrengthenKriegsmarineName / GetKfdWagenNames / GetReichsWerkeName 等全游戏规则）。
    sdefs = _load_scripted_loc_defs()
    entries = sdefs.get(sname)
    if not entries:
        return None
    c_vars = None
    leg_mod = None
    leg_st = None

    def _get_leg_state():
        nonlocal leg_mod, leg_st
        if leg_st is not None:
            return leg_mod, leg_st
        try:
            import legality as _leg_sl
            leg_mod = _leg_sl
            gov = None
            focuses = set()
            ideas = None
            if g is not None:
                try:
                    pol_sl = g.politics(eff_tag) if hasattr(g, "politics") else None
                    if isinstance(pol_sl, dict):
                        gov = pol_sl.get("ruling_ideology")
                        if pol_sl.get("active_ideas") is not None:
                            ideas = set(pol_sl.get("active_ideas") or ())
                except Exception:
                    pass
                if gov is None:
                    try:
                        gov = _leg_sl.ruling_ideology(g, eff_tag)
                    except Exception:
                        gov = None
                if hasattr(g, "completed_focuses"):
                    try:
                        rf = g.completed_focuses(eff_tag) or []
                        if isinstance(rf, dict):
                            rf = rf.get("focuses") or []
                        focuses = {f if isinstance(f, str) else f.get("key") for f in rf}
                    except Exception:
                        focuses = set()
            if gov is None and eff_tag == "GER":
                gov = "fascism"
            leg_st = {
                "tag": eff_tag,
                "government": gov,
                "focuses": focuses,
                "active_ideas": ideas,
            }
        except Exception:
            leg_mod, leg_st = None, {}
        return leg_mod, leg_st

    for trig_txt, lkey in entries:
        t_clean = trig_txt.strip()
        if not t_clean:
            if lkey == "empty_key":
                return ""
            val = _lookup_event_loc_fallback(lkey, lg)
            return _expand_dollar_refs(val, lg) if val else None
        # 支持简单单条 check_variable = { var = N }
        m_cv = _re.fullmatch(
            r"check_variable\s*=\s*\{\s*([A-Za-z0-9_]+)\s*=\s*([-+]?\d+(?:\.\d+)?)\s*\}",
            t_clean,
        )
        if m_cv:
            if g is not None and hasattr(g, "country_variables"):
                if c_vars is None:
                    try:
                        c_vars = g.country_variables(eff_tag) or {}
                    except Exception:
                        c_vars = {}
                want_v = float(m_cv.group(2))
                got_v = c_vars.get(m_cv.group(1).lower())
                if got_v is not None and abs(float(got_v) - want_v) < 1e-3:
                    if lkey == "empty_key":
                        return ""
                    val = _lookup_event_loc_fallback(lkey, lg)
                    return _expand_dollar_refs(val, lg) if val else None
            continue
        lm, lst = _get_leg_state()
        if lm is not None and lst:
            unk_sl = []
            if lm._eval_tristate(t_clean, lst, unk_sl) is True:
                if lkey == "empty_key":
                    return ""
                val = _lookup_event_loc_fallback(lkey, lg)
                return _expand_dollar_refs(val, lg) if val else None
    return None


def resolve_loc_text(text, lang="zh", g=None, root_tag=None, from_tag=None, event_id=None):
    """将 HOI4 本地化文本中的 `$key$`、`[TAG.GetNameDef*]` 与动态 Scripted Loc 解析为可读文本。"""
    import re as _re
    if not text:
        return ""
    lg = _lang(lang)
    cur = _expand_dollar_refs(str(text), lg)

    if root_tag is None and g is not None:
        try:
            root_tag = g.player_tag()
        except Exception:
            root_tag = None
    root_u = str(root_tag or "GER").upper()

    from_u = str(from_tag).upper() if from_tag else None
    if not from_u and event_id:
        eid_s = str(event_id)
        eid_low = eid_s.lower()
        for hint, htag in _EVENT_ID_FROM_HINTS:
            if hint in eid_low and htag != root_u:
                from_u = htag
                break
        # 2026-12-07: 自动推导 `TAG_*` 事件前缀（如 AUS_political_events.15 -> AUS,
        # AFG_political_events.20 -> AFG），自动跳过 DLC/通用前缀。
        if not from_u:
            _NON_COUNTRY_PREFS = frozenset({
                "WUW", "BBA", "TOA", "MTG", "NSB", "LAR", "AAT", "DOD", "TFV",
                "WTT", "BFT", "GOE", "DLC", "NEW", "GEN", "WAR", "AI_",
            })
            m_pref = _re.match(r"^([A-Z]{3})_", eid_s)
            if m_pref:
                cand_t = m_pref.group(1)
                if cand_t not in _NON_COUNTRY_PREFS and cand_t != root_u:
                    # 若在游戏本地化或内置国名中能解析出真实国名，则确认为发送方 TAG
                    if _country_display_name(cand_t, "GetName", lg, g=g):
                        from_u = cand_t

    if "[" in cur and "]" in cur:
        br_pat = _re.compile(r"\[([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*)\]")
        is_operative_ev = bool(event_id and "operative" in str(event_id).lower())

        def _resolve_scope_chain(scope_parts):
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
                # 在 lar_operative_event 等双层国家/特工事件中，From.From 为接收事件/被渗透方本国（ROOT）
                if chain == ["FROM", "FROM"]:
                    return root_u
                if chain[0] == "ROOT" and chain[1] == "FROM":
                    return from_u
            return None

        def _fallback_dynamic_token(scope_parts, fn_name):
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
                    if from_u:
                        cn = _country_display_name(from_u, "GetAdjective", lg, g=g)
                        if cn:
                            return ("%s情报机构" % cn) if lg == "zh" else ("%s Intelligence" % cn)
                    return "敌方情报机构" if lg == "zh" else "a foreign intelligence agency"
                if is_operative_ev and not from_u:
                    if fn_l in ("getadjective", "getadj"):
                        return "敌方" if lg == "zh" else "Foreign"
                    if fn_l in ("getnamedef", "getnamedefcap", "getname", "getnamecap"):
                        return "敌国" if lg == "zh" else "a foreign power"
            return None

        def _rep_bracket(m):
            expr = m.group(1)
            parts = expr.split(".")
            if len(parts) >= 2:
                scope_parts, fn = parts[:-1], parts[-1]
                sc_tag = _resolve_scope_chain(scope_parts)
                fn_l = fn.lower()
                if fn_l in (
                    "getnamedef", "getnamedefcap", "getname", "getnamecap",
                    "getadjective", "getadj", "getnonideologyname", "getnonideologynamecap",
                ):
                    if sc_tag:
                        nm = _country_display_name(sc_tag, fn, lg, g=g)
                        if nm:
                            return nm
                    fb = _fallback_dynamic_token(scope_parts, fn)
                    if fb is not None:
                        return fb
                    return m.group(0)
                fb = _fallback_dynamic_token(scope_parts, fn)
                if fb is not None:
                    return fb
                ev = _eval_scripted_loc(fn, sc_tag or root_u, lg, g=g, root_tag=root_u)
                if ev is not None:
                    return ev
                return m.group(0)
            if len(parts) == 1:
                fn = parts[0]
                ev = _eval_scripted_loc(fn, root_u, lg, g=g, root_tag=root_u)
                if ev is not None:
                    return ev
                return m.group(0)
            return m.group(0)

        cur = br_pat.sub(_rep_bracket, cur)
        if "$" in cur:
            cur = _expand_dollar_refs(cur, lg)
    return cur


def _localized_event_field(e, field, lg, g=None, root_tag=None, event_id=None):
    val = e.get(field + "_" + lg) or ""
    if not val:
        # 先尝试条件块 key 的目标语言实时翻译，再回退英文，最后兜底脚本 key 避免空串
        key = _extract_event_text_key(e.get(field))
        if key:
            val = _lookup_event_loc_fallback(key, lg)
        if not val:
            val = e.get(field + "_en") or ""
        if not val and key:
            val = _lookup_event_loc_fallback(key, "en") or key
    if val and ("$" in val or "[" in val):
        val = resolve_loc_text(val, lang=lg, g=g, root_tag=root_tag, event_id=event_id)
    return val


def info(event_id, lang="zh", g=None, tag=None):
    """One event with its options, localized (supports live scripted loc & $key$ expansion)."""
    db = load_db()
    lg = _lang(lang)
    e = db.get(event_id)
    if e is None:
        for k in db:
            if k.lower() == str(event_id).lower():
                e = db[k]
                event_id = k
                break
    if e is None:
        return {"ok": False, "error": "unknown event id", "event_id": event_id}
    opts_out = []
    for i, o in enumerate(e["options"]):
        oname = o.get("name_" + lg) or ""
        if not oname and o.get("name"):
            oname = _lookup_event_loc_fallback(o["name"], lg) or o.get("name_en") or ""
        if oname and ("$" in oname or "[" in oname):
            oname = resolve_loc_text(oname, lang=lg, g=g, root_tag=tag, event_id=event_id)
        opts_out.append({
            "index": i + 1,
            "name": oname,
            "name_key": o["name"],
            "effects": o["effects"][:24],
            "ai_chance": o["ai_chance"],
            "trigger": o["trigger"],
            "trigger_raw": o.get("trigger_raw") or [],
        })
    res = {
        "ok": True,
        "event_id": event_id,
        "kind": e["kind"],
        "file": e["file"],
        "title": _localized_event_field(e, "title", lg, g=g, root_tag=tag, event_id=event_id),
        "desc": _localized_event_field(e, "desc", lg, g=g, root_tag=tag, event_id=event_id)[:1500],
        "picture": e["picture"],
        "major": e["major"],
        "hidden": e["hidden"],
        "fire_only_once": e["fire_only_once"],
        "options": opts_out,
    }
    if g is not None and ("inner_circle" in str(event_id).lower()):
        ic = ger_inner_circle_slots(g, lang=lg, tag=tag or "GER")
        if ic:
            res["inner_circle_slots"] = ic
    return res


def search(query, lang="zh", limit=25):
    db = load_db()
    lg = _lang(lang)
    q = str(query).lower()
    out = []
    for k in sorted(db):
        e = db[k]
        hay = " ".join([k, e.get("title_" + lg) or "", e.get("title_en") or ""]).lower()
        if q in hay:
            out.append({"event_id": k, "kind": e["kind"],
                        "options": len(e["options"]),
                        "title": (e.get("title_" + lg) or e.get("title_en") or "")[:80]})
            if len(out) >= limit:
                break
    return {"count": len(out), "results": out}


def news(lang="zh", limit=200):
    db = load_db()
    lg = _lang(lang)
    out = []
    for k in sorted(db):
        e = db[k]
        if e["kind"] != "news_event":
            continue
        out.append({"event_id": k, "major": e["major"],
                    "title": (e.get("title_" + lg) or e.get("title_en") or "")[:100]})
        if len(out) >= limit:
            break
    return {"count": len(out), "news": out}


# ------------------------------------------------------------------ live side
def _mfcstr(p, addr, cap_max=8192):
    """Read an MSVC std::string ({buf[16] | ptr, size, capacity})."""
    try:
        ptr = p.u64(addr)
        size = p.u64(addr + 0x10)
        cap = p.u64(addr + 0x18)
    except Exception:
        return None
    if size > cap_max or cap > cap_max:
        return None
    base = ptr if cap >= 0x10 else addr
    try:
        raw = p.read(base, size) if size else b""
    except Exception:
        return None
    return raw.decode("utf-8", "replace")


def read_event_obj(g, ev):
    """Decode a CEvent* into {id, option_count, options[]}."""
    p = g.p
    out = {"event_ptr": hex(ev) if ev else None}
    if not ev:
        return out
    try:
        vt = p.u64(ev) - p.base
    except Exception:
        return out
    if vt not in EVT_VTS:
        out["error"] = "not a CEvent (vt rva 0x%X)" % vt
        return out
    out["event_id"] = _mfcstr(p, ev + EVT_OFF_ID)
    try:
        out["option_count"] = p.u32(ev + EVT_OFF_COUNT)
        arr = p.u64(ev + EVT_OFF_OPTS)
        ptrs = []
        if arr and 0 < out["option_count"] <= 20:
            for i in range(out["option_count"]):
                ptrs.append(p.u64(arr + i * 8))
        out["option_ptrs"] = [hex(x) for x in ptrs]
    except Exception as e:
        out["read_error"] = repr(e)
    return out


def _pool_scan(g, lo, hi, needles, chunk=8 << 20):
    """Byte-scan [lo,hi) for 8-byte-aligned occurrences of any needle."""
    p = g.p
    hits = []
    pos = lo
    while pos < hi:
        m = min(chunk, hi - pos)
        try:
            d = p.read(pos, m)
        except Exception:
            d = b""
        if not d:
            pos += m
            continue
        for nd in needles:
            i = d.find(nd)
            while i >= 0:
                if i % 8 == 0:
                    hits.append(pos + i)
                i = d.find(nd, i + 1)
        pos += m
    return hits


def _pairs(node):
    """Normalise a parsed block into [(key, value), ...]."""
    if not node:
        return []
    if isinstance(node, dict):
        return list(node.items())
    out = []
    for item in node:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            out.append((item[0], item[1]))
    return out


_BOOL_TRUE = {"yes", "true", "1"}
_BOOL_FALSE = {"no", "false", "0"}
_LOGIC_KEYS = {"not", "and", "or", "all_of", "any_of", "if", "limit", "else", "else_if"}


def _as_bool(v):
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in _BOOL_TRUE:
        return True
    if s in _BOOL_FALSE:
        return False
    return None


def _is_country_tag_token(k):
    s = str(k or "").strip()
    if len(s) != 3 or s.lower() in _LOGIC_KEYS:
        return False
    return s.isupper() and s[0].isalpha() and s.isalnum()


class _EvalCtx:
    """单次事件选项求值期间的纯只读游戏状态缓存（避免重复遍历国家/州表）。"""

    def __init__(self, g, root_tag):
        self.g = g
        self.root_tag = str(root_tag or "GER").upper()
        self._state_owner = None
        self._enemies = {}
        self._relations = {}
        self._focuses = {}
        self._exists = {}
        self._gov = {}
        self._ideas = {}

    def resolve_tag(self, token, cur_tag):
        s = str(token or "").strip().upper()
        if s == "ROOT":
            return self.root_tag
        if s == "THIS":
            return cur_tag
        return s

    def state_owner(self, sid):
        if self.g is None:
            return None
        if self._state_owner is None:
            mp = {}
            # 优先支持单测直供 state_owner 映射
            mock_so = getattr(self.g, "_mock_state_owners", None)
            if isinstance(mock_so, dict):
                mp = {int(k): str(v).upper() for k, v in mock_so.items()}
            else:
                try:
                    import offsets as _O
                    from game import _arr, CO_STATES
                    p = self.g.p
                    for c in self.g.countries():
                        ct = str(c.tag).upper()
                        for st in _arr(p, c.ptr, CO_STATES):
                            try:
                                mp[int(p.i32(st + _O.ST_ID))] = ct
                            except Exception:
                                continue
                except Exception:
                    mp = {}
            self._state_owner = mp
        return self._state_owner.get(int(sid))

    def has_war(self, tag):
        if self.g is None:
            return None
        tu = str(tag).upper()
        if tu not in self._enemies:
            try:
                rel = self.relations(tu)
                if rel is not None:
                    self._enemies[tu] = set(rel.get("at_war_with") or [])
                else:
                    import combat
                    self._enemies[tu] = set(combat.enemy_tags(self.g, tu))
            except Exception:
                self._enemies[tu] = None
        es = self._enemies[tu]
        return None if es is None else bool(es)

    def relations(self, tag):
        if self.g is None:
            return None
        tu = str(tag).upper()
        if tu not in self._relations:
            try:
                import diplomacy as _dip
                self._relations[tu] = _dip.country_relations(self.g, tu)
            except Exception:
                self._relations[tu] = None
        return self._relations[tu]

    def country_exists(self, tag):
        if self.g is None:
            return None
        tu = str(tag).upper()
        if tu not in self._exists:
            mock_ex = getattr(self.g, "_mock_exists", None)
            if isinstance(mock_ex, dict) and tu in mock_ex:
                self._exists[tu] = bool(mock_ex[tu])
            else:
                try:
                    c = self.g.country(tu)
                    self._exists[tu] = int(c.state_count or 0) > 0
                except Exception:
                    self._exists[tu] = None
        return self._exists[tu]

    def completed_focuses(self, tag):
        if self.g is None:
            return None
        tu = str(tag).upper()
        if tu not in self._focuses:
            try:
                self._focuses[tu] = set(self.g.completed_focuses(tu) or [])
            except Exception:
                self._focuses[tu] = None
        return self._focuses[tu]

    def government(self, tag):
        if self.g is None:
            return None
        tu = str(tag).upper()
        if tu not in self._gov:
            ide = None
            try:
                pol = self.g.politics(tu) or {}
                ide = pol.get("ruling_ideology") or pol.get("ideology")
            except Exception:
                ide = None
            if not ide:
                try:
                    import legality as _leg
                    ide = _leg.ruling_ideology(self.g, tu)
                except Exception:
                    ide = None
            self._gov[tu] = str(ide).lower() if ide else None
        return self._gov[tu]

    def active_ideas(self, tag):
        """纯只读读取某国当前生效的 ideas/法案集合（0 注入）。"""
        if self.g is None:
            return None
        tu = str(tag).upper()
        if tu not in self._ideas:
            try:
                pol = self.g.politics(tu) or {}
                ai = pol.get("active_ideas")
                self._ideas[tu] = set(ai) if ai is not None else None
            except Exception:
                self._ideas[tu] = None
        return self._ideas[tu]

    def has_capitulated(self, tag):
        """保守判定国家是否投降：不存在或未处于战争态时必为 False；战时未知返回 None。"""
        if self.g is None:
            return None
        tu = str(tag).upper()
        ex = self.country_exists(tu)
        if ex is False:
            return False
        hw = self.has_war(tu)
        if hw is False:
            return False
        return None


def _extract_candidate_states(pairs):
    """从 any_state 块中提取显式限定的候选州集合及剩余条件。"""
    sids = []
    rest = []
    for k, v in pairs:
        if k == "<op>":
            continue
        kl = str(k).lower()
        if kl == "state" and str(v).strip().isdigit():
            sids.append(int(str(v).strip()))
        elif kl in ("or", "any_of") and isinstance(v, (list, tuple, dict)):
            sub = _pairs(v)
            if sub and all(str(sk).lower() == "state" and str(sv).strip().isdigit()
                           for sk, sv in sub if sk != "<op>"):
                for sk, sv in sub:
                    if sk != "<op>":
                        sids.append(int(str(sv).strip()))
            else:
                rest.append((k, v))
        else:
            rest.append((k, v))
    return sids, rest


def _trig(node, tag, ctx=None, scope_tag=None, scope_state=None):
    """AND over a block -> True / False / None(unknown)."""
    pairs = _pairs(node)
    if not pairs:
        return True
    cur_tag = str(scope_tag or tag).upper()
    unknown = False
    for k, v in pairs:
        if k == "<op>":
            continue
        r = _trig1(k, v, tag, ctx=ctx, scope_tag=cur_tag, scope_state=scope_state, in_or=False)
        if r is False:
            return False
        if r is None:
            unknown = True
    return None if unknown else True


def _trig1(k, v, tag, ctx=None, scope_tag=None, scope_state=None, in_or=False):
    ks = str(k)
    kl = ks.lower()
    cur_tag = str(scope_tag or tag).upper()

    # 逻辑连接符
    if kl in ("tag", "tag_has", "original_tag"):
        target_t = ctx.resolve_tag(v, cur_tag) if ctx else str(v).upper()
        return cur_tag == target_t
    if kl == "not":
        # 2026-11-23 (复测 10 B-5 根治): Paradox Clausewitz 脚本的 `NOT = { A B C }`
        # 语义是 NOR = `NOT (A OR B OR C)`（只要任意一项为 True 即返回 False，全部为 False
        # 才返回 True）！旧代码直接用 AND 求值再取反，导致 news.36 / news.56 里的
        # `NOT = { TAG = GER TAG = ITA ... }` 对 GER 恒错算成 True！
        pairs = _pairs(v)
        if not pairs:
            return True
        vals = [
            _trig1(kk, vv, tag, ctx=ctx, scope_tag=cur_tag, scope_state=scope_state, in_or=True)
            for kk, vv in pairs if kk != "<op>"
        ]
        if any(x is True for x in vals):
            return False
        if any(x is None for x in vals):
            return None
        return True
    if kl in ("or", "any_of"):
        pairs = _pairs(v)
        if not pairs:
            return None
        vals = [
            _trig1(kk, vv, tag, ctx=ctx, scope_tag=cur_tag, scope_state=scope_state, in_or=True)
            for kk, vv in pairs if kk != "<op>"
        ]
        if any(x is True for x in vals):
            return True
        return None if (not vals or any(x is None for x in vals)) else False
    if kl in ("and", "all_of"):
        return _trig(v, tag, ctx=ctx, scope_tag=cur_tag, scope_state=scope_state)
    if kl == "if":
        pairs = _pairs(v)
        limit_node = None
        body = []
        for kk, vv in pairs:
            if kk == "<op>":
                continue
            if str(kk).lower() == "limit":
                limit_node = vv
            else:
                body.append((kk, vv))
        if limit_node is None:
            return None
        lim = _trig(limit_node, tag, ctx=ctx, scope_tag=cur_tag, scope_state=scope_state)
        if lim is False:
            # 在 OR 中未命中 limit 的 if 分支为 False；在 AND 中跳过（True）
            return False if in_or else True
        if lim is None:
            return None
        return _trig(body, tag, ctx=ctx, scope_tag=cur_tag, scope_state=scope_state)

    # 2026-11-23 (复测 6 P1-5): 跨国 / 州作用域切换（仅当传入实时 ctx 时求值）
    if kl == "root" and isinstance(v, (list, tuple, dict)):
        root_t = ctx.root_tag if ctx else str(tag).upper()
        return _trig(v, tag, ctx=ctx, scope_tag=root_t, scope_state=None)
    if _is_country_tag_token(ks) and isinstance(v, (list, tuple, dict)):
        if ctx is None or ctx.g is None:
            return None
        return _trig(v, tag, ctx=ctx, scope_tag=ks.upper(), scope_state=None)
    if ks.isdigit() and isinstance(v, (list, tuple, dict)):
        if ctx is None or ctx.g is None:
            return None
        return _trig(v, tag, ctx=ctx, scope_tag=cur_tag, scope_state=int(ks))
    if kl == "any_state" and isinstance(v, (list, tuple, dict)):
        if ctx is None or ctx.g is None:
            return None
        sids, rest = _extract_candidate_states(_pairs(v))
        if not sids:
            return None
        vals = [
            _trig(rest, tag, ctx=ctx, scope_tag=cur_tag, scope_state=sid)
            for sid in sids
        ]
        if any(x is True for x in vals):
            return True
        return None if any(x is None for x in vals) else False

    # 无活游戏上下文时，其余动态条件一律保持 None（不瞎猜）
    if ctx is None or ctx.g is None:
        return None

    # 州作用域原子条件
    if kl == "state" and scope_state is not None and str(v).strip().isdigit():
        return int(scope_state) == int(str(v).strip())
    if kl in ("is_controlled_by", "is_owned_by") and scope_state is not None:
        own = ctx.state_owner(scope_state)
        if own is None:
            return None
        want = ctx.resolve_tag(v, cur_tag)
        return own == want

    # 国家作用域原子条件
    if kl == "has_war":
        want = _as_bool(v)
        actual = ctx.has_war(cur_tag)
        if want is None or actual is None:
            return None
        return actual == want
    if kl == "exists":
        want = _as_bool(v)
        actual = ctx.country_exists(cur_tag)
        if want is None or actual is None:
            return None
        return actual == want
    if kl == "country_exists":
        want_t = ctx.resolve_tag(v, cur_tag)
        return ctx.country_exists(want_t)
    if kl in ("owns_state", "controls_state", "has_full_control_of_state"):
        if not str(v).strip().isdigit():
            return None
        own = ctx.state_owner(int(str(v).strip()))
        if own is None:
            return None
        if own != cur_tag:
            return False
        # 和平态下 owner == full controller；战时 has_full_control_of_state 保守返回 None
        if kl == "has_full_control_of_state" and ctx.has_war(cur_tag) is True:
            return None
        return True
    if kl == "is_subject":
        want = _as_bool(v)
        rel = ctx.relations(cur_tag)
        if want is None or rel is None:
            return None
        return bool(rel.get("overlord")) == want
    if kl == "is_subject_of":
        rel = ctx.relations(cur_tag)
        if rel is None:
            return None
        want = ctx.resolve_tag(v, cur_tag)
        return str(rel.get("overlord") or "").upper() == want
    if kl == "is_in_faction":
        want = _as_bool(v)
        rel = ctx.relations(cur_tag)
        if want is None or rel is None:
            return None
        return bool(rel.get("faction")) == want
    if kl == "is_in_faction_with":
        rel = ctx.relations(cur_tag)
        if rel is None:
            return None
        want = ctx.resolve_tag(v, cur_tag)
        fac = rel.get("faction")
        if not fac:
            return False
        return want in (fac.get("members") or [])
    if kl == "has_completed_focus":
        fs = ctx.completed_focuses(cur_tag)
        if fs is None:
            return None
        return str(v).strip() in fs
    if kl == "has_government":
        gov = ctx.government(cur_tag)
        if gov is None:
            return None
        return gov == str(v).strip().lower()
    if kl == "has_idea":
        ideas = ctx.active_ideas(cur_tag)
        if ideas is None:
            return None
        return str(v).strip() in ideas
    if kl == "has_war_with":
        rel = ctx.relations(cur_tag)
        if rel is None:
            return None
        want_t = ctx.resolve_tag(v, cur_tag)
        return want_t in {str(x).upper() for x in (rel.get("at_war_with") or ())}
    if kl == "has_capitulated":
        want = _as_bool(v)
        actual = ctx.has_capitulated(cur_tag)
        if want is None or actual is None:
            return None
        return actual == want
    return None


def _trigger_positively_names_tag(node, tag):
    """结构化判断 trigger 中是否存在正面（非 NOT 块内）要求本国 tag 的条件。

    2026-11-23 (复测 10 B-5): 旧代码用 `("tag = ger") in tl` 粗糙子串匹配，
    会把 `NOT = { TAG = GER TAG = ITA ... }`（恰恰排除 GER 的选项！）误判为 tag_hit！
    """
    tu = str(tag or "").upper()
    if not tu:
        return False
    for k, v in _pairs(node):
        kl = str(k).lower()
        if kl == "not":
            continue
        if kl in ("tag", "tag_has", "original_tag"):
            if str(v).strip().upper() == tu:
                return True
        elif kl in ("and", "all_of", "or", "any_of") and isinstance(v, (list, tuple, dict)):
            if _trigger_positively_names_tag(v, tu):
                return True
    return False


def applicable_options(event_id, tag, lang="zh", g=None):
    """Which option the game would actually show/allow for `tag`."""
    try:
        d = info(event_id, lang=lang, g=g, tag=tag)
    except TypeError:
        d = info(event_id, lang=lang)
    if not d.get("ok"):
        return []
    ctx = _EvalCtx(g, tag) if g is not None else None
    out = []
    for o in d["options"]:
        raw = o.get("trigger_raw") or o.get("trigger") or []
        r = _trig(raw, tag, ctx=ctx)
        out.append({"index": o["index"], "name": o["name"], "applicable": r,
                    "trigger": o["trigger"],
                    "_positive_tag": _trigger_positively_names_tag(raw, tag)})
    return out


def _wnd_needles(g):
    return [struct.pack("<Q", g.p.base + r) for r in WND_VTS]


# ------------------------------------------------------- pending event queue
# CGameState is a static object at RVA 0x33DD6B0 (the pointer stored there).
#   [gs+0x560] = CPdxArray data, [gs+0x56C] = count, element stride 0x38:
#       +0x00 u32   record id            -> CSelectEventOptionCommand+0x28
#       +0x08 CEvent*                    (its handle sits at CEvent+0x08)
#       +0x10 pointer                    (country / scope of the event)
GS_HANDLE_RVA = _OW.G_GAMESTATE
GS_PENDING = _OW.EVENT_GS_PENDING
GS_PENDING_N = _OW.EVENT_GS_PENDING_N
PEND_STRIDE = _OW.EVENT_PEND_STRIDE


def pending(g, only_player=True):
    """Every event waiting for an answer, straight out of CGameState.

    2026-11-23 (复测 8 B-16 根因修复): CGameState+0x560 存储全图所有国家（含 AI 国家）
    的待决事件；每条记录 +0x10 指向 CEventScope，真机实证 CEventScope+0x08 (i32) 为接收国
    tag_id（如 GER=1，AI 国家=113/117）。默认 `only_player=True` 过滤掉明确属于别国 AI 的
    瞬时事件（如 TUR 的 bftb_turkey.2），避免误触发玩家 PENDING_EVENT 红点急刹。
    """
    p = g.p
    gs = p.u64(p.base + GS_HANDLE_RVA)
    if not gs:
        return []
    arr = p.u64(gs + GS_PENDING)
    n = p.u32(gs + GS_PENDING_N)
    rows = []
    if not arr or n <= 0 or n > 256:
        return rows

    player_tid = None
    tags_list = []
    try:
        if hasattr(g, "_load_tags"):
            g._load_tags()
        tags_list = getattr(g, "_tags", None) or []
        c_pl = g.player()
        if c_pl is not None and getattr(c_pl, "tag_id", None) is not None:
            player_tid = int(c_pl.tag_id)
    except Exception:
        player_tid = None

    scope_vt_va = p.base + SCOPE_VT
    for i in range(n):
        e = arr + i * PEND_STRIDE
        try:
            row = {"slot": p.u32(e), "record": hex(e)}
            ev = p.u64(e + 0x08)
            sc = p.u64(e + 0x10)
            row["scope"] = hex(sc)
        except Exception:
            continue
        owner_tid = None
        if 0x10000 < sc < 0x7F0000000000:
            try:
                if p.u64(sc) == scope_vt_va:
                    tid_raw = int(p.i32(sc + 0x08))
                    if 0 < tid_raw < 4096:
                        owner_tid = tid_raw
            except Exception:
                owner_tid = None
        if owner_tid is not None:
            row["owner_tag_id"] = owner_tid
            if 0 <= owner_tid < len(tags_list):
                row["owner_tag"] = tags_list[owner_tid]
            if only_player and player_tid is not None and owner_tid != player_tid:
                continue
        row.update(read_event_obj(g, ev))
        rows.append(row)
    return rows


# ------------------------------------------------------------- option select
SEL_VT = _OW.EVENT_SEL_VT          # CSelectEventOptionCommand
SEL_SIZE = _OW.EVENT_SEL_SIZE
SEL_CTOR = _OW.EVENT_SEL_CTOR
SEL_CANEXEC = _OW.EVENT_SEL_CANEXEC
SEL_EXECUTE = _OW.EVENT_SEL_EXECUTE

# --- 2026-11-19: the empty-scope bug -------------------------------------
# `CSelectEventOptionCommand::Execute` ends with
#     lea rdx,[cmd+0x38] ; mov rcx,CEvent* ; mov r8d,[cmd+0xE8]
#     call CEvent::SelectOption (0x120C600)
#     lea rdx,[cmd+0x38] ; call 0x120CFA0        (pending-list cleanup)
# i.e. the option's effects are evaluated against the command's EMBEDDED
# CEventScope at +0x38.  The factory builds that scope EMPTY, so every effect
# that reads a scope (annex_country / add_political_power / set_country_flag /
# transfer_troops ...) silently no-ops while CanExecute still returns true.
# Measured 1937.12.02: `germany.4` (Anschluss) reported
#     posted 1 / drained true / pending 1 -> 0 / ok true
# and Austria was still an independent country with 6 states afterwards.
#
# Fix: copy the real scope from the pending record (+0x10) into cmd+0x38
# before posting, then put the factory's original bytes back once the queue
# has drained, so the command's destructor still owns exactly what it built
# (no double free of the source scope's heap block).
SEL_SCOPE_OFF = _OW.EVENT_SEL_SCOPE_OFF
SEL_SCOPE_SIZE = _OW.EVENT_SEL_SCOPE_SIZE
SCOPE_VT = _OW.EVENT_SCOPE_VT      # CEventScope vtable (RVA)

# 第二期数据驱动覆盖：从 calling/profile.py 读取事件虚表与选事件命令 RVA
try:
    import profile as _prof
    if _prof.load():
        EVT_VTS = _prof.anchor_list("VT_EVENT", EVT_VTS)
        WND_VTS = _prof.anchor_list("VT_EVENT_WINDOW", WND_VTS)
        GS_HANDLE_RVA = _prof.anchor("G_GAMESTATE", GS_HANDLE_RVA)
        SCOPE_VT = _prof.anchor("VT_EVENT_SCOPE", SCOPE_VT)
        SEL_VT = _prof.command_field("CSelectEventOptionCommand", "vt", SEL_VT)
        SEL_SIZE = _prof.command_field("CSelectEventOptionCommand", "size", SEL_SIZE)
        SEL_CANEXEC = _prof.command_field("CSelectEventOptionCommand", "can_execute", SEL_CANEXEC)
        SEL_EXECUTE = _prof.command_field("CSelectEventOptionCommand", "execute", SEL_EXECUTE)
except Exception as _e:
    import diag as _diag
    _diag.warn("events_win.apply_profile", _e)


def scope_copy_in(g, cmd, src):
    """Copy the live CEventScope at `src` into the command's inline scope.

    Returns the original 0xB0 bytes so the caller can restore them after the
    command has executed.  Any qword that points into the source object is
    rebased onto the destination — that covers the three self-pointers the
    default ctor writes at +0x18/+0x20/+0x28 (inline storage of the scope's
    own container) and anything else that aliases the object itself.  Heap
    pointers are copied as-is (shared read-only during Execute) and are never
    freed by us.
    """
    p = g.p
    orig = p.read(cmd + SEL_SCOPE_OFF, SEL_SCOPE_SIZE)
    blob = bytearray(p.read(src, SEL_SCOPE_SIZE))
    for off in range(0, SEL_SCOPE_SIZE - 8 + 1, 8):
        q = struct.unpack_from("<Q", blob, off)[0]
        if q and src <= q < src + SEL_SCOPE_SIZE:
            struct.pack_into("<Q", blob, off, cmd + SEL_SCOPE_OFF + (q - src))
    p.write(cmd + SEL_SCOPE_OFF, bytes(blob))
    return orig


def scope_copy_out(g, cmd, orig):
    """Restore the factory-built inline scope (see scope_copy_in)."""
    try:
        g.p.write(cmd + SEL_SCOPE_OFF, orig)
    except Exception as _e:
        import diag as _diag
        _diag.warn("events_win.scope_copy_out", _e, detail="cmd=%#x" % int(cmd))


def make_select_option(g, slot_id, event_ptr, index, option_name=""):
    """Build CSelectEventOptionCommand through its own factory (0xA590D0).

    ☠️ 2026-11-18 — the old hand-built version was wrong, and this is what
    killed hoi4.exe on every previous attempt.  It wrote a std::string at
    `+0x38`.  That slot is an **embedded CEventScope**: the factory calls
    `0x57BEE0` on `this+0x38`, whose first store is `[rcx] = 0x2852168`
    (= `CEventScope` vtable), then a hash seed at +0x10 and three self
    pointers at +0x18/+0x20/+0x28.  Writing a 12-byte option name there and
    then `+0x48 = len`, `+0x50 = 0xF` clobbered that scope.  The engine's own
    CanExecute only looks at +0x2c/+0x34/+0x374, so it happily returned True
    and the crash landed later, inside Post/Execute.

    So: let the factory build the object (it constructs the scope correctly)
    and only touch the four scalar fields the engine actually reads:

        +0x28 i32  pending-record id
        +0x2c u64  CEvent handle  (= CEvent+0x08)
        +0x34 i32  1-based option index   (CanExecute: must be > 0)
        +0xE8 i32  0-based option index   (Execute indexes CEvent+0x368 with it)

    `option_name` is accepted for backward compatibility and deliberately
    unused — the name is not a field of this command.
    """
    import cmdwin
    p = g.p
    cmd = int(g.call(p.base + SEL_CTOR, (), absolute=True, force=True) or 0)
    if not cmd:
        raise RuntimeError("CSelectEventOptionCommand factory returned NULL")
    vt = p.u64(cmd)
    if vt != p.base + SEL_VT:
        raise RuntimeError("factory returned %#x with vptr %#x, expected %#x"
                           % (cmd, vt, p.base + SEL_VT))
    p.write(cmd + 0x28, struct.pack("<i", int(slot_id)))
    p.write(cmd + 0x2C, p.read(event_ptr + 0x08, 8))
    p.write(cmd + 0x34, struct.pack("<i", int(index)))
    p.write(cmd + 0xE8, struct.pack("<i", int(index) - 1))
    return cmd


def option_name_for(event_id, info_row, index):
    """Loc key of option `index` (1-based): script name, else <id>.<letter>."""
    if info_row:
        for o in info_row.get("options") or []:
            if o["index"] == index and o.get("name_key"):
                return o["name_key"]
    letters = "abcdefghijklmnopqrstuvwxyz"
    if event_id and 1 <= index <= len(letters):
        return "%s.%s" % (event_id, letters[index - 1])
    return ""


def can_execute(g, cmd):
    """Call the command's own CanExecute (slot 9) — read-only, no side effects."""
    vt = g.p.u64(cmd)
    slot = g.p.u64(vt + 0x48)
    return bool(g.call(slot, (cmd, 0), absolute=True, force=True) & 0xFF)


def select_option(g, index=None, event_id=None, slot=None, lang="zh", tag="GER",
                  write=False):
    """Work out WHICH option to answer with -- and never write to the game.

    Writing was attempted three times on 2026-11-17 (enqueue, then Post, with
    +0xE8 = index-1 and a correct CEvent handle).  Every attempt passed the
    engine's own CanExecute and then killed hoi4.exe inside the game's Post /
    Execute on the injected thread.  Until that is understood this function
    only reports:

        * the option list with a True/False/None `applicable` verdict per option
          (evaluated from the option's own `trigger` against the player's tag),
        * the index that the game will pick by itself if nothing is clicked
          (option 1, after EVENT_TIMEOUT_DEFAULT = 13 days),
        * a built-and-validated command object, as proof the layout is right.

    The player clicks the button; the tool never does.
    """
    rows = pending(g)
    if not rows:
        return {"ok": False, "error": "no pending event", "write_disabled": True}
    row = None
    if event_id:
        for r in rows:
            if r.get("event_id") == event_id:
                row = r
                break
    elif slot is not None:
        for r in rows:
            if r.get("slot") == slot:
                row = r
                break
    else:
        row = rows[0]
    if row is None:
        return {"ok": False, "error": "pending event not found", "write_disabled": True,
                "pending": [(r.get("slot"), r.get("event_id")) for r in rows]}

    tag = str(tag or "GER").upper()
    try:
        opts = applicable_options(row.get("event_id") or "", tag, lang=lang, g=g)
    except TypeError:
        # 兼容外部仅接受 3 参数的 monkey-patch 单测
        opts = applicable_options(row.get("event_id") or "", tag, lang=lang)
    rec = None
    recommendation_blocked = False
    recommendation_reason = None
    # 2026-11-19: news events carry one option per country (``tag = GER`` /
    # ``TAG = FRA`` ...). Prefer an applicable option whose trigger names our own tag.
    # 2026-11-23 (复测 6 P1-5): 若存在带未决条件（applicable is None）的选项，且唯一
    # 判 True 的只是“无条件兜底选项”（trigger 为空，如 germany.55 选项 4 直接吞并 -50 PP），
    # 严禁把该兜底项误推为 recommended；返回 recommended=None + recommendation_blocked=True。
    tag_hit = None
    unknown_tag_hits = []
    cond_true = []
    any_true = []
    has_unknown = False
    for o in opts:
        app = o.get("applicable")
        if app is None:
            has_unknown = True
            if o.get("_positive_tag"):
                unknown_tag_hits.append(o["index"])
        elif app is True:
            any_true.append(o["index"])
            t = str(o.get("trigger") or "").strip()
            if t:
                cond_true.append(o["index"])
            if tag_hit is None and o.get("_positive_tag"):
                tag_hit = o["index"]
    # 返回面向调用方的干净选项列表（去掉内部标记 _positive_tag）
    opts_public = [{k: v for k, v in o.items() if not str(k).startswith("_")} for o in opts]
    recommendation_basis = None
    if tag_hit is not None:
        rec = tag_hit
        recommendation_basis = "applicable_positive_tag"
    elif cond_true:
        rec = cond_true[0]
        recommendation_basis = "applicable_conditional"
    elif any_true and not has_unknown:
        rec = any_true[0]
        recommendation_basis = "applicable_unconditional"
    elif any_true and has_unknown:
        rec = None
        recommendation_blocked = True
        recommendation_reason = (
            "other options have unevaluated triggers (applicable=null) while only "
            "unconditional fallback option(s) %s evaluated true -- refusing to blindly "
            "recommend the fallback; inspect option effects and pass explicit index"
            % any_true
        )
    elif len(unknown_tag_hits) == 1 and any(o.get("applicable") is False for o in opts):
        # 2026-11-23 (复测 11 P2-3): 如 lar_news.1 中 SPA/SPB 为西班牙内战动态别名导致
        # country_exists=SPA 暂为 None，但其余选项（如 NOT={tag=GER} / tag=SOV / tag=SPA）
        # 均已确定为 False，且唯一正面指名本国 tag 的选项为 unknown_tag_hits[0] -> 精准推荐该项。
        rec = unknown_tag_hits[0]
        recommendation_basis = "unique_positive_tag_partial_trigger"

    explicit_index = index is not None
    if index is None:
        index = rec if rec is not None else 1
    idx = int(index)
    # 2026-11-19 (crash 2/2): `applicable: None` is NOT "condition false" -- it
    # means the option's trigger could not be evaluated at all, normally because
    # the event's ROOT scope points at a country this tag cannot resolve
    # (`country_capitulated.0` does exactly that).  Posting the command with such
    # a copied, unevaluable scope killed hoi4.exe twice, both times with no crash
    # directory and no dump.  Refuse and let EVENT_TIMEOUT_DEFAULT (13 days) do it.
    unresolved = bool(opts) and all(o["applicable"] is None for o in opts)

    # 2026-11-22 (复测 5 §3.7): auto_resolve_option 不应硬编码 1 —— 当选项 1 的
    # trigger 不适用于本国（如 bftb_news.201 中选项 1 仅给 SOV，GER 只能选 3）时，
    # 引擎自动结算的是本国可见/适用的第一个选项，而非全局选项 1。
    # 若前面存在未决选项（applicable is None），则无法确知引擎自动结算号，返回 None。
    auto_opt = None
    for o in opts:
        if o.get("applicable") is None:
            auto_opt = None
            break
        if o.get("applicable") is True:
            auto_opt = o["index"]
            break

    out = {"ok": True, "event_id": row.get("event_id"), "slot": row.get("slot"),
           "tag": tag, "options": opts_public, "recommended": rec,
           "recommendation_blocked": recommendation_blocked,
           "auto_resolve_option": auto_opt,
           "chosen": (idx if (explicit_index or rec is not None) else None),
           "unresolved_scope": unresolved,
           "write_disabled": not write,
           "note": ("answered through CSelectEventOptionCommand"
                    if write else
                    ("read-only; pass write=True to actually answer it. "
                     "Unanswered events auto-pick the first applicable option (%s) after 13 days."
                     % (auto_opt if auto_opt is not None else "unknown")))}
    if recommendation_reason:
        out["recommendation_reason"] = recommendation_reason
    if recommendation_basis:
        out["recommendation_basis"] = recommendation_basis
    if unresolved:
        out["warning"] = (
            "every option's trigger came back None -- the event's ROOT scope cannot "
            "be resolved for %s. Writing this used to kill hoi4.exe (2/2 on "
            "2026-11-19); leave it to the 13-day timeout." % tag)
    if write and not explicit_index and recommendation_blocked:
        out["ok"] = False
        out["write_disabled"] = True
        out["blocked_by"] = "recommendation_blocked"
        out["error"] = recommendation_reason
        return out
    try:
        name = option_name_for(row.get("event_id"), info(row.get("event_id"), lang=lang), idx)
        cmd = make_select_option(g, row["slot"], int(row["event_ptr"], 16), idx, name)
        out["cmd"] = hex(cmd)
        out["can_execute"] = can_execute(g, cmd)
        if write:
            if unresolved:
                out["ok"] = False
                out["write_disabled"] = True
                out["blocked_by"] = "unresolved_scope"
                out["error"] = ("refusing: no option of %s has an evaluable trigger "
                                "(applicable is None for all of them).  The copied "
                                "CEventScope is unevaluable and posting it killed "
                                "hoi4.exe twice on 2026-11-19."
                                % row.get("event_id"))
                return out
            if not out["can_execute"]:
                out["ok"] = False
                out["error"] = "CanExecute refused; nothing was sent"
            else:
                import win_pipeline as _wp
                before = len(pending(g))
                sc = row.get("scope")

                def _pre_scope(_g, _cmd):
                    if not sc:
                        out["scope_copied"] = False
                        return None
                    src = int(sc, 16)
                    try:
                        if src and _g.p.u64(src) == _g.p.base + SCOPE_VT:
                            orig = scope_copy_in(_g, _cmd, src)
                            out["scope_copied"] = True
                            return orig
                        out["scope_copied"] = False
                        out["scope_warning"] = (
                            "pending record's +0x10 is not a CEventScope; "
                            "effects that need a scope will not run")
                        return None
                    except Exception as e:
                        out["scope_copied"] = False
                        out["scope_error"] = repr(e)
                        return None

                def _post_scope(_g, _cmd, orig_scope):
                    if orig_scope is not None:
                        scope_copy_out(_g, _cmd, orig_scope)

                # Swap slot 0 deleting destructor to no-op BEFORE post_drained so
                # the command queue does not destroy/free `cmd` (and double-free the
                # copied CEventScope pointers) before scope_copy_out restores it.
                pipe = _wp.WinCommandPipeline(g, only_if_live=True)
                pres = pipe.run(
                    build_fn=lambda _g: cmd,
                    vt_rva=SEL_VT,
                    pre_post_hook=_pre_scope,
                    post_cleanup_hook=_post_scope,
                    drain=True,
                    seconds=2.5,
                )
                out["posted"] = pres.extra.get("post_result", {"posted": pres.posted, "drained": pres.drained})
                after = len(pending(g))
                out["pending_before"] = before
                out["pending_after"] = after
                out["pending_source"] = ("CGameState pending-event array "
                                         "(events_win.pending)")
                # 2026-11-19: `after < before` was a false negative whenever a
                # SECOND event was queued behind this one — the count stayed the
                # same (or grew) and the tool reported "did not go away" even
                # though this event had been answered.  Judge by this event's
                # own id instead.  (Measured: news.25 cleared, bba_news.8 was
                # already waiting => pending_after 1 => bogus ok:false.)
                eid = row.get("event_id")
                still = [r for r in pending(g) if r.get("event_id") == eid]
                out["event_still_pending"] = bool(still)
                out["ok"] = not still
                if not out["ok"]:
                    out["error"] = ("the command was accepted but this event is "
                                    "still in the pending list")
    except Exception as e:
        out["ok"] = False
        out["build_error"] = repr(e)
    return out


def open_events(g, with_db=True, lang="zh", deep=False):
    """Every event waiting for an answer, joined with the script database.

    Reads CGameState's pending-event array, which is O(1) and always accurate;
    `deep=True` additionally looks for the on-screen CEventWindow (slow, ~90 s
    the first time) so the caller can tell whether the popup is really shown.
    """
    try:
        rows = pending(g)
    except Exception as e:
        return {"ok": False, "error": repr(e), "open": 0, "events": []}
    out_rows = []
    pl_tag = None
    try:
        pl_tag = g.player_tag()
    except Exception:
        pl_tag = None
    for r in rows:
        if with_db and r.get("event_id"):
            try:
                d = info(r["event_id"], lang=lang, g=g, tag=r.get("owner_tag") or pl_tag)
            except TypeError:
                d = info(r["event_id"], lang=lang)
            if d.get("ok"):
                r["title"] = d["title"]
                r["desc"] = d["desc"]
                r["options"] = d["options"]
                r["kind"] = d["kind"]
                r["major"] = d["major"]
                r["script_option_count"] = len(d["options"])
                if d.get("inner_circle_slots"):
                    r["inner_circle_slots"] = d["inner_circle_slots"]
        out_rows.append(r)
    out = {"ok": True, "open": len(out_rows), "events": out_rows,
           # 2026-11-21 (P2-7): name the queue so "open: 1" and a tool that says
           # "pending_before: 2" can be compared instead of argued about.  Both
           # read events_win.pending() (the game's pending-event array).
           "pending_source": "CGameState pending-event array (events_win.pending)"}
    if deep:
        try:
            out["windows"] = [hex(w) for w in find_windows(g, deep=True)]
        except Exception as e:
            out["windows_error"] = repr(e)
    return out


def find_windows(g, deep=False):
    """CEventWindow objects.

    A full sweep costs ~90 s (the game's writable set is ~9.3 GB), so the reader
    remembers where the last window lived and re-scans only that 8 MB chunk
    first.  `deep=True` forces the full sweep.
    """
    p = g.p
    needles = _wnd_needles(g)
    hits = []
    hint = getattr(g, "_event_win_hint", None)
    if hint:
        try:
            if p.u64(hint) - p.base in WND_VTS:
                hits.append(hint)
        except Exception:
            pass
    zone = getattr(g, "_event_win_zone", None)
    if not hits and zone:
        try:
            hits = _pool_scan(g, zone[0], zone[1], needles)
        except Exception:
            hits = []
    if not hits and deep:
        for m in p.regions(writable=True):
            hits.extend(_pool_scan(g, m["start"], m["end"], needles))
    if hits:
        a = hits[0]
        g._event_win_hint = a
        z0 = max(0, a & ~0x7FFFFF)
        g._event_win_zone = (z0, z0 + (8 << 20))
    else:
        if deep:
            g._event_win_hint = None
    return hits

