# -*- coding: utf-8 -*-
"""军事编组 / 指挥官 / 海空燃油 / 宣战理由 / 战线失地熔断红点检测器。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn

import sys
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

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
        except Exception as _exc:
            _diag_warn('autopilot\\reddots\\detectors_military.detect_air_navy_and_fuel', _exc)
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
        except Exception as _exc:
            _diag_warn('autopilot\\reddots\\detectors_military.detect_air_navy_and_fuel', _exc)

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
    except Exception as _exc:
        _diag_warn('autopilot\\reddots\\detectors_military.detect_wargoals', _exc)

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


def _default_landing_maps(g: Any) -> Tuple[Dict[int, str], Dict[int, str], Dict[int, List[int]]]:
    import mapdata
    from mapdata_sub import live_controllers as lc

    ow_raw = lc.province_owner_map(g)
    owner_map = ow_raw[0] if isinstance(ow_raw, tuple) else (ow_raw or {})
    ct_raw = lc.province_controller_map(g)
    ctrl_map = ct_raw[0] if isinstance(ct_raw, tuple) else (ct_raw or {})
    st_raw = mapdata.load_state_provinces()
    s2p = st_raw[0] if isinstance(st_raw, tuple) else (st_raw or {})
    return owner_map, ctrl_map, s2p


def _collect_allies_and_enemies(g: Any, my_tag: str) -> Tuple[Set[str], Set[str]]:
    allies: Set[str] = {my_tag}
    enemies: Set[str] = set()
    try:
        if hasattr(g, "faction"):
            fac = g.faction(my_tag) or {}
            allies.update(str(t).upper() for t in (fac.get("members") or []))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        allies.add(my_tag)
    try:
        if hasattr(g, "wars"):
            w = g.wars(my_tag) or {}
            enemies.update(str(t).upper() for t in (w.get("enemies") or []))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return allies, enemies
    return allies, enemies


def _scan_state_breaches(
    sid: Any,
    provs: List[Any],
    tag_u: str,
    allies: Set[str],
    enemies: Set[str],
    owner_map: Dict[int, str],
    ctrl_map: Dict[int, str],
) -> Optional[Dict[str, Any]]:
    if not provs:
        return None
    owner_counts: Dict[str, int] = defaultdict(int)
    enemy_provs: List[int] = []
    enemy_tags: Set[str] = set()
    for raw_pv in provs:
        pv = int(raw_pv)
        ow = str(owner_map.get(pv) or "").upper()
        ct = str(ctrl_map.get(pv) or "").upper()
        if ow:
            owner_counts[ow] += 1
        if ow in allies and ct in enemies:
            enemy_provs.append(pv)
            enemy_tags.add(ct)
    if not enemy_provs:
        return None
    # 以该州归属最多的盟友标签作为州名义拥有者
    main_owner = max(
        (t for t in owner_counts if t in allies),
        key=lambda t: owner_counts[t],
        default=tag_u,
    )
    return {
        "state_id": int(sid),
        "owner": main_owner,
        "is_mine": main_owner == tag_u,
        "enemy_tags": sorted(enemy_tags),
        "enemy_prov_count": len(enemy_provs),
        "total_prov_count": len(provs),
        "sample_provinces": sorted(enemy_provs)[:6],
    }


def find_hostile_landings(
    g: Any,
    my_tag: str,
    *,
    allies: Optional[Set[str]] = None,
    enemies: Optional[Set[str]] = None,
    owner_map: Optional[Dict[int, str]] = None,
    ctrl_map: Optional[Dict[int, str]] = None,
    state_to_provs: Optional[Dict[int, List[int]]] = None,
) -> List[Dict[str, Any]]:
    """对比法理 owner 与实时 controller，找出我方或盟友州中已被交战敌军占领的省份。"""
    tag_u = str(my_tag or "").upper()
    if allies is None or enemies is None:
        a2, e2 = _collect_allies_and_enemies(g, tag_u)
        allies = a2 if allies is None else allies
        enemies = e2 if enemies is None else enemies
    if not enemies:
        return []
    if owner_map is None or ctrl_map is None or state_to_provs is None:
        o2, c2, s2 = _default_landing_maps(g)
        owner_map = o2 if owner_map is None else owner_map
        ctrl_map = c2 if ctrl_map is None else ctrl_map
        state_to_provs = s2 if state_to_provs is None else state_to_provs

    hits = []
    for sid, provs in (state_to_provs or {}).items():
        row = _scan_state_breaches(sid, provs, tag_u, allies, enemies, owner_map, ctrl_map)
        if row is not None:
            hits.append(row)
    hits.sort(key=lambda r: (0 if r["is_mine"] else 1, -r["enemy_prov_count"], r["state_id"]))
    return hits


def _read_hostile_landings_throttled(ctx: RedDotContext) -> List[Dict[str, Any]]:
    """快扫路径下同游戏日内复用短期缓存，避免 1.5s 后台急刹线程高频全图扫描内存。"""
    interval = float((ctx.config or CONFIG).get("hostile_landing_fast_interval_s", 15.0))
    now_ts = time.monotonic()
    cache = ctx.state.get("hostile_landing_cache") if isinstance(ctx.state, dict) else None
    if (ctx.fast and interval > 0.0 and isinstance(cache, dict)
            and cache.get("date_raw") == ctx.date_raw
            and (now_ts - float(cache.get("ts") or 0.0)) < interval):
        return list(cache.get("hits") or ())
    hits = find_hostile_landings(ctx.g, ctx.tag)
    if isinstance(ctx.state, dict):
        ctx.state["hostile_landing_cache"] = {"date_raw": ctx.date_raw, "ts": now_ts, "hits": hits}
    return hits


def detect_hostile_landing(ctx: RedDotContext) -> List[Dict[str, Any]]:
    """红点检测：战时本土州失守触发 HOSTILE_LANDING 严控停表，仅盟友州失地降级为 advisory 提醒。"""
    if not ctx.at_war:
        return []
    try:
        hits = _read_hostile_landings_throttled(ctx)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, AttributeError, ImportError):
        return []
    if not hits:
        return []
    mine_hits = [h for h in hits if h["is_mine"]]
    ally_hits = [h for h in hits if not h["is_mine"]]
    total_provs = sum(h["enemy_prov_count"] for h in hits)
    scope_label = "本土 %d 州" % len(mine_hits) if mine_hits else "盟友 %d 州" % len(hits)
    top = hits[:5]
    summary = ", ".join("%d(%s:%d省)" % (h["state_id"], "/".join(h["enemy_tags"]), h["enemy_prov_count"]) for h in top)
    # 签名仅绑定失守州 ID 集合（不绑逐省数），避免常规战线单省拉锯反复作废 ack 引发停表风暴
    sig = "HOSTILE_LANDING:M=%s:A=%s" % (
        ",".join(str(h["state_id"]) for h in mine_hits[:12]),
        ",".join(str(h["state_id"]) for h in ally_hits[:8]),
    )
    return [_make_item(
        "HOSTILE_LANDING",
        "敌军登陆/失守告警：%s出现敌方实时控制省（共 %d 省：%s）" % (scope_label, total_provs, summary),
        {"mine_states_count": len(mine_hits), "ally_states_count": len(ally_hits),
         "states_count": len(hits), "total_enemy_provs": total_provs, "states": hits[:12]},
        [
            "核查该州邻近我方驻军（避免登陆师锁死港口干看）",
            "撤销失效登陆单并派兵反推或挂载区域防卫订单",
        ],
        severity="strict" if mine_hits else "advisory",
        tier=len(mine_hits) * 10 + min(len(hits), 9),
        signature=sig,
    )]
