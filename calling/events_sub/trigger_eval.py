# -*- coding: utf-8 -*-
"""事件选项触发器三态求值（True / False / None）与纯只读状态缓存 `_EvalCtx`。"""
from __future__ import annotations

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
ew_hook = _mk_facade_hook(("events_win", "calling.events_win"))
from .db import info

_LOGIC_DISPATCH_KEYS = frozenset({"tag", "tag_has", "original_tag", "not", "or", "any_of", "and", "all_of", "if"})


def _pairs(node):
    """将解析后的 Clausewitz 块统一规范化为 `[(key, value), ...]`。"""
    if not node:
        return []
    if isinstance(node, dict):
        return list(node.items())
    out = []
    for item in node:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            out.append((item[0], item[1]))
    return out


def _as_bool(v):
    """解析脚本布尔字面量（yes/true/1 与 no/false/0），无法识别返回 None。"""
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in C._BOOL_TRUE:
        return True
    if s in C._BOOL_FALSE:
        return False
    return None


def _is_country_tag_token(k):
    """判断 token 是否为 3 位大写国家 TAG 作用域键（排除逻辑保留字）。"""
    s = str(k or "").strip()
    if len(s) != 3 or s.lower() in C._LOGIC_KEYS:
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
        """将 ROOT / THIS / 具体 TAG 规范化为目标国家大写 TAG。"""
        s = str(token or "").strip().upper()
        if s == "ROOT":
            return self.root_tag
        if s == "THIS":
            return cur_tag
        return s

    def state_owner(self, sid):
        """查询州 `sid` 的当前拥有国 TAG（优先支持单测 `_mock_state_owners`）。"""
        if self.g is None:
            return None
        if self._state_owner is None:
            mp = {}
            mock_so = getattr(self.g, "_mock_state_owners", None)
            if isinstance(mock_so, dict):
                mp = {int(k): str(v).upper() for k, v in mock_so.items()}
            else:
                try:
                    import offsets as _O
                    from domains._shared import CO_STATES, _arr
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
        """判断国家当前是否处于战争状态。"""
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
        """读取国家的外交关系摘要（交战方、宗主、阵营）。"""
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
        """判断国家是否存在（拥有州数 > 0，优先支持 `_mock_exists`）。"""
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
        """读取国家已完成国策集合。"""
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
        """读取国家当前执政意识形态（小写字符串）。"""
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
        if self.country_exists(tu) is False:
            return False
        if self.has_war(tu) is False:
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
            if sub and all(str(sk).lower() == "state" and str(sv).strip().isdigit() for sk, sv in sub if sk != "<op>"):
                for sk, sv in sub:
                    if sk != "<op>":
                        sids.append(int(str(sv).strip()))
            else:
                rest.append((k, v))
        else:
            rest.append((k, v))
    return sids, rest


def _trig(node, tag, ctx=None, scope_tag=None, scope_state=None):
    """对 Clausewitz 条件块执行三态 AND 求值，返回 True / False / None。"""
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


def _trig_if(v, tag, ctx, cur_tag, scope_state, in_or):
    """求值 `if = { limit = { ... } ... }` 条件分支。"""
    limit_node = None
    body = []
    for kk, vv in _pairs(v):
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


def _trig_logic(kl, v, tag, ctx, cur_tag, scope_state, in_or):
    """求值逻辑连接符与 tag 判定（保留 Paradox `NOT` 的 NOR 语义）。"""
    if kl in ("tag", "tag_has", "original_tag"):
        target_t = ctx.resolve_tag(v, cur_tag) if ctx else str(v).upper()
        return cur_tag == target_t
    if kl == "not":
        # Paradox Clausewitz 脚本中 `NOT = { A B C }` 等价于 NOR = `NOT (A OR B OR C)`
        pairs = _pairs(v)
        if not pairs:
            return True
        vals = [_trig1(kk, vv, tag, ctx=ctx, scope_tag=cur_tag, scope_state=scope_state, in_or=True) for kk, vv in pairs if kk != "<op>"]
        if any(x is True for x in vals):
            return False
        return None if any(x is None for x in vals) else True
    if kl in ("or", "any_of"):
        pairs = _pairs(v)
        if not pairs:
            return None
        vals = [_trig1(kk, vv, tag, ctx=ctx, scope_tag=cur_tag, scope_state=scope_state, in_or=True) for kk, vv in pairs if kk != "<op>"]
        if any(x is True for x in vals):
            return True
        return None if (not vals or any(x is None for x in vals)) else False
    if kl in ("and", "all_of"):
        return _trig(v, tag, ctx=ctx, scope_tag=cur_tag, scope_state=scope_state)
    return _trig_if(v, tag, ctx, cur_tag, scope_state, in_or)


def _trig_scope(ks, kl, v, tag, ctx, cur_tag):
    """处理跨国 / 州作用域切换块，返回 `(handled, result)`。"""
    if not isinstance(v, (list, tuple, dict)):
        return False, None
    if kl == "root":
        root_t = ctx.root_tag if ctx else str(tag).upper()
        return True, _trig(v, tag, ctx=ctx, scope_tag=root_t, scope_state=None)
    if _is_country_tag_token(ks):
        if ctx is None or ctx.g is None:
            return True, None
        return True, _trig(v, tag, ctx=ctx, scope_tag=ks.upper(), scope_state=None)
    if ks.isdigit():
        if ctx is None or ctx.g is None:
            return True, None
        return True, _trig(v, tag, ctx=ctx, scope_tag=cur_tag, scope_state=int(ks))
    if kl == "any_state":
        if ctx is None or ctx.g is None:
            return True, None
        sids, rest = _extract_candidate_states(_pairs(v))
        if not sids:
            return True, None
        vals = [_trig(rest, tag, ctx=ctx, scope_tag=cur_tag, scope_state=sid) for sid in sids]
        if any(x is True for x in vals):
            return True, True
        return True, (None if any(x is None for x in vals) else False)
    return False, None


def _trig_state_atom(kl, v, ctx, cur_tag, scope_state):
    """求值州作用域原子条件，返回 `(handled, result)`。"""
    if scope_state is None:
        return False, None
    if kl == "state" and str(v).strip().isdigit():
        return True, int(scope_state) == int(str(v).strip())
    if kl in ("is_controlled_by", "is_owned_by"):
        own = ctx.state_owner(scope_state)
        if own is None:
            return True, None
        return True, own == ctx.resolve_tag(v, cur_tag)
    return False, None


def _trig_bool_cmp(want, actual):
    """三态布尔相等比较：任一为 None 则返回 None。"""
    if want is None or actual is None:
        return None
    return actual == want


def _trig_country_basic(kl, v, ctx, cur_tag):
    """求值国家基础原子条件，返回 `(handled, result)`。"""
    if kl == "has_war":
        return True, _trig_bool_cmp(_as_bool(v), ctx.has_war(cur_tag))
    if kl == "exists":
        return True, _trig_bool_cmp(_as_bool(v), ctx.country_exists(cur_tag))
    if kl == "country_exists":
        return True, ctx.country_exists(ctx.resolve_tag(v, cur_tag))
    if kl in ("owns_state", "controls_state", "has_full_control_of_state"):
        if not str(v).strip().isdigit():
            return True, None
        own = ctx.state_owner(int(str(v).strip()))
        if own is None:
            return True, None
        if own != cur_tag:
            return True, False
        # 和平态下 owner == full controller；战时 has_full_control_of_state 保守返回 None
        if kl == "has_full_control_of_state" and ctx.has_war(cur_tag) is True:
            return True, None
        return True, True
    if kl == "has_completed_focus":
        fs = ctx.completed_focuses(cur_tag)
        return True, (None if fs is None else str(v).strip() in fs)
    if kl == "has_government":
        gov = ctx.government(cur_tag)
        return True, (None if gov is None else gov == str(v).strip().lower())
    if kl == "has_idea":
        ideas = ctx.active_ideas(cur_tag)
        return True, (None if ideas is None else str(v).strip() in ideas)
    if kl == "has_naval_treaty_trigger":
        ideas = ctx.active_ideas(cur_tag)
        if ideas is None:
            return True, None
        treaty_ideas = {
            "MTG_naval_treaty_adherent",
            "MTG_naval_treaty_cheating",
            "MTG_naval_treaty_adherent_reduced",
            "MTG_naval_treaty_cheating_reduced",
        }
        want = _as_bool(v)
        return True, _trig_bool_cmp(True if want is None else want, bool(ideas & treaty_ideas))
    if kl == "has_capitulated":
        return True, _trig_bool_cmp(_as_bool(v), ctx.has_capitulated(cur_tag))
    return False, None


def _trig_country_rel(kl, v, ctx, cur_tag):
    """求值国家外交关系原子条件，返回 `(handled, result)`。"""
    if kl not in ("is_subject", "is_subject_of", "is_in_faction", "is_in_faction_with", "has_war_with"):
        return False, None
    rel = ctx.relations(cur_tag)
    if rel is None:
        return True, None
    if kl == "is_subject":
        return True, _trig_bool_cmp(_as_bool(v), bool(rel.get("overlord")))
    if kl == "is_subject_of":
        return True, str(rel.get("overlord") or "").upper() == ctx.resolve_tag(v, cur_tag)
    if kl == "is_in_faction":
        return True, _trig_bool_cmp(_as_bool(v), bool(rel.get("faction")))
    if kl == "is_in_faction_with":
        fac = rel.get("faction")
        if not fac:
            return True, False
        return True, ctx.resolve_tag(v, cur_tag) in (fac.get("members") or [])
    want_t = ctx.resolve_tag(v, cur_tag)
    return True, want_t in {str(x).upper() for x in (rel.get("at_war_with") or ())}


def _trig1(k, v, tag, ctx=None, scope_tag=None, scope_state=None, in_or=False):
    """求值单条触发器键值对 `(k, v)` -> True / False / None。"""
    ks = str(k)
    kl = ks.lower()
    cur_tag = str(scope_tag or tag).upper()

    if kl in _LOGIC_DISPATCH_KEYS:
        return _trig_logic(kl, v, tag, ctx, cur_tag, scope_state, in_or)
    handled, res = _trig_scope(ks, kl, v, tag, ctx, cur_tag)
    if handled:
        return res
    if ctx is None or ctx.g is None:
        return None
    handled, res = _trig_state_atom(kl, v, ctx, cur_tag, scope_state)
    if handled:
        return res
    handled, res = _trig_country_basic(kl, v, ctx, cur_tag)
    if handled:
        return res
    handled, res = _trig_country_rel(kl, v, ctx, cur_tag)
    return res if handled else None


def _trigger_positively_names_tag(node, tag):
    """结构化判断 trigger 中是否存在正面（非 NOT 块内）要求本国 tag 的条件。"""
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
    """评估指定事件各选项对目标国家 `tag` 的适用性（True / False / None）。"""
    info_fn = ew_hook("info", info)
    try:
        d = info_fn(event_id, lang=lang, g=g, tag=tag)
    except TypeError:
        d = info_fn(event_id, lang=lang)
    if not d.get("ok"):
        return []
    ctx = _EvalCtx(g, tag) if g is not None else None
    out = []
    for o in d["options"]:
        raw = o.get("trigger_raw") or o.get("trigger") or []
        r = _trig(raw, tag, ctx=ctx)
        out.append({
            "index": o["index"],
            "name": o["name"],
            "applicable": r,
            "trigger": o["trigger"],
            "_positive_tag": _trigger_positively_names_tag(raw, tag),
        })
    return out
