# -*- coding: utf-8 -*-
"""工业产能（民工/军工/船坞）、练兵装备平衡与过时产线换代红点检测器。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn

from typing import Any, Dict, List, Optional, Tuple

from .rules import RedDotContext, _make_item


def _read_lines_and_bld(ctx: RedDotContext) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    lines: List[Dict[str, Any]] = []
    try:
        lines = ctx.g.production_lines(ctx.tag, include_obsolete=False) or []
    except TypeError:
        try:
            lines = ctx.g.production_lines() or []
        except Exception:
            lines = []
    except Exception:
        lines = []
    ctx.lines = lines

    bld: List[Dict[str, Any]] = []
    try:
        bld = ctx.g.construction_queue(ctx.tag) or []
    except TypeError:
        try:
            bld = ctx.g.construction_queue() or []
        except Exception:
            bld = []
    except Exception:
        bld = []
    return lines, bld


def _calc_mil_dock_idle(ctx: RedDotContext, lines: List[Dict[str, Any]]) -> Tuple[int, int, int, int, int, int, Dict[str, Any]]:
    alloc = None
    if hasattr(ctx.g, "factory_allocation"):
        try:
            alloc = ctx.g.factory_allocation(ctx.tag)
        except Exception:
            alloc = None
    if isinstance(alloc, dict) and alloc.get("source") == "engine_production_status":
        return (
            int(alloc["military_available"]), int(alloc["military_used"]), int(alloc["military_idle"]),
            int(alloc["naval_available"]), int(alloc["naval_used"]), int(alloc["naval_idle"]),
            alloc,
        )
    mil_total = int(getattr(ctx.country, "military_factories", 0) or 0)
    dock_total = int(getattr(ctx.country, "naval_dockyards", 0) or 0)
    mil_used = sum(int(l.get("factories") or 0) for l in lines if l.get("class") == "CMilitaryProductionLine")
    dock_used = sum(int(l.get("factories") or 0) for l in lines if l.get("class") in ("CNavalProductionLine", "CShipRefitProductionLine"))
    return mil_total, mil_used, max(0, mil_total - mil_used), dock_total, dock_used, max(0, dock_total - dock_used), {}


def detect_factories(ctx: RedDotContext) -> List[Dict[str, Any]]:
    lines, bld = _read_lines_and_bld(ctx)
    items: List[Dict[str, Any]] = []
    civ_total = int(getattr(ctx.country, "civilian_factories", 0) or 0)
    if civ_total > 0:
        if not bld:
            items.append(_make_item(
                "EMPTY_CONSTRUCTION",
                "建造队列为空（总民工 %d 座无施工项目）" % civ_total,
                {"civilian_factories": civ_total, "queue_len": 0},
                ["hoi4_add_construction(state=<州id>, building='industrial_complex'|'arms_factory')", "或调用 hoi4_housekeep() 自动补充建造队列"],
                severity="block", tier=1, signature="EMPTY_CONSTRUCTION:0", housekeepable=True,
            ))
        else:
            full_n = int(ctx.config["civ_full_line"])
            facs = [int(x.get("factories") or 0) for x in bld]
            assigned = sum(facs)
            if all(f >= full_n for f in facs) and (civ_total - assigned) >= max(8, civ_total // 3):
                items.append(_make_item(
                    "IDLE_CIV",
                    "建造队列仅 %d 项且全满 %d 厂（已派 %d/%d 民工，可能有可用民工闲置）" % (len(bld), full_n, assigned, civ_total),
                    {"queue_len": len(bld), "assigned_civ": assigned, "civilian_factories": civ_total},
                    ["hoi4_add_construction(...) 追加建造队列，确保可用民工不闲置"],
                    severity="block", tier=len(bld), signature="IDLE_CIV:%d:%d" % (len(bld), assigned), housekeepable=True,
                ))

    mil_t, mil_u, mil_i, dock_t, dock_u, dock_i, alloc = _calc_mil_dock_idle(ctx, lines)
    if mil_i >= int(ctx.config["idle_mil_min"]):
        items.append(_make_item(
            "IDLE_MIL",
            "存在 %d/%d 座空闲军工厂未分配产线" % (mil_i, mil_t),
            {"military_idle": mil_i, "military_total": mil_t, "military_used": mil_u},
            [
                "set_production(line=<行号>, amount=<新厂数>) 分配空闲军工（Full 模式: hoi4_set_production_amount）",
                "或调用 housekeep() / hoi4_housekeep() 按库存缺口自动补齐",
            ],
            severity="block", tier=mil_i, signature="IDLE_MIL:%d" % mil_i, housekeepable=True,
        ))
    if dock_t > 0 and dock_i >= int(ctx.config["idle_dock_min"]):
        items.append(_make_item(
            "IDLE_DOCK",
            "存在 %d/%d 座空闲海军船坞未分配造船线" % (dock_i, dock_t),
            {
                "dockyard_idle": dock_i, "dockyard_total": dock_t, "dockyard_used": dock_u,
                "repair_dockyards": int(alloc.get("naval_repair_dockyards") or 0),
                "refit_dockyards": int(alloc.get("naval_refit_used") or 0),
            },
            ["hoi4_production() 查看海军造船线行号", "set_production(line=<船坞行号>, amount=<新船坞数>) 分配空闲船坞（Full 模式: hoi4_set_production_amount）"],
            severity="block", tier=dock_i, signature="IDLE_DOCK:%d" % dock_i,
        ))
    return items


def _read_manpower(c: Any) -> Optional[float]:
    try:
        mp = getattr(c, "manpower", None)
        if callable(mp):
            mp = mp()
        if isinstance(mp, (int, float)):
            return float(mp)
        if hasattr(c, "summary"):
            ms = (c.summary() or {}).get("manpower")
            if isinstance(ms, (int, float)):
                return float(ms)
    except Exception as _exc:
        _diag_warn('autopilot\\reddots\\detectors_economy._read_manpower', _exc)
    return None


def detect_training_balance(ctx: RedDotContext) -> List[Dict[str, Any]]:
    stock_totals: Dict[str, Any] = {}
    rifles: Optional[float] = None
    try:
        stock_totals = (ctx.g.equipment_stockpile(ctx.tag) or {}).get("totals_by_equipment") or {}
        rifles = sum(float(v or 0.0) for k, v in stock_totals.items() if "infantry_equipment" in str(k).lower())
    except Exception as _exc:
        _diag_warn('autopilot\\reddots\\detectors_economy.detect_training_balance', _exc)
    if rifles is None:
        return []

    try:
        convs = ctx.g.conveyors(ctx.tag) or []
    except Exception:
        convs = []
    train_lines = sum(max(1, int(cv.get("lines") or 1)) for cv in convs)
    mp = _read_manpower(ctx.country)
    items: List[Dict[str, Any]] = []

    if (
        train_lines == 0
        and rifles >= float(ctx.config["surplus_no_train_rifles"])
        and (mp is None or mp >= float(ctx.config["surplus_no_train_manpower"]))
    ):
        tier = int(rifles // 10000) * 10000 or int(ctx.config["surplus_no_train_rifles"])
        items.append(_make_item(
            "SURPLUS_NO_TRAINING",
            "仓库步枪盈余 %.0f（人力 %s）但当前训练队列为空" % (rifles, ("%dk" % int(mp / 1000)) if mp is not None else "?"),
            {"rifles_stockpile": round(rifles, 1), "manpower": int(mp) if mp is not None else None, "conveyors": len(convs), "est_trainable_inf_divs": int(rifles // 1000)},
            ["hoi4_train_divisions(template='<师模板名>', lines=<线数>) 启动新师训练", "如刻意囤枪补前线或等待换装模板，调用 hoi4_ack_red_dot(code='SURPLUS_NO_TRAINING', reason='...')"],
            severity="block", tier=tier, signature="SURPLUS_NO_TRAINING:%d" % tier,
        ))

    if train_lines >= int(ctx.config["deficit_over_train_lines"]):
        low_rifles = rifles < float(ctx.config["deficit_rifles_max"])
        zero_core = [
            k for k in ("artillery_equipment", "support_equipment")
            if not any(k in str(ek).lower() and float(ev or 0.0) >= 100.0 for ek, ev in stock_totals.items())
        ]
        avg_eq = None
        if not low_rifles and hasattr(ctx.g, "divisions"):
            try:
                ratios = [float(d["equipment_ratio"]) for d in (ctx.g.divisions(ctx.tag) or []) if d.get("equipment_ratio") is not None]
                if ratios:
                    avg_eq = sum(ratios) / len(ratios)
            except Exception as _exc:
                _diag_warn('autopilot\\reddots\\detectors_economy.detect_training_balance', _exc)
        if low_rifles or (avg_eq is not None and avg_eq < float(ctx.config["deficit_equip_ratio_max"]) and zero_core):
            conv_bd = [
                {k: cv.get(k) for k in ("ptr", "template", "lines", "progress", "equipment_ratio", "stall_reason")}
                for cv in convs[:8]
            ]
            items.append(_make_item(
                "DEFICIT_OVER_TRAINING",
                "装备库存吃紧（步枪 %.0f）仍开启 %d 条训练队列，会抽干前线补充" % (rifles, train_lines),
                {
                    "training_lines": train_lines, "conveyors": len(convs), "conveyors_breakdown": conv_bd,
                    "rifles_stockpile": round(rifles, 1),
                    "avg_equipment_ratio": round(avg_eq, 3) if avg_eq is not None else None,
                    "scarce_core_types": zero_core,
                },
                [
                    "调用 cancel_training(lines=<削减线数>) 缩减多余或卡死(0.0)的训练队列，或提高步枪/火炮军工配额",
                    "如确需抢训应急部队，调用 ack_red_dot(code='DEFICIT_OVER_TRAINING', reason='...') 或在 wait_and_brief 传 ignore_red_dots=['DEFICIT_OVER_TRAINING']",
                ],
                severity="block", tier=train_lines,
                signature="DEFICIT_OVER_TRAINING:%d:%d" % (train_lines, int(rifles < 200)),
            ))
    return items


def detect_obsolete_lines(ctx: RedDotContext) -> List[Dict[str, Any]]:
    if not ctx.lines or not hasattr(ctx.g, "_active_variant_names"):
        return []
    import equipmeta as _em

    analyzed = _em.analyze_production_lines(ctx.lines, ctx.g._active_variant_names(ctx.tag)) or {}
    max_pb = float(ctx.config["obsolete_payback_max_days"])
    obs = [
        v for v in analyzed.values()
        if isinstance(v, dict) and v.get("obsolete") and v.get("upgrade_to")
        and (v.get("payback_days") is None or float(v["payback_days"]) <= max_pb)
    ]
    if not obs:
        return []
    obs.sort(key=lambda x: float(x.get("payback_days") or 0.0))
    sigs = sorted("%s:%s->%s" % (x.get("line"), x.get("equipment"), x.get("upgrade_to")) for x in obs)
    return [_make_item(
        "OBSOLETE_LINE",
        "存在 %d 条高收益过时产线（回本 <= %d 天）：%s -> %s" % (len(obs), int(max_pb), obs[0].get("equipment"), obs[0].get("upgrade_to")),
        {"count": len(obs), "lines": obs[:5]},
        [
            "upgrade_production(line=%s, equipment='%s')（Full 模式：hoi4_set_production_line_equipment(line=%s, equipment='%s', dry_run=False)）立即换装"
            % (obs[0].get("line"), obs[0].get("upgrade_to"), obs[0].get("line"), obs[0].get("upgrade_to")),
            "或调用 housekeep / hoi4_housekeep() 自动完成高收益换装",
        ],
        severity="block", tier=len(obs), signature="OBSOLETE_LINE:" + ",".join(sigs), housekeepable=True,
    )]


def _read_resource_ledger_fast(ctx: RedDotContext) -> Optional[Dict[str, Any]]:
    """O(1) 读取 CResourceManager 实时资源账本，不支持或降级时返回 None。"""
    if not hasattr(ctx.g, "resources"):
        return None
    try:
        res = ctx.g.resources(ctx.tag, include_trade=False, include_ledger=True)
    except TypeError:
        try:
            res = ctx.g.resources(ctx.tag, include_trade=False)
        except TypeError:
            try:
                res = ctx.g.resources(ctx.tag)
            except Exception:
                return None
        except Exception:
            return None
    except Exception:
        return None
    if not isinstance(res, dict) or res.get("balance_source") != "engine_resource_manager":
        return None
    return res


def detect_resource_shortage(ctx: RedDotContext) -> List[Dict[str, Any]]:
    """基于引擎 CResourceManager 实时净缺额触发非阻塞资源缺口提醒。"""
    res = _read_resource_ledger_fast(ctx)
    if not res:
        return []
    raw_short = res.get("shortages")
    if not isinstance(raw_short, dict) or not raw_short:
        return []
    ordered = sorted(
        (
            (str(k), float(v))
            for k, v in raw_short.items()
            if isinstance(v, (int, float)) and float(v) < 0.0
        ),
        key=lambda kv: kv[1],
    )
    if not ordered:
        return []
    worst = -ordered[0][1]
    total = sum(-v for _, v in ordered)
    min_single = float(ctx.config.get("resource_shortage_min", 8.0))
    min_total = float(ctx.config.get("resource_shortage_total_min", 12.0))
    if worst < min_single and total < min_total:
        return []
    brief_str = ", ".join("%s %.0f" % (k, v) for k, v in ordered[:4])
    top_res = ordered[0][0]
    tier = int(total // 10) * 10 or int(min_single)
    sig = "RESOURCE_SHORTAGE:" + ",".join("%s:%d" % (k, int(-v // 8)) for k, v in ordered)
    return [_make_item(
        "RESOURCE_SHORTAGE",
        "战略资源实时缺额：%s（缺料会降低军工/船坞产出效率）" % brief_str,
        {
            "shortages": {k: round(v, 2) for k, v in ordered},
            "total_deficit": round(total, 2),
            "available": res.get("available") or {},
            "consumption": res.get("consumption") or {},
            "balance_source": "engine_resource_manager",
        },
        [
            "trade(target='<卖方TAG>', resource='%s', amount=<民工数>) 进口补齐（Full 模式: hoi4_trade(target='<TAG>', resource='%s', amount=<民工数>)）"
            % (top_res, top_res),
            "hoi4_inspect(queries=[{'topic':'resources'}]) 查看完整可用量、消耗与实时贸易净结余（Full: hoi4_resources()）",
        ],
        severity="advisory", tier=tier, signature=sig,
    )]
