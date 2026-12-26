# -*- coding: utf-8 -*-
"""战前边境驻军、微操指令、原生战役计划与综合宣战战备核验子 Mixin（拆分自 battleplan_orders.py）。"""
from __future__ import annotations

import sys
import time as _time

from ._bpo_readiness_checks import (
    append_advisory_warnings,
    evaluate_diplomatic_escalation,
    parse_ack_co_belligerents,
    read_country_war_basics,
    run_hard_tactical_checks,
)


def _check_directive_staleness(g, info, row):
    """检测已激活前线指令距离上次 tick 的耗时，并结合游戏暂停态区分告警与提示。"""
    age = row.get("hours_since_tick")
    paused_now = None
    try:
        import session as _sess_fd

        paused_now = bool(_sess_fd.is_paused(g))
    except Exception:
        paused_now = None
    info["game_paused"] = paused_now
    if age is not None and age > 72:
        if paused_now:
            info["paused_note"] = (
                "game is currently paused; last tick was %s game hours ago "
                "(not stalled while paused)" % age
            )
        else:
            info["warning"] = (
                "last tick was %s game hours ago; the worker may be stalled" % age
            )


def _scan_facing_plans(g, armyops_win, ogs, facing):
    """扫描所有集团军面朝目标国的 type-2 前线与 type-1 进攻线，返回 `(armies, best)`。"""
    armies, best = [], None
    for og in ogs:
        try:
            rows = armyops_win.orders(g, og)
        except Exception:
            continue
        kids = None
        for o in rows:
            if o["type"] != 2:
                continue
            rf = tuple(int(x) for x in (o.get("root_front") or ()))
            if rf not in facing:
                continue
            if kids is None:
                try:
                    kids = armyops_win.order_children(g, og)
                except Exception:
                    kids = []
            mine = [c for c in kids if c["root"] == o["id"] and c["type"] == 1]
            row = {
                "army": hex(og),
                "order": o["id"],
                "assigned_divisions": int(o.get("assigned_divisions") or 0),
                "offensive_lines": len(mine),
                "offensive_assigned": sum(int(c.get("assigned") or 0) for c in mine),
            }
            armies.append(row)
            if row["assigned_divisions"] > 0 and row["offensive_lines"] > 0:
                best = row
    return armies, best


def _format_front_plan_problem(tgt, armies):
    """根据面向敌国的前线扫描结果生成可执行的缺口诊断文案。"""
    if not armies:
        return (
            "no front line faces %s -- draw it BEFORE declaring with "
            "hoi4_army_battleplans(enemy_tag=%s) (peacetime drawing is "
            "allowed on purpose)" % (tgt, tgt)
        )
    if all(r["assigned_divisions"] <= 0 for r in armies):
        return (
            "the front line against %s exists but NO army is assigned to "
            "it (assigned_divisions == 0) -- run hoi4_assign_divisions("
            "orders_group=..., enemy_tag=%s) and read hoi4_orders back "
            "until assigned > 0" % (tgt, tgt)
        )
    return (
        "the front line against %s has divisions but NO offensive "
        "line -- a front alone only holds, it never attacks. Add the "
        "arrow with hoi4_offensive_line(orders_group=..., "
        "parent_order_id=...)" % (tgt,)
    )


class BattleplanReadinessMixin:
    """战前边境驻军、微操指令、原生战役计划与综合宣战战备核验子 Mixin。"""

    def _border_divisions(self, target_tag, tag=None):
        """统计己方当前实际驻守在对敌陆地边境省上的陆军师数量。"""
        import divenum
        import mapdata
        import unitorders

        c = self._c(tag)
        me = c.tag
        tgt = str(target_tag).upper()
        out = {
            "own_tag": me,
            "enemy_tag": tgt,
            "border_provinces": 0,
            "border_sample": [],
            "divisions_on_border": 0,
            "divisions_count": 0,
        }
        try:
            cmap = mapdata.province_controller_map(self)
            border = mapdata.border_provinces(self, me, tgt, owner_by_id=cmap)
        except Exception as e:
            out["error"] = "border map failed: %r" % (e,)
            return out
        out["border_provinces"] = len(border)
        out["border_sample"] = border[:16]
        try:
            rows = divenum.armies(self, me)
        except Exception as e:
            out["error"] = "division list failed: %r" % (e,)
            return out
        out["divisions_count"] = rows["count"]
        bset = set(border)
        on = []
        for a in rows["armies"]:
            try:
                pv = unitorders.province_of(self, a)
            except Exception:
                continue
            if pv in bset:
                on.append(pv)
        out["divisions_on_border"] = len(on)
        return out

    def _front_directive_check(self, target_tag):
        """检查目标方向的前线微操指令（frontd）是否真实存活并处于驱动状态。"""
        from runtime_sub.c2_hooks import require_service
        movemicro = require_service("movemicro")

        tgt = str(target_tag).upper()
        try:
            rows = (movemicro.front_directives(self) or {}).get("directives") or []
        except Exception as e:
            return {"ok": False, "error": repr(e)}
        row = next(
            (r for r in rows if str(r.get("enemy_tag") or "").upper() == tgt), None
        )
        info = {
            "directive": bool(row),
            "stance": (row or {}).get("stance"),
            "last_tick": (row or {}).get("last_tick"),
            "hours_since_tick": (row or {}).get("hours_since_tick"),
        }
        if not row:
            info["problem"] = (
                "no front directive armed for %s -- run army_battleplan(target='%s') / "
                "set_spearhead_task(target_enemy='%s') in Compact Plan DSL "
                "(or hoi4_set_front_directive(enemy_tag='%s') in Full mode)"
                % (tgt, tgt, tgt, tgt)
            )
            return info
        lt = row.get("last_tick") or {}
        pid = getattr(self.p, "pid", None)
        if not lt:
            info["problem"] = (
                "directive stored but NEVER ticked (last_tick is null): "
                "nothing is driving the army. Start the frontd worker or "
                "call hoi4_tactical_front_tick(force=true)"
            )
            return info
        if lt.get("pid") is not None and pid is not None and int(lt["pid"]) != int(pid):
            info["problem"] = (
                "last_tick belongs to game pid %s, current pid is %s -- "
                "stale tick from a previous process" % (lt.get("pid"), pid)
            )
            return info
        seen = lt.get("divisions_seen")
        if seen is not None and int(seen) <= 0:
            info["problem"] = (
                "the last tick ran but saw 0 of our divisions, so it has "
                "nothing to command -- the army is not on the map for the "
                "executor (check hoi4_army_status / hoi4_armies; for deep handle checks "
                "enable HOI4_MCP_ALLOW_DEBUG=1 and run hoi4_division_selftest)"
            )
            return info
        info["ok"] = True
        _check_directive_staleness(self, info, row)
        return info

    def _front_plan_check(self, target_tag, tag=None):
        """原生战役计划核验：要求存在正对敌国、挂有陆军师且配有进攻线的前线计划。"""
        tgt = str(target_tag).upper()
        info = {"enemy_tag": tgt, "ok": False, "armies": []}
        if sys.platform != "win32":
            info["ok"] = True
            info["skipped"] = "native battle-plan check is Windows-only"
            return info
        import armyops as _ao
        import armyops_win as A

        try:
            co = self._c(tag)
            ogs = [
                og for og in _ao.orders_groups(self, co) if not self.p.u8(og + A.OG_IS_GROUP)
            ]
        except Exception as e:
            info["problem"] = "cannot enumerate armies: %r" % (e,)
            return info
        try:
            segs = A.fronts_towards(self, tgt, co.tag)
        except Exception as e:
            info["problem"] = "cannot enumerate front sections: %r" % (e,)
            return info
        facing = {tuple(int(x) for x in s["front_handle"]) for s in segs}
        info["sections_facing"] = len(facing)
        if not facing:
            info["problem"] = (
                "no front section of %s touches %s -- there is no border "
                "to draw a front line on" % (co.tag, tgt)
            )
            return info
        armies, best = _scan_facing_plans(self, A, ogs, facing)
        info["armies"] = armies
        if best:
            info["ok"] = True
            info["plan"] = best
            return info
        info["problem"] = _format_front_plan_problem(tgt, armies)
        return info

    def war_readiness_check(
        self,
        target_tag,
        tag=None,
        force=False,
        hard=True,
        ack_co_belligerents=False,
        confirm_escalation=False,
    ):
        """宣战前纯只读综合战备检查，区分战术门禁与 D-20 高危战略升级门禁。"""
        t0 = _time.perf_counter()
        timings_ms = {}
        me = self._c(tag).tag
        tgt_tag = str(target_tag).upper()
        div, my_divs, enemy_divs, rifles, completed, year = read_country_war_basics(
            self, me, tgt_tag, timings_ms
        )
        tactical_blockers, strategic_blockers, warnings = [], [], []
        checks = {
            "divisions": {
                "count": my_divs,
                "source": div.get("source"),
                "verified": div.get("verified"),
            }
        }
        if div.get("warning"):
            checks["divisions"]["warning"] = div["warning"]

        ack_named_tags, ack_bool = parse_ack_co_belligerents(ack_co_belligerents)
        diplo, total_enemy_est, severe_tags, unconfirmed = evaluate_diplomatic_escalation(
            self,
            me,
            tgt_tag,
            my_divs,
            enemy_divs,
            hard,
            force,
            ack_named_tags,
            ack_bool,
            bool(confirm_escalation),
            checks,
            strategic_blockers,
            warnings,
            timings_ms,
        )
        if not my_divs:
            tactical_blockers.append(
                "no divisions: %s reports 0 (source=%s). Either the army really is "
                "gone or the enumeration is broken -- in both cases a war is lost "
                "before it starts. Check hoi4_armies or enable HOI4_MCP_ALLOW_DEBUG=1 "
                "and run hoi4_division_selftest(deep=true) to tell the two apart" % (me, div.get("source"))
            )
        if hard:
            run_hard_tactical_checks(
                self, me, tgt_tag, tag, checks, tactical_blockers, warnings, timings_ms
            )
        append_advisory_warnings(
            self, me, tgt_tag, my_divs, enemy_divs, total_enemy_est, rifles, year, completed, warnings
        )
        timings_ms["total"] = round((_time.perf_counter() - t0) * 1000.0, 2)
        blockers = list(strategic_blockers) + list(tactical_blockers)
        return {
            "ready": not blockers,
            "blockers": blockers,
            "tactical_blockers": tactical_blockers,
            "strategic_blockers": strategic_blockers,
            "strategic_escalation_required_ack": sorted(unconfirmed) if severe_tags else [],
            "warnings": warnings,
            "advisory_only": bool(warnings) and not blockers,
            "reasons": blockers + ([] if force else warnings),
            "checks": checks,
            "my_divisions": my_divs,
            "enemy_divisions": enemy_divs,
            "total_enemy_divisions_est": total_enemy_est,
            "target_faction": diplo.get("target_faction"),
            "guaranteed_by": diplo.get("guaranteed_by") or [],
            "overlord": diplo.get("overlord"),
            "subjects": diplo.get("subjects") or [],
            "co_belligerents": diplo.get("co_belligerents") or [],
            "new_co_belligerents": diplo.get("new_co_belligerents") or [],
            "co_belligerent_borders": diplo.get("co_belligerent_borders") or [],
            "infantry_equipment_stockpile": round(rifles, 1),
            "year": year,
            "completed_snowball": sorted(f for f in self.GER_SNOWBALL if f in completed),
            "timings_ms": timings_ms,
        }
