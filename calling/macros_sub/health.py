# -*- coding: utf-8 -*-
"""纯只读战略体检红字看板、敌方装甲威胁静态扫描与 Markdown 简报渲染。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from session_state import make_facade_hook as _mk_facade_hook
mc_hook = _mk_facade_hook(("macros", "calling.macros"))
from .presets import (
    _prod_family,
    _read_army_xp_raw,
    _read_division_count,
    _read_production_lines,
    _safe_tag,
    _sum_stockpile_by_family,
)
from .templates import _pick_template_for_role, _read_template_comp


# ===================================================================== P2.4 敌方静态装甲估算
_BATTALION_ARMOR_BASE = {
    "modern_armor": 70.0,
    "super_heavy_armor": 95.0,
    "heavy_armor": 55.0,
    "heavy_sp_artillery_brigade": 48.0,
    "heavy_tank_destroyer_brigade": 52.0,
    "heavy_sp_anti_air_brigade": 45.0,
    "medium_armor": 38.0,
    "medium_sp_artillery_brigade": 32.0,
    "medium_tank_destroyer_brigade": 36.0,
    "medium_sp_anti_air_brigade": 30.0,
    "light_armor": 15.0,
    "light_sp_artillery_brigade": 12.0,
    "light_tank_destroyer_brigade": 14.0,
    "amphibious_armor": 25.0,
    "mechanized": 10.0,
    "armored_car": 6.0,
}


def _support_armor_values(supp: Dict[str, Any]) -> List[float]:
    """提取各支援连贡献的静态装甲列表。"""
    values: List[float] = []
    for k, cnt in supp.items():
        n = int(cnt or 0)
        if n <= 0:
            continue
        kl = str(k).lower()
        val = 12.0 if "light_tank_recon" in kl else (25.0 if "medium_flame_tank" in kl else 0.0)
        values.extend([val] * n)
    return values


def _estimate_template_armor(comp: Dict[str, Any]) -> Tuple[float, int]:
    """按 HOI4 1.11+ 师级装甲公式 `0.4*max + 0.6*avg` 估算模板静态装甲值与装甲营数。"""
    armor_base = mc_hook("_BATTALION_ARMOR_BASE", _BATTALION_ARMOR_BASE)
    line = (comp or {}).get("line") or {}
    supp = (comp or {}).get("support") or {}
    bn_armors: List[float] = []
    armor_bns = 0
    for k, cnt in line.items():
        n = int(cnt or 0)
        if n <= 0:
            continue
        kl = str(k).lower()
        val = float(armor_base.get(kl, 0.0))
        if val == 0.0 and ("armor" in kl or "tank" in kl):
            val = 30.0
        if val > 0.0:
            armor_bns += n
        bn_armors.extend([val] * n)
    bn_armors.extend(_support_armor_values(supp))
    if not bn_armors or armor_bns <= 0:
        return 0.0, 0
    est = 0.4 * max(bn_armors) + 0.6 * (sum(bn_armors) / float(len(bn_armors)))
    return round(est, 1), armor_bns


def _estimate_infantry_piercing(comp: Dict[str, Any]) -> Tuple[float, bool, bool]:
    """估算我方主力步兵模板静态穿甲能力，并标注是否已配防空/反坦。"""
    line = (comp or {}).get("line") or {}
    supp = (comp or {}).get("support") or {}
    has_supp_aa = int(supp.get("anti_air") or 0) > 0
    has_line_aa = int(line.get("anti_air_brigade") or 0) > 0
    has_supp_at = int(supp.get("anti_tank") or 0) > 0
    has_line_at = int(line.get("anti_tank_brigade") or 0) > 0
    piercing = 4.0
    if has_supp_aa:
        piercing = max(piercing, 28.0)
    if has_line_aa:
        piercing = max(piercing, 36.0)
    if has_supp_at:
        piercing = max(piercing, 48.0)
    if has_line_at:
        piercing = max(piercing, 65.0)
    return piercing, bool(has_supp_aa or has_line_aa), bool(has_supp_at or has_line_at)


def _collect_peacetime_targets(g, me: str) -> List[str]:
    """和平期收集持有有效 CB 或正在正当化的潜在对手 TAG 列表。"""
    targets: List[str] = []
    try:
        import diplomacy as _dip

        wg_rows, wg_ok = _dip.country_wargoals_fast(g, tag=me, valid_only=True)
        if wg_ok:
            for r in (wg_rows or ()):
                t = str(r.get("target_tag") or "").upper()
                if t and t != me and t not in targets:
                    targets.append(t)
        for r in (_dip.justifying_fast(g, tag=me) or ()):
            t = str(r.get("target") or "").upper()
            if t and t != me and t not in targets:
                targets.append(t)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('macros_sub.health._collect_peacetime_targets', _diag_e)
    return targets


def _collect_threat_enemy_tags(g, me: str) -> Tuple[List[str], bool]:
    """收集需扫描装甲威胁的对手列表（战时取当前敌国，和平期取 CB/正当化目标）。"""
    enemies: List[str] = []
    at_war = False
    try:
        import combat as _cb

        enemies = [str(e).upper() for e in (_cb.enemy_tags(g, me) or ()) if e]
        at_war = bool(enemies)
    except Exception:
        enemies = []
    if not enemies:
        enemies = _collect_peacetime_targets(g, me)
    return enemies, at_war


def _read_enemy_templates(g, et: str) -> List[Dict[str, Any]]:
    """安全读取单个对手国家已探明的师模板构成列表。"""
    try:
        if not hasattr(g, "template_composition"):
            return []
        res = g.template_composition(et)
        if isinstance(res, list):
            return [row for row in res if isinstance(row, dict)]
        if isinstance(res, dict):
            return [res]
    except Exception:
        return []
    return []


def _scan_enemy_armor_threat(g, me: str, our_inf_comp: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """纯只读扫描当前对手已探明模板中的装甲威胁，对照我方步兵穿甲生成评估。"""
    enemies, at_war = _collect_threat_enemy_tags(g, me)
    est_armor_fn = mc_hook("_estimate_template_armor", _estimate_template_armor)
    est_pierce_fn = mc_hook("_estimate_infantry_piercing", _estimate_infantry_piercing)

    threats: List[Dict[str, Any]] = []
    for et in enemies[:6]:
        for comp in _read_enemy_templates(g, et):
            est_arm, arm_bns = est_armor_fn(comp)
            if est_arm >= 18.0:
                threats.append({
                    "enemy": et,
                    "template": str(comp.get("name") or "?"),
                    "est_armor": est_arm,
                    "armor_battalions": arm_bns,
                })

    threats.sort(key=lambda x: (-x["est_armor"], -x["armor_battalions"], x["enemy"]))
    our_piercing, has_aa, has_at = est_pierce_fn(our_inf_comp or {})
    top = threats[0] if threats else None
    need_alert = bool(top is not None and (not has_aa and not has_at or our_piercing < top["est_armor"]))
    return {
        "at_war": at_war,
        "checked_enemies": enemies[:6],
        "threats": threats[:5],
        "max_enemy_armor": top["est_armor"] if top else 0.0,
        "top_threat": top,
        "our_infantry_piercing_est": our_piercing,
        "our_has_aa": has_aa,
        "our_has_at": has_at,
        "alert": need_alert,
    }


# ===================================================================== 战略体检红字看板
def _check_army_year_target(
    g,
    me: str,
    year: int,
    metrics: Dict[str, Any],
    alerts: List[Dict[str, Any]],
) -> None:
    """体检项 1：对照国别剧本年份曲线检查当前陆军师规模是否滞后。"""
    divs_n = _read_division_count(g, me)
    metrics["divisions"] = divs_n
    target_divs = None
    try:
        import playbooks as _pbk

        tmap = (_pbk.get_playbook(me) or {}).get("target_divisions_by_year") or {}
        if year in tmap:
            target_divs = int(tmap[year])
        elif str(year) in tmap:
            target_divs = int(tmap[str(year)])
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('macros_sub.health._check_army_year_target', _diag_e)
    metrics["target_divisions_for_year"] = target_divs
    if target_divs and divs_n < int(target_divs * 0.80):
        alerts.append({
            "code": "ARMY_UNDER_TARGET",
            "severity": "warn",
            "title": "扩军落后于 %d 年目标：当前 %d 师 / 目标 %d 师（缺 %d 师）"
                     % (year, divs_n, target_divs, target_divs - divs_n),
            "action": "确保步枪/火炮产线充足后持续排训练队列扩军，切勿弱兵硬开多线战争",
        })


def _append_infantry_quality_alert(
    main_inf_tpl: str,
    inf_n: int,
    art_n: int,
    has_eng: bool,
    has_sart: bool,
    army_xp: float,
    alerts: List[Dict[str, Any]],
) -> None:
    """根据主力步兵炮兵营与关键支援连缺失情况生成红灯或提示告警。"""
    if art_n == 0 and army_xp >= 35.0:
        rec_preset = "inf_9_3" if army_xp >= 45.0 else "inf_9_1"
        alerts.append({
            "code": "WEAK_INFANTRY_TEMPLATE",
            "severity": "high",
            "title": "主力步兵 `%s` 仍是 %d步0炮弱编（陆军XP=%.0f 闲置！）"
                     % (main_inf_tpl, inf_n, army_xp),
            "action": "建议立即调 hoi4_upgrade_template_preset(preset='%s', auto_rebalance=true, dry_run=false) 一步换编并自动挪厂"
                      % rec_preset,
        })
    elif (not has_eng or not has_sart) and army_xp >= 25.0:
        alerts.append({
            "code": "MISSING_SUPPORT_COMPANIES",
            "severity": "warn",
            "title": "主力步兵 `%s` 缺少关键支援连(工兵/炮兵)，陆军XP=%.0f"
                     % (main_inf_tpl, army_xp),
            "action": "调 hoi4_upgrade_template_preset(preset='inf_9_3', auto_rebalance=true, dry_run=true) 查看升级方案",
        })


def _check_main_infantry_quality(
    g,
    me: str,
    metrics: Dict[str, Any],
    alerts: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """体检项 2：检查主力步兵师编制质量与陆军 XP 闲置情况，返回主力步兵模板构成。"""
    raw_xp = _read_army_xp_raw(g, me)
    army_xp = raw_xp if raw_xp is not None else 0.0
    metrics["army_xp"] = round(army_xp, 1)

    pick_fn = mc_hook("_pick_template_for_role", _pick_template_for_role)
    read_comp_fn = mc_hook("_read_template_comp", _read_template_comp)
    main_inf_tpl, _ = pick_fn(g, me, "infantry")
    if not main_inf_tpl:
        return None
    try:
        comp = read_comp_fn(g, main_inf_tpl, me)
        line = comp.get("line") or {}
        supp = comp.get("support") or {}
        inf_n = int(line.get("infantry") or 0)
        art_n = int(line.get("artillery_brigade") or 0)
        metrics["main_infantry_template"] = {
            "name": main_inf_tpl,
            "infantry": inf_n,
            "artillery_brigade": art_n,
            "support": sorted(k for k, v in supp.items() if int(v or 0) > 0),
        }
        _append_infantry_quality_alert(
            main_inf_tpl, inf_n, art_n,
            int(supp.get("engineer") or 0) > 0, int(supp.get("artillery") or 0) > 0,
            army_xp, alerts,
        )
        return comp
    except Exception:
        return None


def _check_production_imbalance(
    g,
    me: str,
    metrics: Dict[str, Any],
    alerts: List[Dict[str, Any]],
) -> None:
    """体检项 3：识别步枪超储占大厂而火炮库存/产线不足的产能倒挂问题。"""
    prod_family_fn = mc_hook("_prod_family", _prod_family)
    sum_stock_fn = mc_hook("_sum_stockpile_by_family", _sum_stockpile_by_family)
    try:
        st_tot = (g.equipment_stockpile(me) or {}).get("totals_by_equipment") or {}
        fam_stock = sum_stock_fn(st_tot)
        pls = _read_production_lines(g, me, swallow_error=False)
        mil_lines = [ln for ln in pls if ln.get("class") == "CMilitaryProductionLine"]
        inf_fac = sum(int(ln.get("factories") or 0) for ln in mil_lines if prod_family_fn(ln.get("equipment")) == "inf")
        art_fac = sum(int(ln.get("factories") or 0) for ln in mil_lines if prod_family_fn(ln.get("equipment")) == "art")
        rifles, arts = fam_stock.get("inf", 0.0), fam_stock.get("art", 0.0)
        metrics["key_stockpile"] = {
            "inf": round(rifles, 0),
            "art": round(arts, 0),
            "support": round(fam_stock.get("support", 0.0), 0),
        }
        metrics["key_factories"] = {"inf": inf_fac, "art": art_fac}
        if rifles >= 15000 and inf_fac >= 10 and (arts < 400 or art_fac < 6):
            alerts.append({
                "code": "PRODUCTION_IMBALANCE",
                "severity": "high",
                "title": "产能严重倒挂：步枪积压 %.0f 仍占 %d 厂，火炮库存仅 %.0f（%d 厂）"
                         % (rifles, inf_fac, arts, art_fac),
                "action": "立即调 hoi4_rebalance_production(dry_run=false) 一键从超储步枪线抽厂补火炮/支援/空军",
            })
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('macros_sub.health._check_production_imbalance', _diag_e)


def _check_supply_crisis(
    g,
    me: str,
    metrics: Dict[str, Any],
    alerts: List[Dict[str, Any]],
) -> None:
    """体检项 4：扫描全国前线断补超过 2 天的师与省份数量并触发红灯告警。"""
    try:
        import staff_supply as _ss

        ld = _ss.load(g, me, limit=300) or {}
        oos_divs = sum(int(r.get("n") or 0) for r in ld.values() if (r.get("oos_days") or 0) >= 2)
        oos_provs = sum(1 for r in ld.values() if (r.get("oos_days") or 0) >= 2)
        metrics["out_of_supply_divisions"] = oos_divs
        metrics["out_of_supply_provinces"] = oos_provs
        if oos_divs >= 3:
            alerts.append({
                "code": "SUPPLY_CRISIS",
                "severity": "high",
                "title": "前线断补危机：%d 个师（%d 省）已断补 >=2 天，组织度将暴跌"
                         % (oos_divs, oos_provs),
                "action": "不要继续往前线塞师！调 hoi4_plan_front_allocation 查看真实补给上限并把多余师撤作后方预备队",
            })
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('macros_sub.health._check_supply_crisis', _diag_e)


def _check_enemy_armor_threat(
    g,
    me: str,
    main_inf_comp: Optional[Dict[str, Any]],
    metrics: Dict[str, Any],
    alerts: List[Dict[str, Any]],
) -> None:
    """体检项 5：扫描对手装甲威胁并在我方主力步兵穿甲不足时预警。"""
    scan_fn = mc_hook("_scan_enemy_armor_threat", _scan_enemy_armor_threat)
    try:
        arm_scan = scan_fn(g, me, main_inf_comp)
        metrics["enemy_armor_threat"] = {
            "max_enemy_armor": arm_scan["max_enemy_armor"],
            "our_infantry_piercing_est": arm_scan["our_infantry_piercing_est"],
            "our_has_aa": arm_scan["our_has_aa"],
            "our_has_at": arm_scan["our_has_at"],
            "top_threat": arm_scan["top_threat"],
        }
        if arm_scan["alert"] and arm_scan["top_threat"]:
            top_t = arm_scan["top_threat"]
            sev = "high" if (arm_scan["at_war"] or top_t["est_armor"] >= 28.0) else "warn"
            extra_at = "；若敌重坦装甲持续高于42可进一步考虑加挂支援反坦连" if top_t["est_armor"] >= 42.0 else ""
            alerts.append({
                "code": "ENEMY_ARMOR_THREAT",
                "severity": sev,
                "title": (
                    "敌方装甲穿甲预警：%s 模板 `%s` 估算装甲 %.1f（%d装甲营），我方主力步兵穿甲估算仅 %.1f"
                    % (
                        top_t["enemy"],
                        top_t["template"],
                        top_t["est_armor"],
                        top_t["armor_battalions"],
                        arm_scan["our_infantry_piercing_est"],
                    )
                ),
                "action": (
                    "建议优先调 hoi4_upgrade_template_preset(preset='inf_9_3_aa', auto_rebalance=true, dry_run=true) "
                    "为步兵补防空兼穿甲支援连%s" % extra_at
                ),
            })
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('macros_sub.health._check_enemy_armor_threat', _diag_e)


def strategic_health_board(g, tag=None) -> Dict[str, Any]:
    """纯只读老手战略体检看板（嵌入回合简报顶部与 overview），直接把隐性胜负手标红。"""
    me = mc_hook("_safe_tag", _safe_tag)(g, tag)
    alerts: List[Dict[str, Any]] = []
    metrics: Dict[str, Any] = {"tag": me}

    try:
        d = g.date() or {}
        year = int(d.get("year") or 1936)
    except Exception:
        year = 1936
    metrics["year"] = year

    _check_army_year_target(g, me, year, metrics, alerts)
    main_inf_comp = _check_main_infantry_quality(g, me, metrics, alerts)
    _check_production_imbalance(g, me, metrics, alerts)
    _check_supply_crisis(g, me, metrics, alerts)
    _check_enemy_armor_threat(g, me, main_inf_comp, metrics, alerts)
    return {"ok": True, "tag": me, "metrics": metrics, "alerts": alerts}


def format_health_board_markdown(board: Dict[str, Any]) -> List[str]:
    """把战略体检看板格式化为紧凑 Markdown 行列表（供 turnengine 简报置顶）。"""
    alerts = (board or {}).get("alerts") or []
    metrics = (board or {}).get("metrics") or {}
    if not alerts and not metrics.get("main_infantry_template"):
        return []
    out = ["## 战略体检看板 (Staff Health)"]
    mt = metrics.get("main_infantry_template")
    if mt:
        out.append(
            "- 主力步兵 `%s`: %d步%d炮 (支援: %s) | 陆军XP: %s | 师数: %s%s"
            % (
                mt.get("name"), mt.get("infantry", 0), mt.get("artillery_brigade", 0),
                ",".join(mt.get("support") or []) or "无",
                metrics.get("army_xp", "?"),
                metrics.get("divisions", "?"),
                ("/目标%s" % metrics["target_divisions_for_year"]) if metrics.get("target_divisions_for_year") else "",
            )
        )
    for al in alerts[:5]:
        sev = "[红灯]" if al.get("severity") == "high" else "[提示]"
        out.append("- %s `%s`: %s" % (sev, al.get("code"), al.get("title")))
        if al.get("action"):
            out.append("  -> 建议: %s" % al["action"])
    return out
