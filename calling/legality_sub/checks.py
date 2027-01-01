# -*- coding: utf-8 -*-
"""高层将领可用性与军衔指派合法性校验入口。"""
from __future__ import annotations

from session_state import make_facade_hook as _mk_facade_hook
leg_hook = _mk_facade_hook(("legality", "calling.legality"))
from .characters import character_defs
from .constants import AL_RANK, RANKS
from .state import _state
from .tristate import _eval


def leader_available(g, char_key, tag=None):
    """检查角色当前的 `visible` 条件是否满足，返回 `(eligible, reason)`。"""
    defs_fn = leg_hook("character_defs", character_defs)
    defs = defs_fn((g.country(tag) if tag else g.player()).tag)
    d = defs.get(char_key)
    if d is None:
        return True, "no definition found, so the check was skipped"
    if not d["visible"]:
        return True, ""
    state_fn = leg_hook("_state", _state)
    eval_fn = leg_hook("_eval", _eval)
    st = state_fn(g, tag)
    unknown = []
    ok = eval_fn(d["visible"], st, unknown)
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
    """从内存读取将领军衔枚举并映射为角色名，未命中时返回 `'?'`。"""
    ranks = leg_hook("RANKS", RANKS)
    al_rank = leg_hook("AL_RANK", AL_RANK)
    return ranks.get(g.p.i32(army_leader + al_rank), "?")


def check_commander(g, orders_group, army_leader, char_key=None, allow_unverified=False):
    """校验该将领指派在玩家视角下是否合法，返回 `(ok, reason)`。"""
    import armyops
    p = g.p
    is_group = bool(p.u8(orders_group + armyops.OG_IS_GROUP))
    rank_fn = leg_hook("rank_of", rank_of)
    rank = rank_fn(g, army_leader)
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
        avail_fn = leg_hook("leader_available", leader_available)
        ok, why = avail_fn(g, char_key, None)
        if not ok and not allow_unverified:
            return False, "%s: %s" % (char_key, why)
    return True, ""
