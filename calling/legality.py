"""Player rules: restrict what the command channel allows to what a PLAYER could
actually do.

Because the command queue is an internal mechanism, it accepts things the UI would
never allow, making a general who is not visible under the current government a
commander, or putting a corps commander in charge of an army group. This module
closes those gaps, and SAYS WHY when it refuses.

Two sources:
  * live memory : rank (CArmyLeader+0xD7C), the ruling party's ideology,
                  completed focuses
  * game files: the `visible = { ... }` blocks in common/characters/*.txt
"""
import os, re

import config
GAME = config.game_dir(required=False)

import offsets as _O
AL_RANK = _O.LEADER_AL_RANK                 # 1.19.5 (was 0xD7C)
RANKS = {0: "field_marshal", 1: "corps_commander", 2: "navy_leader"}
import sys as _sys
CO_POLITICS = _O.CO_POLITICS
PO_RULING_SUB = _O.PO_RULING_SUB
PARTY_IDEOLOGY_TOKEN = _O.LEADER_PARTY_IDEOLOGY_TOKEN
PARTY_IDEO_GROUP = _O.LEADER_PARTY_IDEO_GROUP          # CPoliticalParty -> CIdeologyGroup* (PE)
IDEO_GROUP_KEY = _O.LEADER_IDEO_GROUP_KEY              # CIdeologyGroup -> std::string key (PE)

_chars_cache = {}


# ------------------------------------------------------------------ file side
def _blocks(text):
    """{character_key: {'role': ..., 'visible': '<raw block>'}}"""
    out = {}
    for m in re.finditer(r"\n\t([A-Za-z0-9_]+) = \{", text):
        key = m.group(1)
        i, d = m.end(), 1
        while d and i < len(text):
            d += 1 if text[i] == "{" else (-1 if text[i] == "}" else 0)
            i += 1
        blk = text[m.end():i]
        for role in ("field_marshal", "corps_commander", "navy_leader"):
            mm = re.search(role + r"\s*=\s*\{", blk)
            if not mm:
                continue
            sub, j, dd = blk[mm.end():], 0, 1
            while dd and j < len(sub):
                dd += 1 if sub[j] == "{" else (-1 if sub[j] == "}" else 0)
                j += 1
            sub = sub[:j]
            vis = re.search(r"visible\s*=\s*\{", sub)
            vtxt = None
            if vis:
                t, k, dd = sub[vis.end():], 0, 1
                while dd and k < len(t):
                    dd += 1 if t[k] == "{" else (-1 if t[k] == "}" else 0)
                    k += 1
                vtxt = t[:k - 1]
            out[key] = {"role": role, "visible": vtxt}
            break
    return out


def character_defs(tag):
    """The country's character definitions: role plus the visible block."""
    if tag in _chars_cache:
        return _chars_cache[tag]
    defs = {}
    if not GAME:
        return defs
    d = os.path.join(GAME, "common", "characters")
    if not os.path.isdir(d):
        return defs
    for fn in os.listdir(d):
        if not fn.endswith(".txt"):
            continue
        if not (fn.upper().startswith(tag.upper()) or tag.upper() in fn.upper()):
            continue
        try:
            with open(os.path.join(d, fn), encoding="utf8", errors="replace") as _fh:
                defs.update(_blocks(_fh.read()))
        except OSError:
            pass
    _chars_cache[tag] = defs
    return defs


# ------------------------------------------------------------------ live state
def ruling_ideology(g, tag=None):
    if CO_POLITICS is None or PO_RULING_SUB is None:
        return None
    try:
        p = g.p
        c = g.country(tag) if tag else g.player()
        pol = p.u64(c.ptr + CO_POLITICS)
        if not pol:
            return None
        sub = p.u64(pol + PO_RULING_SUB)
        if not sub:
            return None
        if _sys.platform == "win32":
            # 2026-11-20 (P1 #7): PO_RULING_SUB (0xD0) is the same offset on the
            # PE build -- it points straight at the ruling CPoliticalParty.  The
            # missing piece was the NAME: the token at +0x08 is 20007..20022 and
            # fieldmap.token_name has no PE token table.  CPoliticalParty+0x18
            # is a CIdeologyGroup whose key is a std::string at +0x18
            # ("fascism" / "democratic" / "communism" / "neutrality"), which is
            # the same string the script engine compares against.
            ideo = p.u64(sub + PARTY_IDEO_GROUP)
            if not ideo:
                return None
            from domains._shared import item_name
            nm = item_name(p, ideo + IDEO_GROUP_KEY)
            return nm if isinstance(nm, str) and nm else None
        tok = p.i32(sub + PARTY_IDEOLOGY_TOKEN)
        from fieldmap import token_name as _tn
        r = _tn(g, tok)
        return r if isinstance(r, str) else None
    except Exception:
        return None


def _state(g, tag, *, active_ideas=None, active_advisors=None, active_dlcs=None):
    try:
        raw_focuses = g.completed_focuses() or []
        if isinstance(raw_focuses, dict):
            raw_focuses = raw_focuses.get("focuses", [])
        focuses = set(raw_focuses)
    except Exception:
        focuses = set()
    my_tag = (g.country(tag) if tag else g.player()).tag
    if active_ideas is None:
        try:
            pol = g.politics(my_tag) if hasattr(g, "politics") else None
            if isinstance(pol, dict) and pol.get("active_ideas") is not None:
                active_ideas = set(pol.get("active_ideas") or ())
        except Exception:
            active_ideas = None
    else:
        active_ideas = set(active_ideas)

    if active_advisors is None:
        adv_set = None
        try:
            if hasattr(g, "active_character_advisors"):
                info = g.active_character_advisors(my_tag) or {}
                if info.get("source") == "memory_zero_inject":
                    adv_set = set()
                    pref = str(my_tag or "").lower() + "_"
                    for row in info.get("active") or ():
                        tok = str(row.get("idea_token") or "").lower()
                        if tok:
                            adv_set.add(tok)
                            if tok.startswith(pref):
                                adv_set.add(tok[len(pref):])
                            else:
                                adv_set.add(pref + tok)
        except Exception:
            adv_set = None
        if adv_set is not None and active_ideas:
            for ik in active_ideas:
                adv_set.add(str(ik).lower())
        active_advisors = adv_set
    else:
        active_advisors = {str(x).lower() for x in active_advisors if x}

    if active_dlcs is None:
        try:
            if hasattr(g, "_active_dlcs"):
                active_dlcs = set(g._active_dlcs(my_tag) or ())
        except Exception:
            active_dlcs = None
    else:
        active_dlcs = set(active_dlcs)

    return {
        "tag": my_tag,
        "government": ruling_ideology(g, tag),
        "focuses": {f if isinstance(f, str) else f.get("key") for f in focuses},
        "active_ideas": active_ideas,
        "active_advisors": active_advisors,
        "active_dlcs": active_dlcs,
    }


# ------------------------------------------------------------------ trigger evaluation
_TOK = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(\{|"(?:[^"\\]|\\.)*"|[^\s{}]+)')


def _parse_top_items(text):
    """将 Paradox 触发器块拆分为顶层 `(key, val, is_block)` 有序列表。"""
    out = []
    i = 0
    n = len(text)
    while i < n:
        m = _TOK.search(text, i)
        if not m:
            break
        key, val = m.group(1), m.group(2)
        if val == "{":
            j, d = m.end(), 1
            while d and j < n:
                ch = text[j]
                if ch == "{":
                    d += 1
                elif ch == "}":
                    d -= 1
                j += 1
            out.append((key, text[m.end():j - 1], True))
            i = j
        else:
            out.append((key, val, False))
            i = m.end()
    return out


def _unquote(val):
    s = str(val or "").strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1]
    return s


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


def _eval_tristate(block, st, unknown):
    """三值求值 Paradox 触发器块：True（确定满足）/ False（确定不满足）/ None（含未核验项）。

    2026-12-06 根治：
      1. 修正 Paradox `NOT = { A B }` 语义为 NOR（`NOT(A OR B)`，任意子项为 True 即确定 False），
         消除 GER_walter_ulbricht / GER_theodor_heuss 等反路线顾问因 NAND 误算全部虚报可用。
      2. 原生支持 `<CHAR> = { is_hired_as_advisor = yes|no }`、`has_idea`、带引号 `has_dlc`、
         以及 `IF / ELSE_IF / ELSE` 条件链。
      3. 在 AND 块中遵循 Kleene 三值逻辑：只要任意确定子句为 False，即使同块存在
         `is_country_leader = no` 等 unknown，也直接确定返回 False。
    """
    items = _parse_top_items(block or "")
    has_unknown = False
    idx = 0
    n = len(items)

    def _eval_if_branch(branch_inner, u_list):
        """拆分 `limit = { ... }` 与正文并求值。返回 (limit_val, body_val)。"""
        sub_items = _parse_top_items(branch_inner)
        limit_body = None
        rest_parts = []
        for sk, sv, sblk in sub_items:
            if sblk and sk.lower() == "limit" and limit_body is None:
                limit_body = sv
            else:
                if sblk:
                    rest_parts.append("%s = { %s }" % (sk, sv))
                else:
                    rest_parts.append("%s = %s" % (sk, sv))
        body_txt = "\n".join(rest_parts)
        if limit_body is None:
            return True, _eval_tristate(body_txt, st, u_list)
        lim_unk = []
        lim_val = _eval_tristate(limit_body, st, lim_unk)
        if lim_val is True:
            return True, _eval_tristate(body_txt, st, u_list)
        if lim_val is False:
            return False, True
        # limit 未知：仍计算正文，供 if/else 双分支皆假时确定拦截
        b_unk = []
        b_val = _eval_tristate(body_txt, st, b_unk)
        u_list.extend(lim_unk)
        u_list.extend(b_unk)
        return None, b_val

    while idx < n:
        key, val, is_block = items[idx]
        kl = key.lower()
        if is_block:
            if kl == "if":
                # 收集连续的 if / else_if / else 链
                chain = [("if", val)]
                j = idx + 1
                while j < n and items[j][2] and items[j][0].lower() in ("else_if", "else"):
                    chain.append((items[j][0].lower(), items[j][1]))
                    j += 1
                idx = j
                decided = False
                chain_val = True
                ambiguous_vals = []
                saw_else = False
                for kind, cbody in chain:
                    if kind == "else":
                        saw_else = True
                        if not ambiguous_vals:
                            chain_val = _eval_tristate(cbody, st, unknown)
                            decided = True
                        else:
                            ev_u = []
                            ambiguous_vals.append(_eval_tristate(cbody, st, ev_u))
                            unknown.extend(ev_u)
                        break
                    lim_v, body_v = _eval_if_branch(cbody, unknown)
                    if lim_v is True:
                        if not ambiguous_vals:
                            chain_val = body_v
                            decided = True
                        else:
                            ambiguous_vals.append(body_v)
                            saw_else = True
                        break
                    if lim_v is False:
                        continue
                    ambiguous_vals.append(body_v)
                if not decided and ambiguous_vals:
                    if saw_else and all(v is False for v in ambiguous_vals):
                        chain_val = False
                    elif saw_else and all(v is True for v in ambiguous_vals):
                        chain_val = True
                    else:
                        chain_val = None
                if chain_val is False:
                    return False
                if chain_val is None:
                    has_unknown = True
                continue

            idx += 1
            if kl == "not":
                # Paradox NOT = { A B } 语义为 NOR：任一子句确定 True -> 整体确定 False；
                # 全部子句确定 False -> 整体 True；否则未知。
                sub_parts = _split_top(val)
                if not sub_parts:
                    continue
                any_unknown = False
                for sp in sub_parts:
                    sp_unk = []
                    sv = _eval_tristate(sp, st, sp_unk)
                    if sv is True:
                        return False
                    if sv is None:
                        any_unknown = True
                        unknown.extend(sp_unk)
                if any_unknown:
                    has_unknown = True
                continue
            elif kl == "or":
                sub_parts = _split_top(val)
                if not sub_parts:
                    continue
                or_unk = []
                any_true = False
                any_none = False
                for sp in sub_parts:
                    sv = _eval_tristate(sp, st, or_unk)
                    if sv is True:
                        any_true = True
                        break
                    if sv is None:
                        any_none = True
                if any_true:
                    continue
                if any_none:
                    has_unknown = True
                    unknown.extend(or_unk)
                    continue
                return False
            elif kl in ("and", "hidden_trigger", "custom_trigger_tooltip"):
                sv = _eval_tristate(val, st, unknown)
                if sv is False:
                    return False
                if sv is None:
                    has_unknown = True
                continue
            else:
                ch_val, matched_char = _eval_char_hired(key, val, st, unknown)
                if matched_char:
                    if ch_val is False:
                        return False
                    if ch_val is None:
                        has_unknown = True
                    continue
                unknown.append(key)
                has_unknown = True
                continue

        idx += 1
        if kl == "always":
            if val.lower() != "yes":
                return False
        elif kl == "has_government":
            if st.get("government") is None:
                unknown.append("has_government = %s" % val)
                has_unknown = True
            elif str(st["government"]).lower() != val.lower():
                return False
        elif kl in ("tag", "original_tag", "is_country"):
            if str(st.get("tag") or "").upper() != val.upper():
                return False
        elif kl == "has_completed_focus":
            if val not in (st.get("focuses") or ()):
                return False
        elif kl == "has_idea":
            ai = st.get("active_ideas")
            if ai is None:
                unknown.append("has_idea = %s" % val)
                has_unknown = True
            elif val not in ai:
                return False
        elif kl == "has_dlc":
            dlc_name = _unquote(val)
            dlcs = st.get("active_dlcs")
            if dlcs is not None and dlc_name in dlcs:
                continue
            # 未在已确认激活列表中：若为已支持的零注入探测 DLC（La Resistance / Gotterdammerung）
            # 且明确不在 active_dlcs 中则判 False；其余未覆盖 DLC 保持温和跳过（兼容旧行为）
            if dlcs is not None and dlc_name in ("La Resistance", "Gotterdammerung"):
                return False
            pass
        elif kl == "tooltip":
            continue
        else:
            unknown.append("%s = %s" % (key, val))
            has_unknown = True
    return None if has_unknown else True


def _eval(block, st, unknown):
    """Evaluate a `visible` / `available` block. Conditions it cannot resolve go into `unknown`.

    保持历史返回约定：
      - 确定满足返回 True；
      - 确定不满足返回 False；
      - 仅因 `has_government` 未知（government=None）导致无法判定时返回 True（不误拒，
        兼顾 NOT { has_government = communism } 回归契约）；其余未核验条件返回 False。
    若需精确区分确定 False 与未核验 None，请调用 `_eval_tristate(block, st, unknown)`。
    """
    u_before = len(unknown)
    tri = _eval_tristate(block, st, unknown)
    if tri is True:
        return True
    if tri is False:
        return False
    added = unknown[u_before:]
    if added and all(str(u).startswith("has_government") for u in added):
        return True
    return False


def _split_top(text):
    """Split a block into top-level `key = value` conditions (for OR / NOT)."""
    out, i = [], 0
    while i < len(text):
        m = _TOK.search(text, i)
        if not m:
            break
        if m.group(2) == "{":
            j, d = m.end(), 1
            while d and j < len(text):
                d += 1 if text[j] == "{" else (-1 if text[j] == "}" else 0)
                j += 1
            out.append(text[m.start():j])
            i = j
        else:
            out.append(text[m.start():m.end()])
            i = m.end()
    return out


def leader_available(g, char_key, tag=None):
    """Returns (eligible, reason): is this character's `visible` condition met right now?"""
    defs = character_defs((g.country(tag) if tag else g.player()).tag)
    d = defs.get(char_key)
    if d is None:
        return True, "no definition found, so the check was skipped"
    if not d["visible"]:
        return True, ""
    st = _state(g, tag)
    unknown = []
    ok = _eval(d["visible"], st, unknown)
    if ok:
        return True, ""
    cond = " ".join(d["visible"].split())
    reason = "visibility condition not met: {%s}" % cond[:180]
    if unknown:
        reason += "  [unresolved condition: %s, pass allow_unverified if you are sure]" % ", ".join(unknown[:3])
    else:
        reason += "  (mevcut yonetim: %s)" % st["government"]
    return False, reason


def rank_of(g, army_leader):
    return RANKS.get(g.p.i32(army_leader + AL_RANK), "?")


def check_commander(g, orders_group, army_leader, char_key=None, allow_unverified=False):
    """Is this commander assignment legal for a PLAYER? Returns (ok, reason)."""
    import armyops
    p = g.p
    is_group = bool(p.u8(orders_group + armyops.OG_IS_GROUP))
    rank = rank_of(g, army_leader)
    if is_group and rank != "field_marshal":
        return False, ("only a FIELD MARSHAL can lead an army group; this character "
                       "is '%s'. Promote them first "
                       "(hoi4_promote_general, which costs command power)." % rank)
    if not is_group and rank == "navy_leader":
        return False, "this character is an admiral (navy_leader) and cannot lead a land army"
    if not is_group and rank == "field_marshal":
        return False, ("field marshals lead ARMY GROUPS, not armies, and this is an army. "
                       "Either create an army group, or pick a corps commander.")
    if char_key:
        ok, why = leader_available(g, char_key, None)
        if not ok and not allow_unverified:
            return False, "%s: %s" % (char_key, why)
    return True, ""
