# -*- coding: utf-8 -*-
"""老手国家剧本与非常规破局战术查询接口。

静态剧本与武器库表已下沉至 `staff_sub/playbooks_data.py`，本模块保留全部数据重导出及运行期查询 API。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from staff_sub import playbooks_data as _PD

MAJOR_TAGS = _PD.MAJOR_TAGS
BREAKOUT_AND_CHEESE_ARSENAL = _PD.BREAKOUT_AND_CHEESE_ARSENAL
PLAYBOOKS = _PD.PLAYBOOKS

_ACTIVE_PLAYBOOK_MODES: Dict[str, str] = {}


def _p(**kw):
    """兼容旧单测：将关键字参数打包为 dict。"""
    return kw


def get_playbook(tag: str) -> dict:
    return PLAYBOOKS.get(str(tag or "").upper(), PLAYBOOKS["DEFAULT"])


def get_playbook_mode(tag: str) -> str:
    t = str(tag or "").upper()
    if t in _ACTIVE_PLAYBOOK_MODES:
        return _ACTIVE_PLAYBOOK_MODES[t]
    return "historical" if t in MAJOR_TAGS else "minor_breakout"


def set_playbook_mode(tag: str, mode: str = "historical") -> dict:
    t = str(tag or "").upper()
    m = str(mode or "historical").lower()
    if m not in ("historical", "cheese_breakout", "minor_breakout"):
        return {"ok": False, "error": "invalid mode: %s" % mode}
    _ACTIVE_PLAYBOOK_MODES[t] = m
    return {"ok": True, "tag": t, "mode": m}


def focus_scores(tag: str, year: int, divisions: int, at_war: bool) -> dict:
    pb = get_playbook(tag)
    out = {}
    for idx, (fid, min_divs, min_year, need_peace) in enumerate(pb.get("focus_sequence") or []):
        if divisions < int(min_divs or 0) or year < int(min_year or 0):
            continue
        if need_peace and at_war:
            continue
        out[fid] = 2000 - idx * 5
    return out


def blacklist(tag: str) -> set:
    return set(get_playbook(tag).get("focus_blacklist") or ())


def is_focus_forbidden(tag: str, focus_id: str) -> bool:
    fid = str(focus_id or "").lower()
    return any(kw.lower() in fid for kw in (get_playbook(tag).get("forbidden_focus_keywords") or ()))


def is_tech_forbidden(tag: str, tech_id: str) -> bool:
    tid = str(tech_id or "").lower()
    return any(kw.lower() in tid for kw in (get_playbook(tag).get("forbidden_tech_keywords") or ()))


def get_target_divisions(tag: str, year: int) -> int:
    by_year = get_playbook(tag).get("target_divisions_by_year") or {}
    if not by_year:
        return 60
    target = by_year[sorted(by_year)[0]]
    for y in sorted(by_year):
        if year >= y:
            target = by_year[y]
    return target


def is_focus_held_by_war_state(tag, focus_id, active_enemy_tags, capitulated_tags) -> bool:
    holds = get_playbook(tag).get("hold_focus_until_capitulated") or {}
    required = holds.get(focus_id)
    if not required:
        return False
    cap = {str(t).upper() for t in (capitulated_tags or [])}
    return any(str(req).upper() not in cap for req in required)


def get_front_allocation_rule(tag: str, active_enemy_tags) -> Optional[Dict[str, Any]]:
    enemies = {str(t).upper() for t in (active_enemy_tags or [])}
    for rule in get_playbook(tag).get("war_Front_priorities") or []:
        cond = str(rule.get("condition_enemy") or "").upper()
        if cond and cond in enemies:
            return rule
    return None


def get_breakout_tactics(tag: str, year: int = 1936, active_enemy_tags=None,
                         stalled: bool = False) -> dict:
    t = str(tag or "").upper()
    pb = get_playbook(t)
    mode = get_playbook_mode(t)
    is_minor = t not in MAJOR_TAGS
    enemies = {str(e).upper() for e in (active_enemy_tags or [])}
    allowed = pb.get("available_cheese_tactics") or list(BREAKOUT_AND_CHEESE_ARSENAL)
    rec: List[str] = []
    if is_minor and year <= 1937 and not enemies:
        rec += ["dutch_east_indies_1936_gambit", "order_66_military_access_kill"]
    if t == "GER" and year <= 1938:
        rec.append("early_1936_anschluss_manpower_spam")
    if "FRA" in enemies or (is_minor and year <= 1939):
        rec.append("paradrop_france_benelux")
    if "ENG" in enemies:
        rec.append("bathtub_sealion_uk_invasion")
    if stalled:
        for k in ("paradrop_france_benelux", "bathtub_sealion_uk_invasion"):
            if k not in rec:
                rec.append(k)
    arsenal = {}
    for k in allowed:
        item = BREAKOUT_AND_CHEESE_ARSENAL.get(k)
        if not item:
            continue
        arsenal[k] = {
            "name": item["name"],
            "applicable_when": item["applicable_when"],
            "mechanics_principle": item["mechanics_principle"],
            "execution_steps": item.get("execution_steps", []),
            "version_1_19_notes": item.get("version_1_19_important_notes", []),
        }
    return {
        "tag": t, "is_minor": is_minor, "current_mode": mode,
        "policy_note": (
            "小国/非常规破局模式：可主动实施早战荷兰、伞击法国、澡盆偷渡或军通杀。"
            if (is_minor or mode != "historical" or stalled)
            else "大国史实稳健模式：按国策树推进；死锁时可切换到 cheese_breakout。"
        ),
        "recommended_for_current_situation": rec,
        "arsenal": arsenal,
    }
