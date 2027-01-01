# -*- coding: utf-8 -*-
"""科研与建造队列托管子 Mixin。

负责工业时间线建筑选型、合成炼油厂配额控制、州基建优先级排序、科研槽填充，
以及带满槽短 TTL 缓存的批量建造入队逻辑。
"""
from __future__ import annotations

import time as _t

from .state import (
    _BLDG_STATE_CAP,
    _DEFAULT_SLOT_BUILDINGS,
    _MAX_OWNED_SYNTH_REFINERY_WAR,
    _MAX_QUEUED_SYNTH_REFINERY,
    _REJECTED_STATE_CACHE,
    _REJECTED_STATE_TTL_S,
)


def _can_queue_in_state(
    sid, rejected_states, needs_slot, avail_slots, bldg_cap, avail_bldg_cap
):
    """检查目标州当前是否仍满足槽位与单州建筑上限要求。"""
    if sid in rejected_states:
        return False
    if needs_slot:
        rem = avail_slots.get(sid)
        if rem is not None and rem <= 0:
            return False
    if bldg_cap is not None:
        rem_c = avail_bldg_cap.get(sid)
        if rem_c is not None and rem_c <= 0:
            return False
    return True


def _queue_total_levels(queue_rows):
    """按合并后的 levels 累加统计建造队列总座数。"""
    return sum(max(1, int(row.get("levels") or 1)) for row in queue_rows)


class ConstructionHousekeepMixin:
    """建造与科研托管 Mixin。"""

    def _construction_target(self, tag=None):
        """默认建造队列目标总座数。"""
        return 6

    def _owned_synth_count(self, tag=None):
        """统计国内已建成的合成炼油厂总数。"""
        total = 0
        try:
            for s in self.states(tag):
                d = self.state_detail(s["id"], tag)
                total += int((d.get("buildings") or {}).get("synthetic_refinery") or 0)
        except Exception:
            return 0
        return total

    def _is_at_war_safe(self):
        """安全读取当前是否处于交战状态，异常时回退 False。"""
        try:
            import combat
            return bool(combat.at_war(self))
        except Exception:
            return False

    def _read_fuel_and_rubber(self, tag=None):
        """只读获取橡胶净平衡与玩家当前燃油量。"""
        res = {}
        try:
            res = self.resources(tag) or {}
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('housekeep_sub.construction._read_fuel_and_rubber', _diag_e)
        fuel_days = None
        try:
            fuel_days = float(self.player().summary().get("fuel") or 0)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('housekeep_sub.construction._read_fuel_and_rubber', _diag_e)
        return res.get("rubber", 0), fuel_days

    def _pick_building(self, tag=None, queued_synth=0):
        """按工业时间线与资源缺口选择本次主建建筑类型。

        1937.06 前和平期优先民工；1937.06 后或开战后主建军工，并在缺橡胶/低燃油时
        插入有限座数合成炼油厂（队列上限 2 座，战时全国已有 >=4 座时切回军工）。
        """
        d = self.date()
        at_war = self._is_at_war_safe()
        late = (d["year"], d["month"]) >= (1937, 6) or at_war
        if not late:
            return "industrial_complex"
        if int(queued_synth or 0) >= _MAX_QUEUED_SYNTH_REFINERY:
            return "arms_factory"
        rubber, fuel_days = self._read_fuel_and_rubber(tag)
        want_synth = rubber < 0 or (fuel_days is not None and fuel_days < 500)
        if want_synth and at_war and self._owned_synth_count(tag) >= _MAX_OWNED_SYNTH_REFINERY_WAR:
            want_synth = False
        if want_synth and self._can_build_synth_refinery(tag):
            return "synthetic_refinery"
        return "arms_factory"

    def _can_build_synth_refinery(self, tag=None):
        """仅当已研发合成石油科技且至少存在一个未满额的州时返回 True。"""
        try:
            res = {t.lower() for t in (self.researched(tag) or [])}
        except Exception:
            res = set()
        if not any("synth_oil" in t for t in res):
            return False
        try:
            for s in self.states(tag):
                d = self.state_detail(s["id"], tag)
                b = d.get("buildings") or {}
                if int(b.get("synthetic_refinery") or 0) < 2:
                    return True
        except Exception:
            return False
        return False

    def _state_priority(self, tag=None):
        """按基础设施从高到低对本国州排序并缓存结果。"""
        states_list = self.states(tag)
        try:
            key = (self.p.pid, self._c(tag).tag, len(states_list))
        except Exception:
            key = None
        if key is not None and getattr(self, "_hk_state_key", None) == key:
            return list(self._hk_state_rank)
        rank = []
        for s in states_list:
            try:
                d = self.state_detail(s["id"], tag)
                infra = int((d.get("buildings") or {}).get("infrastructure") or 0)
            except Exception:
                infra = 0
            rank.append((-infra, s["id"]))
        rank.sort()
        out = [sid for _, sid in rank]
        self._hk_state_key = key
        self._hk_state_rank = out
        return out

    def housekeep_research(self, tag=None, techs=None):
        """自动填满所有空闲科研槽。"""
        return self.fill_all_research_slots(techs or [], tag)

    def _plan_construction_batches(self, tag, target, q_now):
        """结合已有队列与炼油厂配额上限生成混合建造批次计划。"""
        before = _queue_total_levels(q_now)
        queued_synth_now = sum(
            max(1, int(row.get("levels") or 1))
            for row in q_now
            if row.get("building") == "synthetic_refinery"
        )
        custom_picker = False
        try:
            primary = self._pick_building(tag, queued_synth=queued_synth_now)
        except TypeError:
            primary = self._pick_building(tag)
            custom_picker = True

        need_total = max(0, target - before)
        if primary == "synthetic_refinery" and not custom_picker:
            synth_quota = max(0, min(need_total, _MAX_QUEUED_SYNTH_REFINERY - queued_synth_now))
            batches = []
            if synth_quota > 0:
                batches.append(("synthetic_refinery", synth_quota))
            if need_total - synth_quota > 0:
                batches.append(("arms_factory", need_total - synth_quota))
        else:
            batches = [(primary, need_total)] if need_total > 0 else []
        return before, primary, batches

    def _load_slot_buildings(self):
        """加载占用州建筑槽的建筑类型集合，失败或无游戏目录时回退内置清单。"""
        try:
            import statemeta as _sm
            return _sm._load_slot_buildings() or set(_DEFAULT_SLOT_BUILDINGS)
        except Exception:
            return set(_DEFAULT_SLOT_BUILDINGS)

    def _index_queued_construction(self, q_now, slot_buildings):
        """按州与 (建筑, 州) 统计当前建造队列已占用座数。"""
        queued_by_state = {}
        queued_same = {}
        for row in q_now:
            sid_q = row.get("state")
            b_q = row.get("building")
            lv_q = max(1, int(row.get("levels") or 1))
            if sid_q is None:
                continue
            if b_q in slot_buildings:
                queued_by_state[sid_q] = queued_by_state.get(sid_q, 0) + lv_q
            if b_q:
                queued_same[(b_q, sid_q)] = queued_same.get((b_q, sid_q), 0) + lv_q
        return queued_by_state, queued_same

    def _prefetch_state_meta(self, prio, tag):
        """预读各州可用空槽与现有建筑映射供多批次复用。"""
        state_meta = {}
        for sid in prio:
            try:
                sd = self.state_detail(sid, tag)
                state_meta[sid] = (sd.get("slots_free"), sd.get("buildings") or {})
            except Exception:
                state_meta[sid] = (None, {})
        return state_meta

    def _compute_batch_availability(
        self, prio, bldg, state_meta, needs_slot, bldg_cap,
        queued_by_state, queued_same, rejected_states, skipped_full,
    ):
        """计算当前批次各州剩余槽位与建筑等级余量，并登记已满州。"""
        avail_slots = {}
        avail_bldg_cap = {}
        for sid in prio:
            sf, bmap = state_meta.get(sid, (None, {}))
            full_here = sid in rejected_states
            if needs_slot:
                rem = None if sf is None else max(0, int(sf) - queued_by_state.get(sid, 0))
                avail_slots[sid] = rem
                if rem is not None and rem <= 0:
                    full_here = True
            if bldg_cap is not None:
                cur_lv = int(bmap.get(bldg) or 0)
                rem_c = max(0, int(bldg_cap) - cur_lv - queued_same.get((bldg, sid), 0))
                avail_bldg_cap[sid] = rem_c
                if rem_c <= 0:
                    full_here = True
            if full_here and sid not in skipped_full:
                skipped_full.append(sid)
        return avail_slots, avail_bldg_cap

    def _queue_one_construction_pass(
        self, ctx, bldg, batch_need, batch_added,
        needs_slot, bldg_cap, avail_slots, avail_bldg_cap, rejected_states,
    ):
        """执行单轮按优先级遍历州并尝试下发建造命令。"""
        pass_added = 0
        for sid in ctx["prio"]:
            if batch_added >= batch_need or ctx["q_len"] >= ctx["target"]:
                break
            if not _can_queue_in_state(
                sid, rejected_states, needs_slot, avail_slots, bldg_cap, avail_bldg_cap
            ):
                continue
            try:
                res = self.add_construction(sid, bldg)
            except Exception as e:
                ctx["errors"].append({"state": sid, "building": bldg, "error": str(e)})
                rejected_states.add(sid)
                continue
            if res.get("ok"):
                ctx["added"].append({"state": sid, "building": bldg})
                pass_added += 1
                batch_added += 1
                ctx["q_len"] += 1
                self._record_queued_success(
                    ctx, sid, bldg, needs_slot, bldg_cap, avail_slots, avail_bldg_cap
                )
            else:
                rejected_states.add(sid)
                if sid not in ctx["skipped_full"]:
                    ctx["skipped_full"].append(sid)
                if res.get("error"):
                    ctx["errors"].append({"state": sid, "building": bldg, "error": res["error"]})
        return pass_added, batch_added

    @staticmethod
    def _record_queued_success(
        ctx, sid, bldg, needs_slot, bldg_cap, avail_slots, avail_bldg_cap
    ):
        """更新单次建造入队成功后的本地槽位与配额计数。"""
        if needs_slot:
            qbs = ctx["queued_by_state"]
            qbs[sid] = qbs.get(sid, 0) + 1
            if avail_slots.get(sid) is not None:
                avail_slots[sid] = max(0, avail_slots[sid] - 1)
        qs = ctx["queued_same"]
        qs[(bldg, sid)] = qs.get((bldg, sid), 0) + 1
        if bldg_cap is not None and avail_bldg_cap.get(sid) is not None:
            avail_bldg_cap[sid] = max(0, avail_bldg_cap[sid] - 1)

    def _run_construction_batch(self, ctx, bldg, batch_need):
        """针对单一建筑批次读取满槽缓存、计算余量并最多循环 3 轮入队。"""
        needs_slot = bldg in ctx["slot_buildings"]
        bldg_cap = _BLDG_STATE_CAP.get(bldg)
        cache_k = (ctx["pid_key"], ctx["tag_key"], bldg, len(ctx["prio"]))
        cached_ent = _REJECTED_STATE_CACHE.get(cache_k)
        if cached_ent and (ctx["now_ts"] - cached_ent[0]) < _REJECTED_STATE_TTL_S:
            rejected_states = set(cached_ent[1])
        else:
            rejected_states = set()

        avail_slots, avail_bldg_cap = self._compute_batch_availability(
            ctx["prio"], bldg, ctx["state_meta"], needs_slot, bldg_cap,
            ctx["queued_by_state"], ctx["queued_same"], rejected_states, ctx["skipped_full"],
        )

        batch_added = 0
        for _pass in range(3):
            if batch_added >= batch_need or ctx["q_len"] >= ctx["target"]:
                break
            pass_added, batch_added = self._queue_one_construction_pass(
                ctx, bldg, batch_need, batch_added,
                needs_slot, bldg_cap, avail_slots, avail_bldg_cap, rejected_states,
            )
            if pass_added == 0:
                break
        if rejected_states:
            _REJECTED_STATE_CACHE[cache_k] = (ctx["now_ts"], set(rejected_states))

    def housekeep_construction(self, tag=None, target=None):
        """按工业时间线与槽位/上限约束自动补齐建造队列至目标座数。"""
        target = int(target or self._construction_target(tag))
        q_now = self.construction_queue(tag) or []
        before, primary_building, plan_batches = self._plan_construction_batches(tag, target, q_now)
        slot_buildings = self._load_slot_buildings()
        queued_by_state, queued_same = self._index_queued_construction(q_now, slot_buildings)
        prio = self._state_priority(tag)
        state_meta = self._prefetch_state_meta(prio, tag)

        pid_key = getattr(getattr(self, "p", None), "pid", None)
        try:
            tag_key = self._c(tag).tag
        except Exception:
            tag_key = str(tag or "player")

        ctx = {
            "target": target,
            "q_len": before,
            "prio": prio,
            "state_meta": state_meta,
            "slot_buildings": slot_buildings,
            "queued_by_state": queued_by_state,
            "queued_same": queued_same,
            "pid_key": pid_key,
            "tag_key": tag_key,
            "now_ts": _t.time(),
            "added": [],
            "errors": [],
            "skipped_full": [],
        }
        for bldg, batch_need in plan_batches:
            if batch_need <= 0 or ctx["q_len"] >= target:
                continue
            self._run_construction_batch(ctx, bldg, batch_need)

        q_after = self.construction_queue(tag) or []
        after = _queue_total_levels(q_after)
        return {
            "ok": after >= target,
            "before": before,
            "after": after,
            "after_lines": len(q_after),
            "target": target,
            "building": primary_building,
            "plan_batches": [{"building": b, "quota": q} for b, q in plan_batches],
            "added": ctx["added"],
            "skipped_full_states": ctx["skipped_full"][:12],
            "errors": ctx["errors"][:12],
        }


__all__ = ["ConstructionHousekeepMixin"]
