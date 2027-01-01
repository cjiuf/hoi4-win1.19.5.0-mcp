# -*- coding: utf-8 -*-
"""主力师编制识别、经验与装备缺口估算及一键预设升级 + 产线联动。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from session_state import make_facade_hook as _mk_facade_hook
mc_hook = _mk_facade_hook(("macros", "calling.macros"))
from .presets import (
    TEMPLATE_PRESETS,
    _prod_family,
    _read_army_xp_raw,
    _safe_tag,
    _sum_stockpile_by_family,
)
from .production_rebalance import rebalance_production


def _read_template_comp(g, tpl_name: str, tag: str) -> Dict[str, Any]:
    """兼容真机 `g.template_composition(tag, only=name) -> [dict]` 与离线 mock 返回 dict。"""
    res = None
    try:
        res = g.template_composition(tag, only=tpl_name)
    except TypeError:
        try:
            res = g.template_composition(tpl_name, tag)
        except Exception:
            res = None
    except Exception:
        res = None
    if isinstance(res, list):
        for row in res:
            if isinstance(row, dict) and row.get("name") == tpl_name:
                return row
        for row in res:
            if isinstance(row, dict):
                return row
        return {}
    if isinstance(res, dict):
        return res
    return {}


def _match_explicit_template(names: List[str], template_name: str) -> str:
    """按精确名或大小写不敏感子串解析调用方显式指定的模板名。"""
    if template_name in names:
        return template_name
    low = template_name.lower()
    for nm in names:
        if nm.lower() == low or low in nm.lower():
            return nm
    return template_name


def _collect_template_contexts(g, tag: str) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, int]]:
    """一次性批量读取全部模板构成与各模板在野师数，供角色打分复用。"""
    comp_by_name: Dict[str, Dict[str, Any]] = {}
    try:
        all_c = g.template_composition(tag)
        if isinstance(all_c, list):
            for row in all_c:
                if isinstance(row, dict) and row.get("name"):
                    comp_by_name[row["name"]] = row
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('macros_sub.templates._collect_template_contexts', _diag_e)

    div_counts: Dict[str, int] = {}
    try:
        dres = g.divisions(tag, limit=500) or {}
        for d in dres.get("divisions") or []:
            tn = d.get("template")
            if tn:
                div_counts[tn] = div_counts.get(tn, 0) + 1
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('macros_sub.templates._collect_template_contexts', _diag_e)
    return comp_by_name, div_counts


def _score_infantry_template(low: str, line: Dict[str, Any], arm_n: int, div_cnt: int) -> Optional[int]:
    """为主力步兵模板打分，自动排除摩托化、机械化、装甲与大规模骑兵模板。"""
    inf_n = int(line.get("infantry") or 0)
    mot_n = int(line.get("motorized") or 0) + int(line.get("mechanized") or 0)
    if mot_n > 0 or "(mot" in low or "motor" in low:
        return None
    if arm_n > 0 or int(line.get("cavalry") or 0) >= 4:
        return None
    if inf_n <= 0 and not any(k in low for k in ("infanter", "infantr", "rifle")):
        return None
    bonus = 25 if ("infanter" in low or "infantr" in low) else 0
    return div_cnt * 100 + inf_n * 5 + bonus


def _score_armor_template(low: str, arm_n: int, div_cnt: int) -> Optional[int]:
    """为主力装甲模板打分。"""
    if arm_n <= 0 and not any(k in low for k in ("panzer", "armor", "tank")):
        return None
    bonus = 20 if ("panzer" in low or "armor" in low) else 0
    return div_cnt * 100 + arm_n * 10 + bonus


def _score_template_for_role(
    nm: str,
    line: Dict[str, Any],
    role: str,
    div_cnt: int,
) -> Optional[int]:
    """按兵种角色为单个师模板打分，不符合角色约束则返回 None。"""
    arm_n = sum(int(line.get(k) or 0) for k in ("light_armor", "medium_armor", "heavy_armor", "modern_armor"))
    low = nm.lower()
    if role == "infantry":
        return _score_infantry_template(low, line, arm_n, div_cnt)
    if role == "armor":
        return _score_armor_template(low, arm_n, div_cnt)
    return None


def _pick_template_for_role(
    g,
    tag: str,
    role: str,
    template_name: Optional[str] = None,
) -> Tuple[Optional[str], List[str]]:
    """自动匹配最合适的主力步兵/装甲模板名。"""
    try:
        tpls = g.division_templates(tag) or []
    except Exception:
        tpls = []
    names = [str(t.get("name") or "") for t in tpls if t.get("name")]
    if template_name:
        return _match_explicit_template(names, template_name), names

    comp_by_name, div_counts = _collect_template_contexts(g, tag)
    read_comp_fn = mc_hook("_read_template_comp", _read_template_comp)
    scored: List[Tuple[int, str]] = []
    for nm in names:
        comp = comp_by_name.get(nm) or read_comp_fn(g, nm, tag)
        score = _score_template_for_role(nm, comp.get("line") or {}, role, div_counts.get(nm, 0))
        if score is not None:
            scored.append((score, nm))
    if scored:
        scored.sort(reverse=True)
        return scored[0][1], names
    return (names[0] if names else None), names


def _estimate_template_xp_cost(
    before_line: Dict[str, int],
    before_supp: Dict[str, int],
    after_line: Dict[str, int],
    after_supp: Dict[str, int],
) -> int:
    """估算 HOI4 改编制陆军经验消耗（常规营增/删 5 XP，新兵种列 +20 XP，支援连 10 XP）。"""
    cost = 0
    for k in set(before_line) | set(after_line):
        b = int(before_line.get(k) or 0)
        a = int(after_line.get(k) or 0)
        if a != b:
            cost += abs(a - b) * 5
            if b == 0 and a > 0:
                cost += 20
    for k in set(before_supp) | set(after_supp):
        b = int(before_supp.get(k) or 0)
        a = int(after_supp.get(k) or 0)
        if a != b:
            cost += abs(a - b) * 10
    return cost


def _count_divisions_with_template(g, tag: str, tpl_name: str) -> int:
    """统计指定模板当前的在野现役师数。"""
    try:
        dres = g.divisions(tag, limit=500) or {}
        return sum(1 for d in (dres.get("divisions") or []) if d.get("template") == tpl_name)
    except Exception:
        return 0


def _estimate_upgrade_equipment_deficit(
    g,
    me: str,
    b_line: Dict[str, int],
    b_supp: Dict[str, int],
    a_line: Dict[str, int],
    a_supp: Dict[str, int],
    scale_divs: int,
) -> Tuple[Dict[str, int], Dict[str, int], Dict[str, float]]:
    """估算换编后单师装备变化、全军新增总需求与扣除现有库存后的净缺口。"""
    eq_delta_per_div: Dict[str, int] = {}
    eq_total_added: Dict[str, int] = {}
    net_deficit: Dict[str, float] = {}
    prod_family_fn = mc_hook("_prod_family", _prod_family)
    sum_stock_fn = mc_hook("_sum_stockpile_by_family", _sum_stockpile_by_family)
    try:
        import staff_army as _sa

        need_before = _sa.template_needs({"line": b_line, "support": b_supp}).get("equipment") or {}
        need_after = _sa.template_needs({"line": a_line, "support": a_supp}).get("equipment") or {}
        st_tot = (g.equipment_stockpile(me) or {}).get("totals_by_equipment") or {}
        fam_stock = sum_stock_fn(st_tot)
        for eq in sorted(set(need_before) | set(need_after)):
            diff = int(need_after.get(eq, 0)) - int(need_before.get(eq, 0))
            if diff != 0:
                eq_delta_per_div[eq] = diff
            if diff > 0:
                tot_need = diff * scale_divs
                eq_total_added[eq] = tot_need
                cur_have = fam_stock.get(prod_family_fn(eq), 0.0)
                if tot_need > cur_have:
                    net_deficit[eq] = round(tot_need - cur_have, 1)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('macros_sub.templates._estimate_upgrade_equipment_deficit', _diag_e)
    return eq_delta_per_div, eq_total_added, net_deficit


def _resolve_template_ptr(g, me: str, tpl_name: str, before_comp: Dict[str, Any]) -> Any:
    """优先从模板构成读取真机指针，缺失时回退扫描 division_templates 列表。"""
    tpl_ptr = before_comp.get("ptr")
    if tpl_ptr:
        return tpl_ptr
    try:
        for t_row in (g.division_templates(me) or []):
            if t_row.get("name") == tpl_name and t_row.get("ptr"):
                return t_row["ptr"]
    except Exception:
        return None
    return None


def _execute_template_edit(
    g,
    me: str,
    tpl_name: str,
    before_comp: Dict[str, Any],
    a_line: Dict[str, int],
    a_supp: Dict[str, int],
) -> Dict[str, Any]:
    """执行改编制指令：真机走 templedit.edit_template，离线无 ptr 时回退 g.template_edit。"""
    tpl_ptr = _resolve_template_ptr(g, me, tpl_name, before_comp)
    if tpl_ptr:
        try:
            import templedit as _te

            ptr_int = int(tpl_ptr, 16) if isinstance(tpl_ptr, str) else int(tpl_ptr)
            return _te.edit_template(g, ptr_int, a_line, False, a_supp)
        except Exception as e:
            return {"ok": False, "error": repr(e)}
    if hasattr(g, "template_edit"):
        try:
            return g.template_edit(tpl_name, line=a_line, support=a_supp, dry_run=False, tag=me)
        except TypeError:
            return g.template_edit(tpl_name, line=a_line, support=a_supp, dry_run=False)
        except Exception as e:
            return {"ok": False, "error": repr(e)}
    return {"ok": False, "error": "cannot resolve template pointer for '%s'" % tpl_name}


def _finalize_template_upgrade(
    g,
    me: str,
    pkey: str,
    tpl_name: str,
    before_comp: Dict[str, Any],
    a_line: Dict[str, int],
    a_supp: Dict[str, int],
    net_deficit: Dict[str, float],
    auto_rebalance: bool,
    dry_run: bool,
    out: Dict[str, Any],
) -> Dict[str, Any]:
    """根据已匹配/干跑/实机三种分支完成编制升级收尾与产线配平联动。"""
    reb_fn = mc_hook("rebalance_production", rebalance_production)
    if out["already_matches"]:
        out["note"] = "template '%s' already matches preset '%s'" % (tpl_name, pkey)
        if auto_rebalance and net_deficit:
            out["production_rebalance"] = reb_fn(g, tag=me, dry_run=dry_run, extra_demand=net_deficit)
        return out
    if out["army_xp"] is not None and out["army_xp"] < out["estimated_xp_cost"]:
        out["xp_warning"] = (
            "army XP %.1f may be below estimated cost %d (engine CanExecute will decide exact cost)"
            % (out["army_xp"], out["estimated_xp_cost"])
        )
    if dry_run:
        if auto_rebalance:
            out["production_rebalance_preview"] = reb_fn(g, tag=me, dry_run=True, extra_demand=net_deficit)
        out["note"] = "dry_run preview only; pass dry_run=false to apply template upgrade and rebalance factories"
        return out

    edit_res = _execute_template_edit(g, me, tpl_name, before_comp, a_line, a_supp)
    out["template_edit"] = edit_res
    if not edit_res.get("ok"):
        out["ok"] = False
        out["error"] = edit_res.get("error") or "template_edit failed"
        return out
    if auto_rebalance:
        out["production_rebalance"] = reb_fn(g, tag=me, dry_run=False, extra_demand=net_deficit)
    return out


def upgrade_template_preset(
    g,
    preset: str = "inf_9_3",
    template: Optional[str] = None,
    tag=None,
    auto_rebalance: bool = True,
    dry_run: bool = True,
) -> Dict[str, Any]:
    """一键将主力模板升级为老手预设，并自动计算装备缺口与联动挪厂。"""
    me = mc_hook("_safe_tag", _safe_tag)(g, tag)
    presets_map = mc_hook("TEMPLATE_PRESETS", TEMPLATE_PRESETS)
    pkey = str(preset or "").strip().lower()
    if pkey not in presets_map:
        return {
            "ok": False,
            "tag": me,
            "error": "unknown preset '%s'" % preset,
            "available_presets": {
                k: {"name": v["name"], "line": v["line"], "support": v["support"]}
                for k, v in presets_map.items()
            },
        }
    spec = presets_map[pkey]
    tpl_name, all_tpls = mc_hook("_pick_template_for_role", _pick_template_for_role)(
        g, me, spec["role"], template_name=template
    )
    if not tpl_name:
        return {"ok": False, "tag": me, "error": "no matching template found", "templates": all_tpls}

    before_comp = mc_hook("_read_template_comp", _read_template_comp)(g, tpl_name, me)
    if not before_comp:
        return {"ok": False, "tag": me, "template": tpl_name, "error": "cannot read template composition"}

    b_line = {k: int(v) for k, v in (before_comp.get("line") or {}).items() if int(v or 0) > 0}
    b_supp = {k: int(v) for k, v in (before_comp.get("support") or {}).items() if int(v or 0) > 0}
    a_line, a_supp = dict(spec["line"]), dict(spec["support"])
    already_matches = (b_line == a_line and b_supp == a_supp)

    raw_xp = _read_army_xp_raw(g, me)
    army_xp = round(raw_xp, 1) if raw_xp is not None else None
    xp_fn = mc_hook("_estimate_template_xp_cost", _estimate_template_xp_cost)
    est_xp = 0 if already_matches else xp_fn(b_line, b_supp, a_line, a_supp)

    tpl_divs = _count_divisions_with_template(g, me, tpl_name)
    eq_delta_per_div, eq_total_added, net_deficit = _estimate_upgrade_equipment_deficit(
        g, me, b_line, b_supp, a_line, a_supp, max(tpl_divs, 12)
    )
    out: Dict[str, Any] = {
        "ok": True,
        "tag": me,
        "preset": pkey,
        "preset_name": spec["name"],
        "template": tpl_name,
        "divisions_using_template": tpl_divs,
        "dry_run": bool(dry_run),
        "already_matches": already_matches,
        "before": {"line": b_line, "support": b_supp},
        "target": {"line": a_line, "support": a_supp},
        "army_xp": army_xp,
        "estimated_xp_cost": est_xp,
        "equipment_delta_per_division": eq_delta_per_div,
        "equipment_added_total_est": eq_total_added,
        "net_equipment_deficit_est": net_deficit,
    }
    return _finalize_template_upgrade(
        g, me, pkey, tpl_name, before_comp, a_line, a_supp, net_deficit, auto_rebalance, dry_run, out
    )
