# -*- coding: utf-8 -*-
"""自动划前线（plan_front）、补给容量护栏与集团军战斗计划批量激活领域 Mixin。"""
from __future__ import annotations

import sys

from ._bp_execute import (
    _read_pause_idler,
    arm_single_army_front,
    fallback_single_army_plan,
    sweep_orphan_children_and_empty_fronts,
    wait_advance_gains,
)
from ._bp_select import (
    apply_supply_trim_and_cap,
    filter_front_targets,
    resolve_explicit_armies,
    select_auto_armies,
)


def _prepare_front_armies(g, A, co, enemy_tag, best, sub_from, sub_to, armies, tag, guard, force, out):
    import armyops
    raw_ogs = [og for og in armyops.orders_groups(g, co) if not g.p.u8(og + A.OG_IS_GROUP)]
    if armies:
        all_og, special_reserved, special_summary, err = resolve_explicit_armies(g, A, raw_ogs, armies, tag)
    else:
        all_og, special_reserved, special_summary, err = select_auto_armies(
            g, A, co, enemy_tag, raw_ogs, best, sub_from, sub_to, out
        )
    if err is not None:
        return None, None, None, err
    if special_summary and "armies_with_special_orders" not in out["steps"]:
        out["steps"]["armies_with_special_orders"] = special_summary

    sizes = {}
    for og in all_og:
        try:
            all_d = A.divisions_of(g, og) or []
            res_s = special_reserved.get(og)
            sizes[og] = len([d for d in all_d if d not in res_s]) if res_s else len(all_d)
        except Exception:
            sizes[og] = 0
    all_og = [og for og in all_og if sizes.get(og)]
    if not all_og:
        return None, None, None, {"ok": False, "error": "no army with divisions"}
    all_og, err_cap = apply_supply_trim_and_cap(g, A, co, enemy_tag, all_og, sizes, guard, force, out)
    return all_og, sizes, special_reserved, err_cap


def _execute_front_plan(g, A, co, all_og, best, sub_from, sub_to, plan, targets, special_reserved, enemy_tag, tag, wait_seconds, out):
    p = g.p
    idler, paused_off, was_paused = _read_pause_idler(p)
    out["resumed_for_plan"] = was_paused
    if was_paused:
        p.write(idler + paused_off, b"\x00")
    try:
        results = [
            arm_single_army_front(
                g, A, og, best, sub_from, sub_to,
                plan[i]["from"], plan[i]["to"], targets, special_reserved, enemy_tag, out,
            )
            for i, og in enumerate(all_og)
        ]
        out["steps"]["armed"] = results
        out["steps"]["children"] = [
            (c["id"], c["assigned"], c["executing"])
            for og in all_og for c in A.order_children(g, og)
        ]
        sweep_orphan_children_and_empty_fronts(g, A, co, all_og, out)
        out["ok"] = bool(results) and all(r["ok"] for r in results)
        if wait_seconds:
            out["steps"]["advance"] = wait_advance_gains(g, A, co, enemy_tag, tag, wait_seconds)
        return out
    finally:
        if was_paused and idler:
            p.write(idler + paused_off, b"\x01")


class BattleplanMixin:
    """自动划前线（plan_front）、补给容量护栏与集团军战斗计划批量激活领域 Mixin。"""

    def _best_front_segment(self, segs, divisions=None):
        """选择距离己方陆军师最近的前线区段（仅陆路距离，避免误选海外殖民地长边境）。"""
        import collections
        import mapdata
        import unitorders

        starts = []
        for d in (divisions or []):
            try:
                pv = unitorders.province_of(self, d)
            except Exception:
                pv = None
            if pv:
                starts.append(pv)
        dist = {}
        if starts:
            adj = mapdata.build_adjacency()
            dist = {s: 0 for s in starts}
            q = collections.deque(starts)
            while q:
                u = q.popleft()
                for v in adj.get(u, ()):
                    if v not in dist:
                        dist[v] = dist[u] + 1
                        q.append(v)
        best, best_key = None, None
        for s in segs:
            d_val = min((dist.get(p, 9999) for p in s["border_provinces"]), default=9999) if dist else 0
            key = (d_val, -len(s["border_provinces"]))
            if best_key is None or key < best_key:
                best, best_key = s, key
        return best or (segs[0] if segs else None)

    def plan_front(
        self, enemy_tag, tag=None, armies=None, split=True, depth=2,
        force=False, wait_seconds=0, dry_run=False,
    ):
        """原生按集团军切片划前线（一军一段 + 补给封顶 + 特种单与多战线隔离）。"""
        if sys.platform != "win32":
            return {"ok": False, "error": "plan_front is the Windows native-plan path"}
        import armyops_win as A

        enemy_tag = str(enemy_tag or "").upper()
        if not enemy_tag:
            return {"ok": False, "error": "no enemy tag"}
        co = self._c(tag)
        out = {"enemy_tag": enemy_tag, "backend": "windows", "steps": {}}
        try:
            out["at_war"] = enemy_tag in ((self.wars(tag) or {}).get("enemies") or [])
        except Exception:
            out["at_war"] = False

        segs = A.fronts_towards(self, enemy_tag, co.tag)
        if not segs:
            return {"ok": False, "error": "no front section faces %s" % enemy_tag}

        guard = self._supply_front_guard(enemy_tag, tag)
        out["steps"]["supply"] = guard
        try:
            cand_divs = [int(d["ptr"], 16) for d in (self.divisions(tag) or {}).get("divisions", [])]
        except Exception:
            cand_divs = []
        best = self._best_front_segment(segs, cand_divs)
        sub_from = int(best.get("slice_from", 0) or 0)
        sub_to = int(best.get("slice_to", A.FULL) or A.FULL)
        if sub_to <= sub_from:
            sub_from, sub_to = 0, A.FULL
        out["steps"]["front"] = {
            "handle": best["front_handle"], "section": best["section"],
            "border": len(best["border_provinces"]), "slice_range": [sub_from, sub_to],
            "sections_facing_enemy": len(segs),
            **({"front_area": best["front_area"]} if best.get("front_area") else {}),
        }

        targets = filter_front_targets(self, A, co, enemy_tag, best)
        out["steps"]["targets"] = targets[:20]
        if not targets:
            return {"ok": False, "error": "no enemy province %d steps in" % depth, "front": out["steps"]["front"]}

        all_og, sizes, special_reserved, err = _prepare_front_armies(
            self, A, co, enemy_tag, best, sub_from, sub_to, armies, tag, guard, force, out
        )
        if err is not None:
            return err

        n, span = len(all_og), max(1, sub_to - sub_from)
        plan = [
            {
                "army": hex(og), "divisions": sizes[og],
                "from": sub_from if not split else int(sub_from + span * i / n),
                "to": sub_to if not split else int(sub_from + span * (i + 1) / n),
            }
            for i, og in enumerate(all_og)
        ]
        out["steps"]["plan"] = plan
        out["steps"]["split"] = bool(split)
        if dry_run:
            return {**out, "ok": True, "dry_run": True}
        return _execute_front_plan(
            self, A, co, all_og, best, sub_from, sub_to, plan, targets, special_reserved, enemy_tag, tag, wait_seconds, out
        )

    def _supply_front_guard(self, enemy_tag, tag=None, ratio=1.25):
        """在画前线前估算本条战线补给容量并与总师数比对。"""
        try:
            from runtime_sub.c2_hooks import require_service
            _ss = require_service("staff_supply")
            fb = _ss.front_budget(self, enemy_tag, tag)
            need = self.divisions(tag, limit=1)["count"]
            cap = fb.get("capacity") or 0
            return {
                "ok": (not cap) or (need <= cap * ratio),
                "needed": need, "capacity": cap,
                "ratio": round(need / cap, 2) if cap else None,
                "per_province": fb.get("per_province"),
                "border_provinces": len(fb.get("border_provinces") or []),
            }
        except Exception as e:
            return {"ok": True, "error": repr(e)}

    def _win_battleplans(self, enemy_tag, tag=None, force=False, wait_seconds=0, armies=None, split=True):
        """Windows 战斗计划总入口：已有集团军时走一军一段 plan_front，否则回退单军建军路径。"""
        import armyops as _ao
        import armyops_win as A

        p = self.p
        enemy_tag = str(enemy_tag).upper()
        try:
            co = self._c(tag)
            have = [
                og for og in _ao.orders_groups(self, co)
                if not p.u8(og + A.OG_IS_GROUP) and len(A.divisions_of(self, og)) > 0
            ]
        except Exception:
            have = []
        if have or armies:
            res = self.plan_front(enemy_tag, tag, armies=armies, split=split, force=force, wait_seconds=wait_seconds)
            res["mode"] = "per-army-front-lines"
            return res
        out = {"enemy_tag": enemy_tag, "backend": "windows", "steps": {}}
        return fallback_single_army_plan(self, A, enemy_tag, tag, wait_seconds, out)

    def activate_army_battleplans(self, enemy_tag, tag=None, force=False, wait_seconds=0, armies=None, split=True):
        """一键激活陆军战斗计划（按集团军切分前线与进攻箭头）。"""
        return self._win_battleplans(enemy_tag, tag, force, wait_seconds, armies=armies, split=split)

    # ------------------------------------------------------- P2.1 集团军角色与矛头任务
    def set_army_role(self, orders_group, role, tag=None):
        """为集团军设定职责标签（line_holder / spearhead / manual）并持久化防互抢。"""
        import divreserve as _dr
        return _dr.set_army_role(self, orders_group, role, tag=tag)

    def army_roles(self, tag=None):
        """纯只读查询当前国家的集团军角色与矛头任务列表。"""
        import divreserve as _dr
        return _dr.get_army_roles(self, tag=tag)

    def set_spearhead_task(self, orders_group, target_enemy, target_provinces=None, mode="encircle", max_tiles=3, tag=None):
        """设定矛头集团军的突破/割包任务（自动设为 spearhead 角色由 frontd 单线程调度）。"""
        import divreserve as _dr
        return _dr.set_spearhead_task(
            self, orders_group, target_enemy, target_provinces=target_provinces,
            mode=mode, max_tiles=max_tiles, tag=tag,
        )

    def clear_spearhead_task(self, orders_group=None, reset_role=False, tag=None):
        """清除矛头集团军任务（可选将角色恢复为 line_holder）。"""
        import divreserve as _dr
        return _dr.clear_spearhead_task(self, orders_group=orders_group, reset_role=reset_role, tag=tag)

    def create_area_defense(self, orders_group, state_ids, flags=0x1F, tag=None, dry_run=False, seconds=2.0):
        """为指定集团军创建区域防卫订单（CCreateAreaDefenseCommand）。"""
        import _defense_orders
        import cmdwin

        return _defense_orders.create_area_defense(
            self, orders_group, state_ids, flags=flags, tag=tag,
            dry_run=dry_run, seconds=seconds, cmdwin_mod=cmdwin,
        )

    def edit_area_defense_states(
        self, orders_group, order_id, state_ids, replace=True, mode=None, tag=None, dry_run=False, seconds=2.0
    ):
        """整表替换或逐州反选（toggle）区域防卫订单的州列表（CEditAreaDefenseStateCommand）。"""
        import _defense_orders
        import cmdwin

        return _defense_orders.edit_area_defense_states(
            self, orders_group, order_id, state_ids, replace=replace, mode=mode,
            tag=tag, dry_run=dry_run, seconds=seconds, cmdwin_mod=cmdwin,
        )

    def set_area_defense_setting(
        self, orders_group, order_id, flag_mask, enabled, tag=None, dry_run=False, seconds=2.0
    ):
        """切换区域防卫订单单项设置开关位（CSetAreaDefenseSettingCommand）。"""
        import _defense_orders
        import cmdwin

        return _defense_orders.set_area_defense_setting(
            self, orders_group, order_id, flag_mask, enabled,
            tag=tag, dry_run=dry_run, seconds=seconds, cmdwin_mod=cmdwin,
        )
