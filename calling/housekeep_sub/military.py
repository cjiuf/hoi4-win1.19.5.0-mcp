# -*- coding: utf-8 -*-
"""陆军训练队列修复、募兵托管与未编组师编组/将领/前线激活子 Mixin。"""
from __future__ import annotations

import sys


def _summarize_conveyors(conv):
    """提取在训队列的精简摘要字段列表。"""
    return [
        {
            "conveyor": cv.get("ptr"),
            "template": cv.get("template"),
            "lines": cv.get("lines"),
            "series": cv.get("series"),
            "progress": cv.get("progress"),
            "equipment_ratio": cv.get("equipment_ratio"),
            "stall_reason": cv.get("stall_reason"),
        }
        for cv in conv
    ]


def _base_recruitment_plan(count, rifles, conv_len):
    """按现有师数、步枪库存与在训带数计算基础目标 (max_convs, lines)。"""
    if count >= 95:
        return 1, 2
    if rifles >= 12000:
        return 5, 3
    if rifles >= 4000:
        return 4, 3
    if rifles >= 1200:
        return 2, 2
    if rifles >= 300:
        return 1, 2
    # 步枪极低且已有训练带时保持幂等，不再叠加新带以免触发缺装过训红点
    return (conv_len if conv_len >= 1 else 1), 2


class MilitaryHousekeepMixin:
    """陆军募兵队列与未编组师自动编组 Mixin。"""

    def _conveyor_progress(self, conv):
        """读取单条训练队列的 (已满训线数, 最大训练进度)。"""
        p = self.p
        from domains._shared import _arr
        ptr = int(conv["ptr"], 16) if isinstance(conv, dict) else int(conv)
        if sys.platform == "win32":
            arr_off, dep_off, prog_off = 0x78, 0x30, 0x60
        else:
            arr_off, dep_off, prog_off = 0x70, 0x28, 0x60
        done, best = 0, 0.0
        for ln in _arr(p, ptr, arr_off):
            md = p.u64(ln + dep_off)
            if not md or md < 0x10000000000:
                continue
            prog = p.u32(md + prog_off) / 1e5
            best = max(best, prog)
            if prog >= 0.999:
                done += 1
        return done, round(best, 3)

    def _repair_single_conveyor(self, c, conv, want_state, want_prov, has_prio_cmd, divs, hist):
        """为单条在训队列设置首都部署省与高装备优先级；连续两轮卡死于 100% 则移除。"""
        key = (c.tag, conv["packed_handle"])
        row = {
            "conveyor": conv["ptr"],
            "template": conv.get("template"),
            "lines": conv.get("lines"),
            "series": conv.get("series"),
            "state_id": want_state,
            "deploy_province": want_prov,
        }
        if conv.get("equipment_ratio") is not None:
            row["equipment_ratio"] = conv.get("equipment_ratio")
        if conv.get("stall_reason"):
            row["stall_reason"] = conv.get("stall_reason")
            if conv.get("stall_detail"):
                row["stall_detail"] = conv.get("stall_detail")
        try:
            with self:
                rv = self._run_cmd(self.cmd.make(
                    "SetConveyorLocation",
                    conveyor_handle=conv["packed_handle"],
                    province_id=int(want_prov),
                ))
                row["location_ok"] = bool(rv & 0xFF)
                row["location_error"] = getattr(self, "_last_cmd_error", "")
                if has_prio_cmd:
                    rv2 = self._run_cmd(self.cmd.make(
                        "SetConveyorPriority",
                        conveyor_handle=conv["packed_handle"],
                        priority=2,
                    ))
                    row["priority_ok"] = bool(rv2 & 0xFF)
            done, best = self._conveyor_progress(conv)
            row["finished_lines"] = done
            row["max_progress"] = best
            if not row.get("location_ok") and done:
                self._handle_stuck_conveyor(conv, key, divs, done, hist, row)
        except Exception as e:
            row["error"] = str(e)
        return row

    def _handle_stuck_conveyor(self, conv, key, divs, done, hist, row):
        """对连续两轮满训却无法落地的死队列执行保守清理，首轮仅记一次告警。"""
        prev = hist.get(key)
        if prev and prev[0] == divs:
            with self:
                rv3 = self._run_cmd(self.cmd.make(
                    "RemoveConveyor", conveyor_handle=conv["packed_handle"]
                ))
            row["removed"] = bool(rv3 & 0xFF)
            row["remove_error"] = getattr(self, "_last_cmd_error", "")
            hist.pop(key, None)
        else:
            hist[key] = (divs, done)
            row["stuck_strike"] = 1

    def _repair_conveyors(self, tag=None):
        """将全部在训队列指向本土首都部署省，并保守清理无部署点卡死的旧队列。"""
        c = self._c(tag)
        from commands import COMMANDS as _CMDS
        want_state = self._homeland_state_id(c.tag)
        want_prov = self.deployment_province(want_state, tag=c.tag)
        hist = getattr(self, "_stuck_hist", None)
        if hist is None:
            hist = self._stuck_hist = {}
        divs = int(self.divisions(c.tag).get("count") or 0)
        has_prio_cmd = "SetConveyorPriority" in _CMDS
        return [
            self._repair_single_conveyor(c, conv, want_state, want_prov, has_prio_cmd, divs, hist)
            for conv in self.conveyors(c.tag)
        ]

    def _compute_recruitment_limits(self, c, count, rifles, conv, out):
        """结合剧本陆军上限曲线与步枪装备护栏计算本次 (max_convs, lines, army_cap)。"""
        max_convs, lines = _base_recruitment_plan(count, rifles, len(conv))
        try:
            import playbooks as _pbk
            pb = _pbk.get_playbook(c.tag)
        except Exception:
            _pbk = None
            pb = {}
        army_cap = int(pb.get("army_cap") or 0)
        try:
            if _pbk is not None:
                yr = int(self.date().get("year") or 0)
                td = int(_pbk.get_target_divisions(c.tag, yr) or 0)
                if td > army_cap:
                    army_cap = td
                    out["army_cap_target"] = td
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('housekeep_sub.military._compute_recruitment_limits', _diag_e)
        per_div = float(pb.get("rifle_per_division") or 500)
        if army_cap and count >= army_cap:
            max_convs, lines = 0, 2
            out["army_cap"] = count
        if count >= 60 and rifles < count * per_div:
            max_convs = min(max_convs, max(1, len(conv)))
            out["equipment_guard"] = (
                "rifles %.0f < divs %d x %.0f -> no new conveyor" % (rifles, count, per_div)
            )
        return max_convs, lines, army_cap

    def _trim_all_conveyors(self, conv):
        """当陆军规模已触达上限时，拆除多余训练队列并返回执行回执。"""
        removed = []
        for extra in conv:
            try:
                with self:
                    rv = self._run_cmd(self.cmd.make(
                        "RemoveConveyor", conveyor_handle=extra["packed_handle"]
                    ))
                removed.append({
                    "conveyor": extra.get("ptr"),
                    "ok": bool(rv & 0xFF),
                    "error": getattr(self, "_last_cmd_error", ""),
                })
            except Exception as e:
                removed.append({"conveyor": extra.get("ptr"), "ok": False, "error": str(e)})
        return removed

    def _open_or_skip_conveyor(
        self, c, tag, count, manpower, rifles, conv, max_convs, lines, army_cap, out
    ):
        """按规模上限与缺枪保护决定新开步兵训练带或记录幂等跳过原因。"""
        under_cap = (count < army_cap) if army_cap else (count < 95)
        cur_total_lines = sum(max(1, int(cv.get("lines") or 1)) for cv in conv)
        out["planned_new_conveyor_lines"] = lines
        out["current_total_lines"] = cur_total_lines
        out["conveyors_summary"] = _summarize_conveyors(conv)
        over_deficit_cap = rifles < 1000 and cur_total_lines >= 2
        if under_cap and manpower > 100000 and len(conv) < max_convs and not over_deficit_cap:
            out["opened"] = self.train_divisions(lines=lines, tag=tag)
            try:
                out["conveyors_after"] = len(self.conveyors(c.tag))
            except Exception:
                out["conveyors_after"] = len(conv) + 1
            return
        out["conveyors_after"] = len(conv)
        out["skipped"] = (
            "count=%d manpower=%.0f rifles=%.0f conveyors=%d/%d "
            "planned_new_lines=%d current_total_lines=%d"
            % (count, manpower, rifles, len(conv), max_convs, lines, cur_total_lines)
        )

    def housekeep_recruitment(self, tag=None):
        """维护受控规模步兵训练队列、修复死队列并自动部署已满训师。"""
        c = self._c(tag)
        out = {"ok": True, "opened": None, "deploy": None}
        try:
            count = int(self.divisions(c.tag).get("count") or 0)
            manpower = float(c.manpower() or 0)
            stock = self._stockpile_counts(tag)
            rifles = sum(v for k, v in stock.items() if k and "infantry_equipment" in k.lower())
            conv = self.conveyors(c.tag)
            out.update(
                divisions=count, manpower=manpower, rifles=rifles,
                conveyors=len(conv), homeland_state=self._homeland_state_id(c.tag),
            )
            if conv:
                out["repaired"] = self._repair_conveyors(tag)
                conv = self.conveyors(c.tag)
                out["conveyors_after_repair"] = len(conv)
                out["removed"] = [r for r in out["repaired"] if r.get("removed")]

            max_convs, lines, army_cap = self._compute_recruitment_limits(
                c, count, rifles, conv, out
            )
            if max_convs == 0 and conv:
                out["trimmed"] = self._trim_all_conveyors(conv)
                conv = self.conveyors(c.tag)

            self._open_or_skip_conveyor(
                c, tag, count, manpower, rifles, conv, max_convs, lines, army_cap, out
            )
        except Exception as e:
            out.update(ok=False, error=str(e))
        try:
            out["deploy"] = self.deploy_ready_conveyors(tag, min_progress=0.995)
        except Exception as e:
            out["deploy"] = {"error": str(e)}
        return out

    def _try_merge_unassigned(self, unassigned, tag, created, dr):
        """优先把未编组师并入已有未满编（<24 师）且未受保护的集团军。"""
        if not hasattr(self, "add_divisions_to_army"):
            return False
        try:
            cur_groups = [
                g for g in (self.order_groups(tag).get("groups") or [])
                if not g.get("is_army_group") and 0 < int(g.get("divisions") or 0) < 24
            ]
            cur_groups.sort(
                key=lambda x: (0 if x.get("leader_ptr") else 1, -int(x.get("divisions") or 0))
            )
            for tgt in cur_groups:
                og_ptr = int(tgt["ptr"], 16)
                if self._is_protected_army_safe(dr, og_ptr, tag):
                    continue
                room = max(0, 24 - int(tgt.get("divisions") or 0))
                if room <= 0:
                    continue
                mr = self.add_divisions_to_army(og_ptr, divisions=unassigned[:room], tag=tag)
                created.append({"merged_into": tgt["ptr"], **mr})
                if mr.get("ok") and int(mr.get("added") or 0) > 0:
                    return True
                if mr.get("rejected"):
                    return False
        except Exception:
            return False
        return False

    def _is_protected_army_safe(self, dr, og_ptr, tag):
        """安全查询目标集团军是否受伞降/预留保护。"""
        try:
            return bool(dr.is_protected_army(self, og_ptr, tag)[0])
        except Exception:
            return False

    def _collect_unassigned_divisions(self, tag, dr):
        """跳过伞兵师，最多 4 轮将未编组师并入现有军或新建集团军。"""
        created = []
        para = [d for d in self.unassigned_divisions(tag) if dr.is_paradrop_division(self, d)[0]]
        if para:
            created.append({"ok": True, "skipped_paratroopers": len(para)})
        for _round in range(4):
            unassigned = [
                d for d in self.unassigned_divisions(tag)
                if not dr.is_paradrop_division(self, d)[0]
            ]
            if not unassigned:
                break
            if self._try_merge_unassigned(unassigned, tag, created, dr):
                continue
            before = {g["ptr"] for g in self.order_groups(tag)["groups"]}
            res = self.create_army(unassigned[:24], tag=tag)
            created.append(res)
            if not res.get("ok"):
                break
            for _ in range(12):
                if [g for g in self.order_groups(tag)["groups"] if g["ptr"] not in before]:
                    break
                self._settle(0.25)
        return created, len(para)

    def _assign_idle_commanders(self, tag):
        """为所有尚无将领的集团军依次任命可用军长（corps_commander）。"""
        groups = self.order_groups(tag)["groups"]
        gens = [
            g for g in self.available_generals(tag).get("generals", [])
            if g.get("rank") == "corps_commander"
        ]
        used = {g.get("leader_ptr") for g in groups if g.get("leader_ptr")}
        assigned = []
        for g in groups:
            if g.get("leader_ptr"):
                continue
            cand = next((x for x in gens if x.get("leader_ptr") not in used), None)
            if not cand:
                break
            try:
                cr = self.assign_commander(
                    int(g["ptr"], 16),
                    leader_ptr=int(cand["leader_ptr"], 16),
                    character_key=cand["key"],
                )
                ok = bool(cr.get("ok"))
                assigned.append({
                    "army": g["ptr"],
                    "commander": cand["key"],
                    "ok": ok,
                    "error": cr.get("error"),
                })
                if ok:
                    used.add(cand["leader_ptr"])
            except Exception as e:
                assigned.append({
                    "army": g["ptr"],
                    "commander": cand.get("key"),
                    "ok": False,
                    "error": str(e),
                })
        return assigned

    def _find_armies_without_front(self, tag, dr):
        """扫描非受保护非空集团军，返回 (是否存在符合条件的军, 尚无 type==2 前线订单的军列表或 None)。"""
        free_armies = []
        had_any_army = False
        try:
            import armyops_win as _aw_hk
            for g in (self.order_groups(tag).get("groups") or []):
                if g.get("is_army_group") or int(g.get("divisions") or 0) <= 0:
                    continue
                ogp = int(g["ptr"], 16)
                if self._is_protected_army_safe(dr, ogp, tag):
                    continue
                had_any_army = True
                ords = _aw_hk.orders(self, ogp) or []
                if not any(o.get("type") == 2 for o in ords):
                    free_armies.append(g["ptr"])
        except Exception:
            free_armies = None
        return had_any_army, free_armies

    def _pick_battleplan_enemy(self, tag, movemicro):
        """优先读取当前前线指令敌国；否则遍历交战国挑选陆地接壤省数最多的敌国。"""
        enemy = None
        for d in (movemicro._load_front_state().get("directives") or {}).values():
            enemy = (d or {}).get("enemy_tag")
            if enemy:
                return enemy, []
        ws = self.wartime_status()
        enemies_checked = [str(e).upper() for e in (ws.get("enemies") or ()) if e]
        best_border_n = 0
        probed_ok = 0
        try:
            import armyops_win as _aw_sel
            for ec in enemies_checked:
                try:
                    segs = _aw_sel.fronts_towards(self, ec, tag)
                    probed_ok += 1
                    bn = sum(len(s.get("border_provinces") or ()) for s in (segs or ()))
                except Exception:
                    continue
                if bn > best_border_n:
                    best_border_n = bn
                    enemy = ec
            if probed_ok == 0 and enemies_checked:
                enemy = enemies_checked[0]
        except Exception:
            enemy = enemies_checked[0] if enemies_checked else None
        return enemy, enemies_checked

    def _activate_missing_battleplans(self, tag, dr):
        """仅当存在尚无前线订单的非伞兵集团军时，为有直接陆地接壤的敌国激活战线。"""
        try:
            import movemicro
            had_any_army, free_armies = self._find_armies_without_front(tag, dr)
            if had_any_army and free_armies == []:
                return {"ok": True, "skipped": "all_armies_already_have_front_orders"}
            enemy, enemies_checked = self._pick_battleplan_enemy(tag, movemicro)
            if enemy:
                if free_armies:
                    return self.activate_army_battleplans(enemy, tag, armies=free_armies)
                return self.activate_army_battleplans(enemy, tag)
            if enemies_checked:
                return {
                    "ok": True,
                    "skipped": "no_land_border_with_any_enemy",
                    "enemies_checked": enemies_checked[:12],
                }
            return None
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def housekeep_divisions(self, tag=None):
        """编组未编组师（跳过伞兵）、补齐空缺将领，并为空闲集团军激活前线计划。"""
        import divreserve as _dr
        created, para_count = self._collect_unassigned_divisions(tag, _dr)
        assigned = self._assign_idle_commanders(tag)
        remaining = len([
            d for d in self.unassigned_divisions(tag)
            if not _dr.is_paradrop_division(self, d)[0]
        ])
        unled = [g["ptr"] for g in self.order_groups(tag)["groups"] if not g.get("leader_ptr")]
        warning = None
        if unled:
            warning = (
                "%d army(s) have no commander: no available corps commander was "
                "found (CCharacterManager may still be empty at campaign start)" % len(unled)
            )
        battle = self._activate_missing_battleplans(tag, _dr)
        bp_ok = True if not isinstance(battle, dict) else bool(battle.get("ok", True))
        step_ok = (remaining == 0) and bp_ok
        if not bp_ok:
            bp_warn = "battleplans failed (%s)" % (battle.get("error") or "see battleplans.armed")
            warning = (warning + "; " + bp_warn) if warning else bp_warn
        return {
            "ok": step_ok,
            "unassigned": len(self.unassigned_divisions(tag)) if remaining else 0,
            "remaining": remaining,
            "created": created,
            "assigned": assigned,
            "unled": unled,
            "warning": warning,
            "battleplans": battle,
            "exempt_paratroopers": para_count,
        }


__all__ = ["MilitaryHousekeepMixin"]
