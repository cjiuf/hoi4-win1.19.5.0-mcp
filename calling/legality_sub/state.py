# -*- coding: utf-8 -*-
"""实时内存执政意识形态读取与三值触发器国家活态快照构建。"""
from __future__ import annotations

import sys

from session_state import make_facade_hook as _mk_facade_hook
leg_hook = _mk_facade_hook(("legality", "calling.legality"))
from .constants import (
    CO_POLITICS,
    IDEO_GROUP_KEY,
    PARTY_IDEOLOGY_TOKEN,
    PARTY_IDEO_GROUP,
    PO_RULING_SUB,
)


def _read_party_ideology_name(g, p, sub):
    """按当前运行平台从执政党对象 `sub` 读取意识形态键名。"""
    sys_mod = leg_hook("_sys", sys)
    if sys_mod.platform == "win32":
        # Windows PE 1.19.5：CPoliticalParty+PARTY_IDEO_GROUP 指向 CIdeologyGroup，
        # 其 +IDEO_GROUP_KEY 处保存与脚本引擎一致的 std::string 键名（fascism 等）。
        ideo_off = leg_hook("PARTY_IDEO_GROUP", PARTY_IDEO_GROUP)
        key_off = leg_hook("IDEO_GROUP_KEY", IDEO_GROUP_KEY)
        ideo = p.u64(sub + ideo_off)
        if not ideo:
            return None
        from domains._shared import item_name
        nm = item_name(p, ideo + key_off)
        return nm if isinstance(nm, str) and nm else None
    tok_off = leg_hook("PARTY_IDEOLOGY_TOKEN", PARTY_IDEOLOGY_TOKEN)
    tok = p.i32(sub + tok_off)
    from fieldmap import token_name as _tn
    r = _tn(g, tok)
    return r if isinstance(r, str) else None


def ruling_ideology(g, tag=None):
    """从游戏活内存中读取指定国家（默认玩家国）当前执政党的意识形态键名。"""
    co_pol = leg_hook("CO_POLITICS", CO_POLITICS)
    po_sub = leg_hook("PO_RULING_SUB", PO_RULING_SUB)
    if co_pol is None or po_sub is None:
        return None
    try:
        p = g.p
        c = g.country(tag) if tag else g.player()
        pol = p.u64(c.ptr + co_pol)
        if not pol:
            return None
        sub = p.u64(pol + po_sub)
        if not sub:
            return None
        return _read_party_ideology_name(g, p, sub)
    except Exception:
        return None


def _collect_completed_focuses(g):
    """读取已完成国策键集合，任一读取异常均安全回落为空集合。"""
    try:
        raw_focuses = g.completed_focuses() or []
        if isinstance(raw_focuses, dict):
            raw_focuses = raw_focuses.get("focuses", [])
        out = set()
        for f in raw_focuses:
            key = f if isinstance(f, str) else (f.get("key") if isinstance(f, dict) else None)
            if key:
                out.add(key)
        return out
    except Exception:
        return set()


def _resolve_active_ideas(g, my_tag, active_ideas):
    """解析活跃理念键集合；调用方未显式提供时从 `g.politics` 探测。"""
    if active_ideas is not None:
        return set(active_ideas)
    try:
        pol = g.politics(my_tag) if hasattr(g, "politics") else None
        if isinstance(pol, dict) and pol.get("active_ideas") is not None:
            return set(pol.get("active_ideas") or ())
    except Exception:
        return None
    return None


def _extract_advisor_tokens(info, my_tag):
    """从零注入顾问扫描结果构建小写顾问 token 集合（同时收录带/不带国别前缀形式）。"""
    if info.get("source") != "memory_zero_inject":
        return None
    adv_set = set()
    pref = str(my_tag or "").lower() + "_"
    for row in info.get("active") or ():
        tok = str(row.get("idea_token") or "").lower()
        if not tok:
            continue
        adv_set.add(tok)
        alt = tok[len(pref):] if tok.startswith(pref) else (pref + tok)
        adv_set.add(alt)
    return adv_set


def _resolve_active_advisors(g, my_tag, active_advisors, active_ideas):
    """解析当前在职顾问集合（小写）；未显式传入时尝试零注入探测并合入活跃理念。"""
    if active_advisors is not None:
        return {str(x).lower() for x in active_advisors if x}
    adv_set = None
    try:
        if hasattr(g, "active_character_advisors"):
            info = g.active_character_advisors(my_tag) or {}
            adv_set = _extract_advisor_tokens(info, my_tag)
    except Exception:
        adv_set = None
    if adv_set is not None and active_ideas:
        adv_set.update(str(ik).lower() for ik in active_ideas)
    return adv_set


def _resolve_active_dlcs(g, my_tag, active_dlcs):
    """解析已启用 DLC 集合；未显式提供时尝试通过 `g._active_dlcs` 探测。"""
    if active_dlcs is not None:
        return set(active_dlcs)
    try:
        if hasattr(g, "_active_dlcs"):
            return set(g._active_dlcs(my_tag) or ())
    except Exception:
        return None
    return None


def _state(g, tag, *, active_ideas=None, active_advisors=None, active_dlcs=None):
    """构建三值触发器引擎所需的国家活态快照字典。"""
    focuses = _collect_completed_focuses(g)
    my_tag = (g.country(tag) if tag else g.player()).tag
    ideas = _resolve_active_ideas(g, my_tag, active_ideas)
    advisors = _resolve_active_advisors(g, my_tag, active_advisors, ideas)
    dlcs = _resolve_active_dlcs(g, my_tag, active_dlcs)
    ideo_fn = leg_hook("ruling_ideology", ruling_ideology)
    return {
        "tag": my_tag,
        "government": ideo_fn(g, tag),
        "focuses": focuses,
        "active_ideas": ideas,
        "active_advisors": advisors,
        "active_dlcs": dlcs,
    }
