# -*- coding: utf-8 -*-
"""装备升级属性差分、换装回本估算及库存过剩/空军缺口/燃油枯竭告警辅助（拆自 equipmeta.py）。"""
from __future__ import annotations

from _equipmeta_parse import STAT_LABELS

SURPLUS_PER_DIV = (
    ("infantry_equipment", 200.0, 5000.0),
    ("support_equipment", 15.0, 800.0),
    ("artillery_equipment", 18.0, 800.0),
    ("anti_air_equipment", 12.0, 600.0),
    ("anti_tank_equipment", 12.0, 600.0),
    ("motorized_equipment", 15.0, 1000.0),
    ("mechanized_equipment", 15.0, 800.0),
    ("light_tank", 12.0, 600.0),
    ("medium_tank", 12.0, 600.0),
)

FUEL_CRITICAL_THRESHOLD = 10.0

_AIR_LABELS = {
    "fighter": "战斗机",
    "cas": "近距支援机(CAS)",
    "tac_bomber": "战术轰炸机",
    "nav_bomber": "海军轰炸机",
    "strat_bomber": "战略轰炸机",
}


def format_stat_delta(old_meta: dict, new_meta: dict) -> str:
    """将两个同族装备的战斗数值差格式化为简洁中文摘要。"""
    s0 = (old_meta or {}).get("stats") or {}
    s1 = (new_meta or {}).get("stats") or {}
    parts = []
    for field, label in STAT_LABELS:
        v0, v1 = s0.get(field), s1.get(field)
        if v0 is None or v1 is None:
            continue
        diff = float(v1) - float(v0)
        if abs(diff) < 1e-4:
            continue
        if field == "reliability":
            pct = round(diff * 100.0, 1)
            if abs(pct) >= 0.5:
                parts.append("%+.0f%% %s" % (pct, label))
            continue
        if diff > 0:
            parts.append("+%g %s" % (round(diff, 1), label))
        elif field in ("soft_attack", "breakthrough", "defense", "air_attack"):
            parts.append("%g %s" % (round(diff, 1), label))
        if len(parts) >= 4:
            break
    if not parts:
        y0, y1 = (old_meta or {}).get("year"), (new_meta or {}).get("year")
        if y0 and y1 and y1 > y0:
            return "%d→%d 换代升级" % (y0, y1)
        return "同族更高代次型号"
    return " / ".join(parts)


def _combat_power_score(st: dict) -> float:
    return (
        float(st.get("soft_attack") or 0.0) * 1.2
        + float(st.get("hard_attack") or 0.0) * 1.0
        + float(st.get("breakthrough") or 0.0) * 1.0
        + float(st.get("defense") or 0.0) * 0.6
        + float(st.get("air_attack") or 0.0) * 2.0
        + float(st.get("air_defence") or 0.0) * 1.0
        + float(st.get("air_agility") or 0.0) * 0.5
        + float(st.get("air_ground_attack") or 0.0) * 1.8
        + float(st.get("air_bombing") or 0.0) * 1.2
    )


def estimate_retool(line: dict, old_meta: dict, new_meta: dict):
    """估算同 archetype 换装的效率损失百分比、回本天数与可读说明。"""
    loss_pct = 30
    s0 = (old_meta or {}).get("stats") or {}
    s1 = (new_meta or {}).get("stats") or {}
    p0, p1 = _combat_power_score(s0), _combat_power_score(s1)
    c0 = float(s0.get("build_cost_ic") or line.get("unit_cost") or 1.0)
    c1 = float(s1.get("build_cost_ic") or c0)
    if p0 > 0 and p1 > p0:
        eff_gain = max(0.08, (p1 / p0) / max(0.7, (c1 / max(c0, 0.1)) ** 0.5) - 1.0)
    else:
        eff_gain = 0.20

    lost_ic_days = (loss_pct / 100.0) * 20.0
    payback_days = int(round(max(10.0, min(90.0, lost_ic_days / max(eff_gain, 0.08)))))
    fac = int(line.get("factories") or 0)
    icpd = float(line.get("output_per_day") or 0.0)
    if fac > 0 and icpd > 0:
        text = "损失约 %d%% 效率，当前 %d 厂 / %.1f IC/天 → 约 %d 天回本" % (
            loss_pct, fac, icpd, payback_days
        )
    else:
        text = "损失约 %d%% 效率，约 %d 天回本" % (loss_pct, payback_days)
    return loss_pct, payback_days, text


def format_obsolete_alert(item: dict) -> str:
    """按文案模板格式化三要素齐全的装备代差告警。"""
    rec_word = "建议立刻换" if int(item.get("payback_days") or 99) <= 45 else "建议择机换装"
    return (
        "OBSOLETE_LINE(line %d): %s → %s (%s); 换装%s，%s -> %s"
        % (
            int(item["line"]),
            item["equipment"],
            item["upgrade_to"],
            item.get("upgrade_gain") or "换代升级",
            item.get("retool_cost") or "损失约 30% 效率",
            rec_word,
            item.get("suggested_action") or "",
        )
    )


def compute_surplus_lines(lines, stockpile_totals, total_mil: int, div_count: int):
    """识别库存严重过剩（库存 / 安全储备基准 > 2.0）且仍占军工 > 20% 的产线。"""
    total_mil = max(int(total_mil or 0), 1)
    div_count = max(int(div_count or 0), 1)
    totals = stockpile_totals or {}
    out = []
    for line in (lines or []):
        if line.get("class") != "CMilitaryProductionLine":
            continue
        fac = int(line.get("factories") or 0)
        share = fac / float(total_mil)
        if fac < 5 or share <= 0.20:
            continue
        eq = str(line.get("equipment") or "")
        eq_low = eq.lower()
        hit = next(((p, pd, fl) for p, pd, fl in SURPLUS_PER_DIV if p in eq_low), None)
        if hit is None:
            continue
        fam_key, per_div, floor_need = hit
        stock_qty = sum(float(v or 0.0) for k, v in totals.items() if k and fam_key in str(k).lower())
        reserve_need = max(floor_need, div_count * per_div)
        ratio = stock_qty / max(reserve_need, 1.0)
        if ratio <= 2.0:
            continue
        keep = max(2, min(fac - 1, int(round(total_mil * 0.14))))
        surplus_fac = max(0, fac - keep)
        if surplus_fac <= 0:
            continue
        idx = int(line["index"])
        out.append({
            "line": idx, "equipment": eq, "family": fam_key,
            "stockpile": int(round(stock_qty)), "reserve_need": int(round(reserve_need)),
            "ratio": round(ratio, 2), "surplus_ratio": round(ratio, 2),
            "factories": fac, "total_mil": total_mil,
            "factory_share_pct": round(share * 100.0, 1),
            "suggested_factories": keep, "surplus_factories": surplus_fac,
            "suggested_action": "hoi4_set_production_amount(line=%d, amount=%d)" % (idx, keep),
            "alert": (
                "SURPLUS(line %d): %s 库存 %d（为安全储备基准 %d 的 %.1f 倍），"
                "仍占 %d/%d 座军工（%.0f%%），可腾出约 %d 座军工给缺口产线（如战斗机/CAS/装甲）"
                " -> hoi4_set_production_amount(line=%d, amount=%d)"
                % (idx, eq, int(round(stock_qty)), int(round(reserve_need)), ratio,
                   fac, total_mil, share * 100.0, surplus_fac, idx, keep)
            ),
        })
    out.sort(key=lambda x: (-x["surplus_factories"], -x["ratio"]))
    return out


def _classify_air_eq(eq_low: str):
    if "fighter" in eq_low or "small_plane_airframe" in eq_low:
        return "fighter"
    if "cas" in eq_low or "small_plane_cas" in eq_low:
        return "cas"
    if "tac_bomber" in eq_low or "medium_plane_airframe" in eq_low:
        return "tac_bomber"
    if "nav_bomber" in eq_low or "small_plane_naval" in eq_low:
        return "nav_bomber"
    if "strat_bomber" in eq_low or "large_plane_airframe" in eq_low:
        return "strat_bomber"
    return None


def compute_air_gap_alerts(wings, lines):
    """识别在编作战飞机规模与月产能严重脱节的机型（AIR_GAP）。"""
    deployed = {}
    for w in (wings or []):
        wtype = str(w.get("type") or "").lower()
        if wtype and wtype != "transport_plane":
            deployed[wtype] = deployed.get(wtype, 0) + int(w.get("planes") or 0)

    monthly_prod = {}
    for ln in (lines or []):
        if ln.get("class") != "CMilitaryProductionLine":
            continue
        upd = float(ln.get("output_units_per_day") or 0.0)
        if upd <= 0:
            continue
        mtype = _classify_air_eq(str(ln.get("equipment") or "").lower())
        if mtype:
            monthly_prod[mtype] = monthly_prod.get(mtype, 0.0) + upd * 30.0

    deprio_types = {"tac_bomber", "strat_bomber"}
    alerts = []
    for wtype, count in sorted(deployed.items(), key=lambda kv: -kv[1]):
        if count < 200:
            continue
        mprod = monthly_prod.get(wtype, 0.0)
        rate = mprod / float(count)
        if rate < 0.05:
            lbl = _AIR_LABELS.get(wtype, wtype)
            hint = (
                "若不打算主力使用%s可忽略，否则增配军工或改转战斗机/CAS" % lbl
                if wtype in deprio_types else "建议立刻给%s产线增配军工" % lbl
            )
            alerts.append(
                "AIR_GAP(%s): 在编%s %d 架，当前月产仅 %.1f 架（月补充率 %.1f%% < 5%%），"
                "高强度空战损耗无法补回 -> %s" % (wtype, lbl, count, mprod, rate * 100.0, hint)
            )
    return alerts


def is_fuel_critical(fuel) -> bool:
    """燃油是否已枯竭（<= 10.0）。"""
    if fuel is None:
        return False
    try:
        return float(fuel) <= FUEL_CRITICAL_THRESHOLD
    except (ValueError, TypeError):
        return False


def compute_fuel_zero_alert(fuel, wings, fleets):
    """识别燃油归零/枯竭但海空力量仍挂着任务执行（FUEL_ZERO）。"""
    if not is_fuel_critical(fuel):
        return None
    fval = float(fuel)
    active_wings = sum(
        1 for w in (wings or [])
        if (w.get("type") or "") != "transport_plane" and w.get("mission")
    )
    active_tfs = 0
    for f in (fleets or []):
        if f.get("is_reserve"):
            continue
        f_regs = f.get("regions")
        if f_regs is not None and int(f_regs) <= 0:
            continue
        for tf in (f.get("task_forces") or []):
            if tf.get("is_reserve"):
                continue
            tf_regs = tf.get("regions")
            if tf_regs is not None and int(tf_regs) <= 0:
                continue
            m = int(tf.get("effective_mission") or tf.get("mission") or 0)
            if m > 0 and m != 8:
                active_tfs += 1
    if active_wings == 0 and active_tfs == 0:
        return None
    return (
        "FUEL_ZERO: 当前燃油为 %.0f，但仍有 %d 个空军联队与 %d 个海军特遣舰队挂着任务 —— "
        "无油状态下飞机无法有效起飞、舰船与装甲战斗力暴跌，继续扩产战机/舰艇也无法发挥战力"
        " -> 立即调用 hoi4_trade(partner='<出口国TAG，如ROM/SOV/VEN>', resource='oil', amount=8) "
        "进口石油 / 建合成炼油厂 / 暂停非必要海空巡逻" % (fval, active_wings, active_tfs)
    )
