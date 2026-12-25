# -*- coding: utf-8 -*-
"""本国可见决议过滤纯逻辑（L1 共享层，供 domains.overview 与 mcp_server.compact 共用）。"""
from __future__ import annotations


def _load_legality_state(g, tag):
    try:
        import legality as _leg_dec
        return _leg_dec, _leg_dec._state(g, tag)
    except Exception:
        return None, None


def _decision_is_visible(d, running_keys, leg_d, leg_st_d):
    if not isinstance(d, dict):
        return False
    dk = d.get("key")
    if dk in running_keys:
        return True
    vis_txt = d.get("visible")
    if vis_txt and leg_d is not None and leg_st_d is not None:
        unk_d = []
        tri_d = leg_d._eval_tristate(vis_txt, leg_st_d, unk_d)
        if tri_d is False:
            return False
        if d.get("days_mission_timeout") and tri_d is None and any(
            "has_country_flag" in str(u) for u in unk_d
        ):
            return False
    if d.get("days_mission_timeout") and dk not in running_keys:
        avail_l = str(d.get("available") or "").lower()
        if (
            not avail_l
            or "always = no" in avail_l
            or "has_unsupported_economic_law" in avail_l
            or "has_naval_treaty_trigger" in avail_l
        ):
            return False
    return True


def filter_visible_decisions(g, tag, rows):
    """统一过滤本国可见决议：剔除脚本 visible=False 及未运行的危机/被动计时任务模板。"""
    if not rows:
        return []
    running_keys = set()
    try:
        if hasattr(g, "decisions"):
            for rd in (g.decisions(tag, which="active", rich=False) or ()):
                if isinstance(rd, dict) and rd.get("key"):
                    running_keys.add(rd["key"])
    except Exception:
        running_keys = set()
    leg_d, leg_st_d = _load_legality_state(g, tag)
    return [d for d in rows if _decision_is_visible(d, running_keys, leg_d, leg_st_d)]
