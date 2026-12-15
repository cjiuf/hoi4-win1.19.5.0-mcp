# -*- coding: utf-8 -*-
"""军事编组 / 指挥官 / 海空燃油 / 宣战理由 / 战线失地熔断红点检测器。"""
from __future__ import annotations

import sys
from typing import Any, Dict, List, Optional

from .rules import CONFIG, RedDotContext, _make_item, _oi_ready


def detect_unassigned_divs(ctx: RedDotContext) -> List[Dict[str, Any]]:
    unassigned = ctx.g.unassigned_divisions(ctx.tag) or []
    if not unassigned:
        return []
    return [_make_item(
        "UNASSIGNED_DIVS",
        "存在 %d 个陆军师未编入集团军" % len(unassigned),
        {"count": len(unassigned)},
        ["hoi4_assign_divisions() 或 hoi4_housekeep() 将空闲师编入集团军"],
        severity="block", tier=len(unassigned),
        signature="UNASSIGNED_DIVS:%d" % len(unassigned), housekeepable=True,
    )]


def _read_order_groups_fast(ctx: RedDotContext) -> List[Dict[str, Any]]:
    ogs_rows: List[Dict[str, Any]] = []
    if sys.platform == "win32" and getattr(ctx.g, "p", None) is not None and hasattr(ctx.g.p, "u64"):
        try:
            import armyops_win as _aw

            p = ctx.g.p
            for og in _aw.armies(ctx.g, ctx.country) or []:
                try:
                    if bool(p.u8(og + _aw.OG_IS_GROUP)):
                        continue
                    lp = int(p.u64(og + _aw.OG_LEADER) or 0)
                    ogs_rows.append({
                        "ptr": hex(og),
                        "divisions": int(p.i32(og + _aw.OG_DIVISIONS + 0x0C) or 0),
                        "leader_ptr": hex(lp) if lp else 0,
                        "is_army_group": False,
                    })
                except Exception:
                    continue
        except Exception:
            ogs_rows = []
    if not ogs_rows and hasattr(ctx.g, "order_groups") and _oi_ready(ctx.g, fast=ctx.fast):
        ogs_rows = ctx.g.order_groups(ctx.tag) or []
    return ogs_rows


def detect_headless_armies(ctx: RedDotContext) -> List[Dict[str, Any]]:
    ogs_rows = _read_order_groups_fast(ctx)
    if not ogs_rows:
        return []
    headless = [
        {"ptr": og.get("ptr"), "divisions": int(og.get("divisions") or 0), "is_army_group": bool(og.get("is_army_group"))}
        for og in ogs_rows
        if int(og.get("divisions") or 0) > 0 and not (og.get("leader") or og.get("leader_ptr") or og.get("general"))
    ]
    if not headless:
        return []
    used_ptrs = {str(og.get("leader_ptr") or og.get("leader")).lower() for og in ogs_rows if og.get("leader_ptr") or og.get("leader")}
    free_gens: List[Dict[str, Any]] = []
    try:
        for r in (ctx.g.available_generals(ctx.tag) or {}).get("generals") or []:
            rk = r.get("rank")
            if rk is not None and rk != "corps_commander":
                continue
            lp = str(r.get("leader_ptr") or "").lower()
            if lp and lp not in used_ptrs:
                free_gens.append({
                    "name": r.get("name") or r.get("key"), "leader_ptr": r.get("leader_ptr"),
                    "rank": rk, "attack": r.get("attack"), "defense": r.get("defense"),
                })
    except Exception:
        free_gens = []
    if free_gens:
        return [_make_item(
            "ARMY_NO_GENERAL",
            "存在 %d 支在编集团军未指派将领（有 %d 名空闲陆军将领可用）" % (len(headless), len(free_gens)),
            {"headless_armies": headless[:6], "free_generals_count": len(free_gens), "top_free_generals": free_gens[:5]},
            ["hoi4_assign_commander(...) 为无将领集团军任命指挥官", "或调用 hoi4_housekeep() 自动补齐集团军将领"],
            severity="block", tier=len(headless),
            signature="ARMY_NO_GENERAL:%d:%s" % (len(headless), ",".join(sorted(str(x["ptr"]) for x in headless))),
            housekeepable=True,
        )]
    return [_make_item(
        "ARMY_NO_GENERAL_POOL_EMPTY",
        "存在 %d 支无将领集团军，但将领池已空（不阻塞开表）" % len(headless),
        {"headless_armies": headless[:6], "free_generals_count": 0},
        ["可花指挥点招募新将领，或合并零散集团军"],
        severity="advisory", tier=len(headless), signature="ARMY_NO_GENERAL_EMPTY:%d" % len(headless),
    )]


def detect_air_navy_and_fuel(ctx: RedDotContext) -> List[Dict[str, Any]]:
    import equipmeta as _em

    fuel = getattr(ctx.country, "fuel", None)
    if fuel is None and hasattr(ctx.country, "summary"):
        fuel = (ctx.country.summary() or {}).get("fuel")
    try:
        fuel_critical = bool(_em.is_fuel_critical(fuel))
    except Exception:
        fuel_critical = False
    sev = "advisory" if fuel_critical else ("block" if (ctx.at_war or ctx.config["peace_air_navy_block"]) else "advisory")
    items: List[Dict[str, Any]] = []
    wings, fleets = [], []

    if _oi_ready(ctx.g, fast=ctx.fast):
        try:
            wings = ctx.g._air_snapshot() or []
            combat_w = [w for w in wings if (w.get("type") or "") != "transport_plane"]
            idle_w = [w for w in combat_w if not (w.get("mission") or w.get("missions"))]
            if idle_w:
                items.append(_make_item(
                    "IDLE_AIR",
                    "%s存在 %d/%d 支作战空军联队未指派任务%s" % ("【战时】" if ctx.at_war else "【和平】", len(idle_w), len(combat_w), "（燃油枯竭期允许待命省油）" if fuel_critical else ""),
                    {"idle_wings": len(idle_w), "total_combat_wings": len(combat_w), "at_war": ctx.at_war, "fuel_critical": fuel_critical},
                    ["hoi4_air_wings() / hoi4_air_mission(...) 为空闲联队指派制空或对地支援任务"],
                    severity=sev, tier=len(idle_w), signature="IDLE_AIR:%d:%d:%d" % (int(ctx.at_war), int(fuel_critical), len(idle_w)),
                ))
        except Exception:
            pass
        try:
            fleets = (ctx.g._navy_snapshot() if hasattr(ctx.g, "_navy_snapshot") else []) or []
            tfs = [t for f in fleets if not f.get("is_reserve") for t in (f.get("task_forces") or []) if not t.get("is_reserve") and int(t.get("mission") or 0) != 8]
            idle_tf = [t for t in tfs if not (t.get("effective_mission") or t.get("mission") or t.get("queued_mission"))]
            if idle_tf:
                items.append(_make_item(
                    "IDLE_NAVY",
                    "%s存在 %d/%d 支非预备舰队未指派任务%s" % ("【战时】" if ctx.at_war else "【和平】", len(idle_tf), len(tfs), "（燃油枯竭期允许停港省油）" if fuel_critical else ""),
                    {"idle_task_forces": len(idle_tf), "total_task_forces": len(tfs), "at_war": ctx.at_war, "fuel_critical": fuel_critical, "handles": [tf.get("handle") for tf in idle_tf[:6]]},
                    ["hoi4_fleets() / hoi4_naval_mission(...) 为舰队指派护航/巡逻/破交任务"],
                    severity=sev, tier=len(idle_tf), signature="IDLE_NAVY:%d:%d:%d" % (int(ctx.at_war), int(fuel_critical), len(idle_tf)),
                    housekeepable=not fuel_critical,
                ))
        except Exception:
            pass

    fz = _em.compute_fuel_zero_alert(fuel, wings, fleets)
    if fz:
        fz_txt = str(fz)[len("FUEL_ZERO:"):].strip() if str(fz).startswith("FUEL_ZERO:") else str(fz)
        exporters: List[str] = []
        try:
            import trade_win as _tw

            exporters = _tw.suggest_exporters(ctx.g, resource="oil", importer_tag=ctx.tag, limit=3) or []
        except Exception:
            exporters = []
        oil_act = (
            "hoi4_trade(partner='%s', resource='oil', amount=8) 紧急进口石油%s，或暂停非必要海空任务"
            % (exporters[0], ("（备选卖方: %s）" % ", ".join(exporters[1:])) if len(exporters) > 1 else "")
            if exporters
            else "先调用 hoi4_trade_routes() 查看非敌对石油卖方，再用该国 3 字母 TAG 调用 hoi4_trade 进口石油，或暂停非必要海空任务"
        )
        items.append(_make_item(
            "FUEL_ZERO", fz_txt,
            {"fuel": round(float(fuel or 0.0), 1), "alert": str(fz), "suggested_oil_exporters": exporters},
            [oil_act, "如无可用卖方/民工，调用 hoi4_ack_red_dot(code='FUEL_ZERO', reason='说明节油/炼油对策')"],
            severity="block", tier=1, signature="FUEL_ZERO:1",
        ))
    return items


def detect_wargoals(ctx: RedDotContext) -> List[Dict[str, Any]]:
    import diplomacy as _dip

    try:
        import combat as _cb

        enemies_now = {str(x).upper() for x in (_cb.enemy_tags(ctx.g, ctx.tag) or ())}
    except Exception:
        enemies_now = set()
    non_decl = {str(ctx.tag or "").upper()}
    try:
        non_decl |= set(_dip.non_declarable_friendly_tags(ctx.g, tag=ctx.tag) or ())
    except Exception:
        pass

    wg_rows, wg_ok = _dip.country_wargoals_fast(ctx.g, tag=ctx.tag, valid_only=True)
    cb_rows = []
    if wg_ok:
        for r in wg_rows or []:
            tgt_t = str(r.get("target_tag") or "").upper()
            if r.get("target_exists") is False or r.get("valid") is False or not tgt_t or tgt_t in non_decl or tgt_t in enemies_now:
                continue
            cb_rows.append({"target": tgt_t, "wargoal": r.get("wargoal") or "wargoal", "ptr": r.get("ptr")})
    cb_rows.sort(key=lambda x: (x["target"], str(x["wargoal"])))
    cb_targets = {x["target"] for x in cb_rows}
    items: List[Dict[str, Any]] = []

    if cb_rows:
        first_tgt = cb_rows[0]["target"]
        items.append(_make_item(
            "CB_AVAILABLE",
            "有未使用的宣战理由（会过期）(%d): %s" % (len(cb_rows), ", ".join("%s(%s)" % (x["target"], x["wargoal"]) for x in cb_rows[:5])),
            {"count": len(cb_rows), "wargoals": cb_rows[:8]},
            [
                "hoi4_war_readiness(target='%s') 核验战备后再决定是否 hoi4_declare_war(target='%s')" % (first_tgt, first_tgt),
                "如暂不宣战，必须显式调用 hoi4_ack_red_dot(code='CB_AVAILABLE', force=True, reason='说明暂缓宣战理由')",
            ],
            severity="strict", tier=len(cb_rows),
            signature="CB_AVAILABLE:" + ",".join("%s:%s" % (x["target"], x["wargoal"]) for x in cb_rows),
        ))

    prev_just = ctx.state.setdefault("active_justifying", set())
    lost_just = ctx.state.setdefault("lost_justifying", set())
    prev_date = ctx.state.get("last_date_raw")
    if prev_date is not None and ctx.date_raw is not None and int(ctx.date_raw) < int(prev_date) - 24:
        prev_just.clear()
        lost_just.clear()
    if ctx.date_raw is not None:
        ctx.state["last_date_raw"] = int(ctx.date_raw)

    cur_just = {
        str(r.get("target") or "").upper()
        for r in (_dip.justifying_fast(ctx.g, tag=ctx.tag) or [])
        if r.get("target") and str(r.get("target") or "").upper() not in non_decl
    }
    lost_just.difference_update(cur_just | cb_targets | enemies_now | non_decl)
    for tgt_d in (prev_just - cur_just):
        if tgt_d not in cb_targets and tgt_d not in enemies_now and tgt_d not in non_decl:
            lost_just.add(tgt_d)
    prev_just.clear()
    prev_just.update(cur_just)

    if lost_just:
        ls = sorted(lost_just)
        items.append(_make_item(
            "JUSTIFY_LOST",
            "正当化结束但没有产生宣战理由 (%d): %s" % (len(ls), ", ".join(ls[:5])),
            {"targets": ls},
            ["hoi4_wargoals() 与 hoi4_justifying() 核查宣战理由是否被取消或已过期", "确认后调用 hoi4_ack_red_dot(code='JUSTIFY_LOST', force=True, reason='已确认原因与后续对策')"],
            severity="strict", tier=len(ls), signature="JUSTIFY_LOST:" + ",".join(ls),
        ))
    return items


def _read_controlled_land_count(g: Any, tag: str) -> Optional[int]:
    try:
        import mapdata as _md

        cmap = _md.province_controller_map(g)
        if not cmap:
            return None
        tag_u = str(tag or "").upper()
        try:
            _, ptype = _md.load_definitions()
        except Exception:
            ptype = None
        if ptype:
            return sum(1 for pid, owner in cmap.items() if owner == tag_u and ptype.get(pid) == "land")
        return sum(1 for owner in cmap.values() if owner == tag_u)
    except Exception:
        return None


def _check_territory_loss(
    g: Any,
    tag: str,
    date_raw: Optional[int],
    ring: List[List[int]],
    *,
    loss_7d_thresh: Optional[int] = None,
    step_loss_thresh: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    if date_raw is None:
        return None
    _eng = sys.modules.get("autopilot.reddots.engine")
    _reader = getattr(_eng, "_read_controlled_land_count", _read_controlled_land_count) if _eng is not None else _read_controlled_land_count
    cur_cnt = _reader(g, tag)
    if cur_cnt is None:
        return None
    day_idx = int(date_raw) // 24
    l7_th = int(CONFIG.get("front_collapse_7d_loss", 10) if loss_7d_thresh is None else loss_7d_thresh)
    st_th = int(CONFIG.get("front_collapse_step_loss", 6) if step_loss_thresh is None else step_loss_thresh)
    if ring and day_idx < int(ring[-1][0]):
        ring.clear()
    prev_cnt = int(ring[-1][2]) if ring else cur_cnt
    step_loss = max(0, prev_cnt - cur_cnt)
    entry = [day_idx, int(date_raw), int(cur_cnt)]
    if not ring:
        ring.append(entry)
    elif int(ring[-1][0]) == day_idx:
        ring[-1] = entry
    else:
        ring.append(entry)
        del ring[:-16]
        while len(ring) > 2 and int(ring[0][0]) < day_idx - 14:
            ring.pop(0)
    if len(ring) < 2 and step_loss < st_th:
        return {"triggered": False, "current_provs": cur_cnt, "base_provs": cur_cnt, "loss_7d": 0, "step_loss": step_loss, "window_days": 0}
    win = [x for x in ring[:-1] if (day_idx - int(x[0])) <= 7] or [ring[0]]
    base_e = max(win, key=lambda x: int(x[2]))
    loss_7d = max(0, int(base_e[2]) - cur_cnt)
    win_days = max(1, day_idx - int(base_e[0])) if int(base_e[0]) < day_idx else 0
    triggered = bool((l7_th > 0 and loss_7d >= l7_th) or (st_th > 0 and step_loss >= st_th))
    return {
        "triggered": triggered, "current_provs": cur_cnt, "base_provs": int(base_e[2]),
        "loss_7d": loss_7d, "step_loss": step_loss, "window_days": win_days,
        "threshold_7d": l7_th, "threshold_step": st_th,
    }


def detect_front_collapse(ctx: RedDotContext) -> List[Dict[str, Any]]:
    if not ctx.at_war:
        ctx.state.setdefault("territory_ring", []).clear()
        return []
    fc = _check_territory_loss(ctx.g, tag=ctx.tag, date_raw=ctx.date_raw, ring=ctx.state.setdefault("territory_ring", []))
    if not fc or not fc.get("triggered"):
        return []
    loss_7d, step_loss = int(fc["loss_7d"]), int(fc["step_loss"])
    return [_make_item(
        "FRONT_COLLAPSE",
        "战线大规模失地熔断：近 %d 天净丢 %d 省（单拍骤丢 %d 省，当前实控 %d 省 / 基准 %d 省）"
        % (int(fc["window_days"]), loss_7d, step_loss, int(fc["current_provs"]), int(fc["base_provs"])),
        fc,
        [
            "立即调用 hoi4_inspect(queries=[{'topic':'front_topology'}]) 定位失血战区与补给/空域缺口",
            "调集预备队固守防线或收缩至补给线后再推进；确认知悉并处置后可 ack_red_dot(code='FRONT_COLLAPSE', force=True, reason=...)",
        ],
        severity="strict", tier=max(1, (max(loss_7d, step_loss) // 5) + 1),
        signature="FRONT_COLLAPSE:%d:%d:%d" % (int(fc["current_provs"]), loss_7d, step_loss),
    )]
