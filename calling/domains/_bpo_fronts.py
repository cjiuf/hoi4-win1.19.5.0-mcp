# -*- coding: utf-8 -*-
"""战线变动快照、边境战线枚举、画前线与师分派子 Mixin（拆分自 battleplan_orders.py）。"""
from __future__ import annotations

import json
import os
import sys
import time

import session_state as _SS

from . import _shared


def _read_front_snapshot_ctx(g):
    """安全读取当前日期、进程 PID、玩家 TAG 与世界指针，供前线快照对比。"""
    try:
        now_date = g.date_raw()
    except Exception:
        now_date = None
    try:
        pid = g.p.pid
    except Exception:
        pid = None
    try:
        cur_tag = g.player_tag()
    except Exception:
        cur_tag = None
    _, (cur_world, _) = _SS.session_key(g)
    return now_date, pid, cur_tag, cur_world


def _load_front_baseline(cache, reset):
    """按需从磁盘读取上次保存的战线控制权基线。"""
    if not os.path.exists(cache) or reset:
        return None
    try:
        with open(cache) as fh:
            return json.load(fh)
    except Exception:
        return None


def _is_stale_cross_save(prev, control, now_date, age_s):
    """判定同 PID 跨读档且日期恰好重合的陈旧基线（避免报出上局领土幽灵变动）。"""
    if age_s <= 1800.0 or now_date is None or prev.get("date") is None:
        return False
    if abs(int(now_date) - int(prev["date"])) >= 60 * 24:
        return False
    po0 = prev.get("control") or {}
    raw_diff = sum(1 for k, v in control.items() if po0.get(str(k)) != v)
    return raw_diff >= 120


def _check_baseline_reset(prev, control, pid, cur_world, cur_tag, now_date):
    """校验旧基线是否已失效，返回 `(reset_reason, reset_detail)`。"""
    if not prev:
        return None, None
    prev_ts = prev.get("ts")
    age_s = (time.time() - float(prev_ts)) if prev_ts is not None else 0.0
    reason = None
    if prev.get("schema") != 2 or prev.get("pid") is None or prev.get("date") is None:
        reason = "legacy_baseline"
    elif pid is not None and str(prev.get("pid")) != str(pid):
        reason = "pid_changed"
    elif cur_world and prev.get("world_ptr") and int(prev["world_ptr"]) != int(cur_world):
        reason = "save_epoch_changed"
    elif (
        cur_tag
        and prev.get("player_tag")
        and str(prev.get("player_tag")).upper() != str(cur_tag).upper()
    ):
        reason = "player_tag_changed"
    elif now_date is not None and prev.get("date") is not None and now_date < prev["date"]:
        reason = "date_went_backwards"
    elif _is_stale_cross_save(prev, control, now_date, age_s):
        reason = "stale_cross_save_baseline"
    if not reason:
        return None, None
    detail = {
        "reason": reason,
        "prev_pid": prev.get("pid"),
        "pid": pid,
        "prev_world_ptr": prev.get("world_ptr"),
        "world_ptr": cur_world,
        "prev_date": prev.get("date"),
        "date": now_date,
        "prev_tag": prev.get("player_tag"),
        "player_tag": cur_tag,
        "prev_ts": prev.get("ts"),
    }
    return reason, detail


def _diff_and_save_snapshot(cache, prev, now, et):
    """对比新旧省份控制权快照、落盘新基线并按敌方 TAG 过滤变动列表。"""
    changed = []
    if prev and prev.get("control"):
        po = prev["control"]
        for k, v in now["control"].items():
            old = po.get(k)
            if old != v:
                changed.append({"province": int(k), "from": old, "to": v})
    try:
        _SS.ensure_parent(cache)
        with open(cache, "w") as fh:
            json.dump(now, fh)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._bpo_fronts._diff_and_save_snapshot', _diag_e)
    if et:
        changed = [c for c in changed if et in ((c.get("from") or ""), (c.get("to") or ""))]
    return changed


def _assign_backend(g, orders_group):
    """按运行平台选择订单读取与师分派后端（Windows 走 armyops_win）。"""
    if sys.platform == "win32":
        import armyops_win as _aw

        return (
            _aw.orders(g, orders_group),
            _aw.assign_to_order,
            lambda: _aw.orders(g, orders_group),
        )
    import armyops as _ao

    return (
        _ao.orders_of(g, orders_group),
        _ao.assign_to_order,
        lambda: _ao.orders_of(g, orders_group),
    )


def _select_target_orders(g, orders, enemy_tag, order_ids):
    """按指定 order_ids 或敌方边境分段筛选目标前线订单，返回 `(orders, weights, note)`。"""
    if order_ids:
        want_ids = {int(x) for x in order_ids}
        selected = [o for o in orders if o["id"] in want_ids]
        return selected, [1] * len(selected), None
    if enemy_tag:
        import armyops

        want = {
            (tuple(s["front_handle"]), s["section"]): len(s["border_provinces"])
            for s in armyops.fronts_towards(g, enemy_tag)
        }
        matched = [o for o in orders if (tuple(o["root_front"]), o["root_section"]) in want]
        if matched:
            weights = [want[(tuple(o["root_front"]), o["root_section"])] for o in matched]
            return matched, weights, None
        note = (
            "front handle filter matched nothing; used all %d order(s) of this army"
            % len(orders)
        )
        return orders, [1] * len(orders), note
    return orders, [1] * len(orders), None


def _split_division_shares(divs, weights, mode):
    """按分配策略（proportional / even / all）将师列表切分到各目标订单。"""
    if mode == "all":
        return [divs] * len(weights)
    if mode == "even":
        weights = [1] * len(weights)
    n = len(divs)
    tot = sum(weights) or 1
    counts, used = [], 0
    for i, w in enumerate(weights):
        k = n - used if i == len(weights) - 1 else max(1, round(n * w / tot))
        k = min(k, n - used - (len(weights) - 1 - i))
        counts.append(max(0, k))
        used += counts[-1]
    shares, at = [], 0
    for k in counts:
        shares.append(divs[at:at + k])
        at += k
    return shares


def _pick_surviving_order(rows, want_id, want_root):
    """画线后引擎可能重编号或重分段，按 ID -> root_front -> 任意 type-2 回寻存活订单。"""
    for x in rows:
        if x["id"] == want_id:
            return x
    if want_root:
        for x in rows:
            if x.get("type") == 2 and tuple(x.get("root_front") or ()) == want_root:
                return x
    for x in rows:
        if x.get("type") == 2:
            return x
    return None


def _assign_one_order(g, orders_group, order_row, share, assign_fn, orders_now_fn):
    """对单条前线订单执行最多两次分师尝试并回读核验已挂师数。"""
    want_root = tuple(int(x) for x in (order_row.get("root_front") or ()))
    before = after = None
    err = ""
    tries = 0
    for tries in range(1, 3):
        tgt = _pick_surviving_order(orders_now_fn(), order_row["id"], want_root)
        if tgt is None:
            err = "the order disappeared and this army has no front order left to assign to"
            g._settle(0.8)
            continue
        if before is None:
            before = tgt.get("assigned_divisions")
        ok, cerr = assign_fn(g, orders_group, tgt["id"], share)
        g._settle(0.6 if tries == 1 else 1.4)
        fresh = _pick_surviving_order(orders_now_fn(), tgt["id"], want_root)
        after = (fresh or {}).get("assigned_divisions")
        if ok and (after or 0) > 0:
            err = ""
            break
        err = cerr or (
            "the command was accepted but the order still holds %s divisions" % (after,)
        )
    row = {
        "order_id": order_row["id"],
        "divisions": len(share),
        "tries": tries,
        "ok": not err,
        "error": err,
        "assigned_before": before,
        "assigned_after": after,
    }
    if err:
        row["hint"] = (
            "hoi4_army_battleplans now auto-assigns and deletes an order it cannot fill; "
            "or hoi4_delete_order + redraw. A front order with 0 divisions can crash the "
            "engine (AGENTS.md rule 8)"
        )
    return row


class BattleplanFrontsMixin:
    """战线变动快照、边境战线枚举、画前线与师分派子 Mixin。"""

    @staticmethod
    def reset_front_snapshot():
        """删除磁盘上的 front_snapshot.json 基线（供换档/读档/换进程时调用，杜绝跨局串味）。"""
        cache = _shared.FRONT_SNAPSHOT_PATH
        try:
            if os.path.exists(cache):
                os.remove(cache)
                return True
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('domains._bpo_fronts.reset_front_snapshot', _diag_e)
        return False

    def front_changes(self, enemy_tag=None, reset=False):
        """基于实时省份控制权（非归属权）对比两次调用之间的实际战线推进变动。"""
        import mapdata

        control = mapdata.province_controller_map(self)
        cache = _shared.FRONT_SNAPSHOT_PATH
        now_date, pid, cur_tag, cur_world = _read_front_snapshot_ctx(self)
        et = enemy_tag.upper() if enemy_tag else None
        prev = _load_front_baseline(cache, reset)
        reset_reason, reset_detail = _check_baseline_reset(
            prev, control, pid, cur_world, cur_tag, now_date
        )
        if reset_reason:
            prev = None
        now = {
            "schema": 2,
            "ts": time.time(),
            "pid": pid,
            "world_ptr": cur_world,
            "date": now_date,
            "player_tag": cur_tag,
            "enemy_tag": et,
            "control": {str(k): v for k, v in control.items()},
        }
        changed = _diff_and_save_snapshot(cache, prev, now, et)
        return {
            "changed_count": len(changed),
            "changed": changed[:300],
            "provinces_seen": len(control),
            "first_run": prev is None,
            "reset_reason": reset_reason,
            "reset_detail": reset_detail,
            "pid": pid,
            "date": now_date,
            "age_seconds": round(time.time() - prev["ts"], 1) if prev else None,
        }

    def border_fronts(self, enemy_tag, tag=None):
        """枚举面朝目标国家的边境战线分段，供绘制前线使用。"""
        import armyops_win

        segs = armyops_win.fronts_towards(self, enemy_tag, tag)
        return [
            {
                "front_ptr": hex(s["front"]),
                "front_handle": s["front_handle"],
                "section": s["section"],
                "border_provinces": s["border_provinces"],
            }
            for s in segs
        ]

    def draw_front_line(
        self,
        orders_group,
        enemy_tag=None,
        front_ptr=None,
        section=None,
        frm=0,
        to=100000,
        assign="proportional",
    ):
        """为集团军绘制前线订单；传入 enemy_tag 时覆盖整条对敌边境。"""
        # PE 1.19.5.0 通过 COrderNewRootCommand 直接同步入队挂师
        import armyops_win

        divs = armyops_win.divisions_of(self, orders_group)
        if front_ptr is not None:
            fp = int(front_ptr, 16) if isinstance(front_ptr, str) else int(front_ptr)
            ok, err, _cmd = armyops_win.draw_front_line(
                self, orders_group, fp, section, frm, to, divisions=divs
            )
            return {"ok": ok, "error": err, "divisions": len(divs)}
        if not enemy_tag:
            return {"ok": False, "error": "enemy_tag or front_ptr is required"}
        seen, res, new_ids = set(), [], []
        for s in armyops_win.fronts_towards(self, enemy_tag):
            fk = tuple(s["front_handle"])
            if fk in seen:
                continue
            seen.add(fk)
            before = {o["id"] for o in armyops_win.orders(self, orders_group)}
            ok, err, _cmd = armyops_win.draw_front_line(
                self, orders_group, s["front"], s["section"], frm, to, divisions=divs
            )
            fresh = [
                o["id"]
                for o in armyops_win.orders(self, orders_group)
                if o["id"] not in before and o["id"] not in new_ids
            ]
            if ok and not fresh:
                ok = False
                err = "the command posted but no order appeared"
            new_ids += fresh
            res.append(
                {
                    "front": s["front_handle"],
                    "section": s["section"],
                    "ok": ok,
                    "error": err,
                    "weight": len(s["border_provinces"]),
                    "new_orders": fresh,
                }
            )
        return {
            "ok": all(r["ok"] for r in res) if res else True,
            "segments": res,
            "new_order_ids": new_ids,
            "divisions": len(divs),
        }

    def assign_divisions_to_front(
        self,
        orders_group,
        enemy_tag=None,
        mode="proportional",
        divisions=None,
        order_ids=None,
    ):
        """按指定策略（proportional / even / all / none）将集团军的师分配到前线订单。"""
        import armyops

        self._assign_note = None
        if mode == "none":
            return {"ok": True, "note": "divisions left unassigned"}
        raw_orders, assign_fn, orders_now_fn = _assign_backend(self, orders_group)
        orders, weights, note = _select_target_orders(self, raw_orders, enemy_tag, order_ids)
        self._assign_note = note
        if not orders:
            return {"ok": False, "error": "no front order to assign to"}
        divs = list(divisions) if divisions else armyops.group_divisions(self, orders_group)
        if not divs:
            return {"ok": False, "error": "the army has no divisions"}
        shares = _split_division_shares(divs, weights, mode)
        out = [
            _assign_one_order(self, orders_group, o, share, assign_fn, orders_now_fn)
            for o, share in zip(orders, shares)
            if share
        ]
        res = {"ok": all(x["ok"] for x in out), "mode": mode, "orders": out}
        saved_note = getattr(self, "_assign_note", None)
        if saved_note:
            res["note"] = saved_note
            self._assign_note = None
        return res
