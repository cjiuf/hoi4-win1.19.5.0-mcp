# -*- coding: utf-8 -*-
"""空军任务与附着、海军巡逻与和平期/低油节油保护子 Mixin。"""
from __future__ import annotations

import sys
import time as _time

_NAVAL_PREF_REGIONS = (
    "north_sea",
    "baltic_sea",
    "english_channel",
    "mediterranean",
    "atlantic_ocean",
)


def _is_reserve_fleet(fleet):
    """判定舰队是否属于预备舰队（mission==8），严禁触发转正改名。"""
    if fleet.get("is_reserve"):
        return True
    tfs = fleet.get("task_forces") or []
    return bool(tfs and int(tfs[0].get("mission") or 0) == 8)


def _is_reserve_tf(tf):
    """判定单个特遣舰队是否为预备编队。"""
    return bool(tf.get("is_reserve") or int(tf.get("mission") or 0) == 8)


def _eff_mission(tf):
    """读取特遣舰队有效任务（已排队任务 queued_mission 视作已受命）。"""
    return int(tf.get("effective_mission") or tf.get("mission") or tf.get("queued_mission") or 0)


def _tf_key(fleet_name, tf):
    """构造舰队与特遣舰队唯一复合键用于前后对比。"""
    h = tf.get("handle")
    return (fleet_name, tuple(h) if isinstance(h, (list, tuple)) else h)


def _decode_packed_handle(val):
    """将十六进制字符串或整数句柄统一转换为整型。"""
    if isinstance(val, str):
        return int(val or 0, 16)
    return val


class AirNavyHousekeepMixin:
    """空军与海军自动托管及燃油保护 Mixin。"""

    def _current_fuel(self, tag=None):
        """只读获取国家当前燃油量；无法读取时返回 None（不误触低油保护）。"""
        try:
            if hasattr(self, "_c"):
                co = self._c(tag)
            elif hasattr(self, "player"):
                co = self.player()
            else:
                co = None
            if co is None:
                return None
            fuel = getattr(co, "fuel", None)
            if fuel is None and hasattr(co, "summary"):
                fuel = (co.summary() or {}).get("fuel")
            return float(fuel) if fuel is not None else None
        except Exception:
            return None

    def _detect_war_status(self, tag=None):
        """可靠判定当前交战状态，返回 (war_known, at_war)。"""
        war_known = False
        at_war = False
        try:
            import combat as _cb
            if hasattr(_cb, "at_war"):
                is_patched = getattr(_cb.at_war, "__name__", "") != "at_war"
                if is_patched or getattr(self, "p", None) is not None:
                    at_war = bool(_cb.at_war(self, tag))
                    war_known = True
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('housekeep_sub.air_navy._detect_war_status', _diag_e)
        if not war_known or not at_war:
            try:
                if hasattr(self, "wars"):
                    w_fn = getattr(self, "wars")
                    if getattr(self, "p", None) is not None or not hasattr(w_fn, "__func__"):
                        w = w_fn(tag)
                        if isinstance(w, dict):
                            war_known = True
                            if w.get("enemies") or w.get("at_war"):
                                at_war = True
            except Exception as _diag_e:
                import diag as _diag; _diag.warn('housekeep_sub.air_navy._detect_war_status', _diag_e)
        return war_known, at_war

    def _read_peacetime_fuel_mode(self, tag=None):
        """读取 Standing Orders 当前阶段的 fuel.peacetime_mode（默认 conserve）。"""
        mode = "conserve"
        try:
            import autopilot_hooks as _aph
            _ap = _aph.get_autopilot_provider()
            st = _ap.get_active_state(self, tag=tag) if (_ap is not None and hasattr(_ap, "get_active_state")) else None
            if isinstance(st, dict) and st.get("active"):
                prof = st.get("profile") or {}
                cur_ph = st.get("current_phase")
                stages = prof.get("stages") or {}
                st_cfg = stages.get(cur_ph) if isinstance(stages, dict) and cur_ph in stages else prof
                fl = (st_cfg or {}).get("fuel") or {}
                if isinstance(fl, dict) and fl.get("peacetime_mode"):
                    mode = str(fl["peacetime_mode"]).strip().lower()
        except Exception:
            mode = "conserve"
        return mode

    def _peacetime_fuel_conserve(self, tag=None):
        """判断当前是否应遵守和平期节油策略（默认和平期不主动升空/出海烧油）。"""
        war_known, at_war = self._detect_war_status(tag)
        if not war_known:
            return False, "unknown"
        if at_war:
            return False, "at_war"
        mode = self._read_peacetime_fuel_mode(tag)
        return (mode != "normal"), mode

    def _check_fuel_critical(self, tag, note_tmpl):
        """若当前燃油处于枯竭阈值以下，返回跳过回执字典，否则返回 None。"""
        fuel = self._current_fuel(tag)
        try:
            import equipmeta as _em
            if _em.is_fuel_critical(fuel):
                return {
                    "ok": True,
                    "skipped_reason": "fuel_critical",
                    "fuel": round(float(fuel), 1),
                    "note": note_tmpl % (float(fuel), _em.FUEL_CRITICAL_THRESHOLD),
                }
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('housekeep_sub.air_navy._check_fuel_critical', _diag_e)
        return None

    def housekeep_air(self, tag=None, force=False):
        """为空军联队挂作战任务并附着陆军集团军；低油或和平节油期跳过升空任务。"""
        crit = self._check_fuel_critical(
            tag,
            "检测到当前燃油枯竭（%.1f <= %.0f），已跳过指派空军任务，避免重新触发 FUEL_ZERO",
        )
        if crit is not None:
            return crit
        conserve, pmode = (False, "forced") if force else self._peacetime_fuel_conserve(tag)
        out = {}
        if conserve:
            out["missions"] = {
                "ok": True,
                "skipped": True,
                "skipped_reason": "peacetime_fuel_conservation",
                "peacetime_mode": pmode,
                "note": (
                    "当前处于和平期（peacetime_mode=%s），已跳过升空作战任务以节约燃油；"
                    "仅执行 0 油耗空军附着陆军。" % pmode
                ),
            }
            out["skipped_reason"] = "peacetime_fuel_conservation"
        else:
            try:
                out["missions"] = self.set_air_missions(tag)
            except Exception as e:
                out["missions"] = {"ok": False, "error": str(e)}
        try:
            out["attach"] = self.attach_air_wings_to_armies(tag)
        except Exception as e:
            out["attach"] = {"ok": False, "error": str(e)}
        out["ok"] = bool(
            (out.get("missions") or {}).get("ok") or (out.get("attach") or {}).get("ok")
        )
        return out

    @staticmethod
    def _split_combat_fleets(fleets, out):
        """分离预备舰队与作战舰队，保持预备舰队完整用于接收新下水舰船。"""
        combat_fleets = []
        for f in fleets:
            if _is_reserve_fleet(f):
                out["reserve_fleets_skipped"].append({
                    "fleet": f.get("fleet_name"),
                    "handle": f.get("handle"),
                    "task_forces": len(f.get("task_forces") or []),
                    "why": "reserve fleet (mission==8); left intact to absorb newly built ships",
                })
                continue
            combat_fleets.append(f)
        return combat_fleets

    def _pick_naval_patrol_region(self, nw_mod, combat_fleets):
        """当存在无海域且含空闲作战 TF 的舰队时，挑选首个可用战略海域 ID。"""
        need_region = any(
            not (f.get("regions") or 0)
            and any((not _is_reserve_tf(tf)) and not _eff_mission(tf) for tf in (f.get("task_forces") or []))
            for f in combat_fleets
        )
        if not need_region:
            return None
        try:
            import navalregions as NR
            rows = NR.catalogue(nw_mod.valid_regions(self))
            by_key = {r.get("name_key"): r for r in rows if r.get("usable_now")}
            for k in _NAVAL_PREF_REGIONS:
                if k in by_key:
                    return int(by_key[k]["id"])
            usable = [r for r in rows if r.get("usable_now")]
            if usable:
                return int(usable[0]["id"])
        except Exception:
            return None
        return None

    def _assign_fleet_patrols(self, nw_mod, fleet, region_pick, tag, out):
        """为单支作战舰队补海域（如有空闲 TF 且尚无海域）并给空闲作战 TF 挂巡逻。"""
        tfs_combat = [tf for tf in (fleet.get("task_forces") or []) if not _is_reserve_tf(tf)]
        idle_tfs = [tf for tf in tfs_combat if not _eff_mission(tf)]
        row = {
            "fleet": fleet.get("fleet_name"),
            "regions": fleet.get("regions"),
            "task_forces": len(tfs_combat),
            "set": [],
        }
        if idle_tfs and not (fleet.get("regions") or 0) and region_pick:
            try:
                fh = _decode_packed_handle(fleet.get("packed_handle") or 0)
                ar = nw_mod.add_region(self, fh, region_pick, tag)
                if ar.get("ok"):
                    fleet["regions"] = ar.get("regions_after") or 1
                    out["regions_added"].append({"fleet": fleet.get("fleet_name"), "region": region_pick})
                    row["regions"] = fleet["regions"]
            except Exception as e:
                row["region_error"] = "%s: %s" % (type(e).__name__, e)
        for tf in idle_tfs:
            if not (fleet.get("regions") or 0):
                out["skipped"].append({
                    "fleet": fleet.get("fleet_name"),
                    "tf": tf.get("handle"),
                    "why": "fleet has no strategic region",
                })
                continue
            self._post_tf_patrol(nw_mod, tf, tag, row, out)
        out["fleets"].append(row)

    def _post_tf_patrol(self, nw_mod, tf, tag, row, out):
        """对单个空闲作战 TF 投递巡逻任务（mission=1）命令并记录回执。"""
        try:
            packed = _decode_packed_handle(tf.get("packed_handle") or 0)
            r = nw_mod.set_mission(self, packed or tf.get("handle"), 1, tag)
            row["set"].append({
                "tf": tf.get("handle"),
                "ok": r.get("ok"),
                "error": r.get("error"),
                "mission_after": r.get("mission_after"),
                "queued_mission_after": r.get("queued_mission_after"),
                "queued": r.get("queued"),
            })
            out["posted"] += 1
        except Exception as e:
            row["set"].append({
                "tf": tf.get("handle"),
                "ok": False,
                "error": "%s: %s" % (type(e).__name__, e),
            })

    def _reread_naval_delta(self, nw_mod, tag, fleets, before_map, out):
        """最多轮询 3 秒复读非预备作战舰队任务增量，回填真实受命数与仍空闲列表。"""
        try:
            deadline = _time.time() + 3.0
            while True:
                after_rows = [f for f in nw_mod.naval_fleets(self, tag) if not _is_reserve_fleet(f)]
                after_map = {
                    _tf_key(f.get("fleet_name"), tf): _eff_mission(tf)
                    for f in after_rows
                    for tf in (f.get("task_forces") or [])
                    if not _is_reserve_tf(tf)
                }
                armed_before = sum(1 for v in before_map.values() if v)
                armed_after = sum(1 for v in after_map.values() if v)
                idle_keys = [k for k, v in after_map.items() if not v]
                if not idle_keys or not out.get("posted") or _time.time() >= deadline:
                    break
                _time.sleep(0.5)
            out["fleets_count_before"] = len(fleets)
            out["fleets_count_after"] = len(nw_mod.naval_fleets(self, tag))
            out["task_forces_total"] = len(after_map)
            out["task_forces_armed"] = armed_after
            out["task_forces_armed_before"] = armed_before
            out["assigned"] = max(0, armed_after - armed_before)
            out["still_idle"] = [
                {"fleet": k[0], "tf": list(k[1]) if isinstance(k[1], tuple) else k[1]}
                for k in idle_keys
            ]
            for row in out["fleets"]:
                for s in row["set"]:
                    k = (row["fleet"], tuple(s["tf"]) if isinstance(s["tf"], (list, tuple)) else s["tf"])
                    if k in after_map:
                        s["mission_after"] = after_map[k]
        except Exception as e:
            out["reread_error"] = "%s: %s" % (type(e).__name__, e)

    def _build_navy_idle_note(self, still_idle):
        """根据游戏暂停状态生成仍有未受命作战 TF 时的提示文案。"""
        paused = False
        try:
            import session as _ss2
            paused = bool(_ss2.is_paused(self))
        except Exception:
            paused = False
        tail = (
            "the game is paused, so queued commands cannot run yet"
            if paused
            else "the commands are queued and the engine applies them on the next tick"
        )
        return "%d combat task force(s) still have no mission; %s" % (len(still_idle), tail)

    def housekeep_navy(self, tag=None, force=False):
        """为所有非预备空闲作战特遣舰队补海域并指派巡逻，遵守低油与和平期节油保护。"""
        out = {
            "ok": True,
            "fleets": [],
            "assigned": 0,
            "posted": 0,
            "skipped": [],
            "reserve_fleets_skipped": [],
            "regions_added": [],
            "still_idle": [],
        }
        crit = self._check_fuel_critical(
            tag,
            "检测到当前燃油枯竭（%.1f <= %.0f），已跳过为舰队补海区与挂巡逻，避免覆盖停船节油并重新触发 FUEL_ZERO",
        )
        if crit is not None:
            out.update(crit)
            return out
        conserve, pmode = (False, "forced") if force else self._peacetime_fuel_conserve(tag)
        if conserve:
            out.update({
                "ok": True,
                "skipped_reason": "peacetime_fuel_conservation",
                "peacetime_mode": pmode,
                "note": (
                    "当前处于和平期（peacetime_mode=%s），已跳过派舰队出海巡逻以节约燃油"
                    "（开战后或传 force=True 自动恢复）。" % pmode
                ),
            })
            return out
        if sys.platform != "win32":
            out["ok"] = False
            out["error"] = "navy housekeep is the Windows path"
            return out
        try:
            import navalops_win as NW
            fleets = NW.naval_fleets(self, tag)
        except Exception as e:
            out["ok"] = False
            out["error"] = "%s: %s" % (type(e).__name__, e)
            return out

        combat_fleets = self._split_combat_fleets(fleets, out)
        region_pick = self._pick_naval_patrol_region(NW, combat_fleets)
        before_map = {
            _tf_key(f.get("fleet_name"), tf): _eff_mission(tf)
            for f in combat_fleets
            for tf in (f.get("task_forces") or [])
            if not _is_reserve_tf(tf)
        }
        for f in combat_fleets:
            self._assign_fleet_patrols(NW, f, region_pick, tag, out)
        self._reread_naval_delta(NW, tag, fleets, before_map, out)
        if "task_forces_total" in out:
            out["ok"] = (not out.get("still_idle")) and (
                bool(out["task_forces_total"]) or not combat_fleets
            )
        else:
            out["ok"] = not out["skipped"]
        if out.get("still_idle"):
            out["note"] = self._build_navy_idle_note(out["still_idle"])
        return out


__all__ = ["AirNavyHousekeepMixin"]
