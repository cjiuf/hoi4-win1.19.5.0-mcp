# -*- coding: utf-8 -*-
"""战役计划订单树单步操作、执行开关、空单扫描与批量清零子 Mixin（拆分自 battleplan_orders.py）。"""
from __future__ import annotations

import sys


def _format_engine_offensive_result(g, armyops_win, orders_group, parent_order_id, e_info):
    """汇总 engine_offensive 路径产出的 type-1 进攻箭头并强校 assigned > 0。"""
    pid = int(parent_order_id)
    kids = [
        c
        for c in (e_info.get("children") or [])
        if c.get("root") == pid and c.get("type") == armyops_win.ORDER_TYPE_OFFENSIVE
    ]
    fed_kids = [c for c in kids if (c.get("assigned") or 0) > 0]
    root_assigned = armyops_win.assigned_of(g, orders_group, parent_order_id)
    out = {
        "ok": bool(fed_kids),
        "error": ""
        if fed_kids
        else (
            "offensive arrow was built by engine_execute but has assigned_divisions=0 "
            "(divisions will stay entrenched and NOT attack); use hoi4_plan_front or "
            "hoi4_attack_country instead"
        ),
        "method": "engine_execute",
        "target_provinces": (e_info or {}).get("target_provinces"),
        "children": [(c["id"], c["assigned"], c["executing"]) for c in kids],
        "children_fed": [c["id"] for c in fed_kids],
        "children_executing": [c["id"] for c in kids if c.get("executing") == 1],
        "root_assigned": root_assigned,
    }
    if (e_info or {}).get("auto_replaced_provinces"):
        out["auto_replaced_provinces"] = e_info["auto_replaced_provinces"]
    if not fed_kids:
        out["blocked_by"] = "zero_assigned_offensive_child"
    return out


def _format_queue_offensive_result(g, armyops_win, orders_group, parent_order_id, skipped):
    """汇总队列式 offensive_line 路径的 type-1 进攻箭头核验结果。"""
    pid = int(parent_order_id)
    kids = [
        c
        for c in armyops_win.order_children(g, orders_group)
        if c.get("root") == pid and c.get("type") == armyops_win.ORDER_TYPE_OFFENSIVE
    ]
    fed_kids = [c for c in kids if (c.get("assigned") or 0) > 0]
    return {
        "ok": bool(fed_kids),
        "error": "" if fed_kids else "queue offensive_line produced 0-assigned child",
        "blocked_by": None if fed_kids else "zero_assigned_offensive_child",
        "method": "queue",
        "children": [(c["id"], c["assigned"], c["executing"]) for c in kids],
        "children_fed": [c["id"] for c in fed_kids],
        "skipped": skipped,
    }


def _run_manual_offensive(
    g, armyops_win, orders_group, parent_order_id, provinces, e_err, err, skipped
):
    """执行显式允许的 manual_offensive 回退并核验产出箭头的挂师状态。"""
    joined_skip = "; ".join(x for x in (skipped, err) if x)
    m_ok, m_err, optr = armyops_win.manual_offensive(
        g, orders_group, parent_order_id, provinces
    )
    if not m_ok:
        return {
            "ok": False,
            "error": e_err or err or m_err,
            "method": "none",
            "skipped": joined_skip,
        }
    kids = [
        c
        for c in armyops_win.order_children(g, orders_group)
        if c["type"] == armyops_win.ORDER_TYPE_OFFENSIVE and c["ptr"] == optr
    ]
    oid = kids[0]["id"] if kids else None
    fed = bool(kids and (kids[0].get("assigned") or 0) > 0)
    return {
        "ok": fed,
        "error": ""
        if fed
        else (
            "manual_offensive created a decorative type-1 order with assigned_divisions=0 "
            "(engine does not attack on manual_offensive arrows); use hoi4_plan_front "
            "or hoi4_attack_country"
        ),
        "blocked_by": None if fed else "zero_assigned_offensive_child",
        "method": "manual_offensive",
        "order_ptr": optr,
        "order_id": oid,
        "children": [(c["id"], c["assigned"], c["executing"]) for c in kids],
        "children_fed": [c["id"] for c in kids if (c.get("assigned") or 0) > 0],
        "skipped": joined_skip,
    }


def _live_ids_lenient(g, armyops_win, og):
    """宽容模式实时读取某集团军现存根/子订单 ID 集合（单侧异常视为空集）。"""
    try:
        roots = armyops_win.orders(g, og) or []
    except Exception:
        roots = []
    try:
        kids = armyops_win.order_children(g, og) or []
    except Exception:
        kids = []
    return (
        {int(x.get("id") or -1) for x in roots},
        {int(x.get("id") or -1) for x in kids},
    )


def _live_ids_strict(g, armyops_win, og):
    """严格模式实时读取某集团军现存根/子订单 ID 集合（异常返回 `(None, None)`）。"""
    try:
        cur_roots = {int(x.get("id") or -1) for x in (armyops_win.orders(g, og) or [])}
        cur_kids = {int(x.get("id") or -1) for x in (armyops_win.order_children(g, og) or [])}
        return cur_roots, cur_kids
    except Exception:
        return None, None


def _reset_one_army_orders(g, armyops_win, og, deleted, errors):
    """按“先子单后根单”顺序删除单个集团军的全部战役计划订单。"""
    try:
        rows = armyops_win.orders(g, og)
        kids = armyops_win.order_children(g, og)
    except Exception as e:
        errors.append({"army": hex(og), "error": repr(e)})
        return
    for k in kids:
        if k.get("foreign_group"):
            continue
        kid_id = int(k["id"])
        cur_r, cur_k = _live_ids_lenient(g, armyops_win, og)
        if kid_id not in cur_k and kid_id not in cur_r:
            deleted.append(
                {"army": hex(og), "order": kid_id, "kind": "child", "already_removed": True}
            )
            continue
        # 走 PE 原生安全 armyops_win.delete_order(..., allow_child=True)
        try:
            r = armyops_win.delete_order(g, og, kid_id, allow_child=True)
        except Exception as e:
            r = {"ok": False, "error": repr(e)}
        entry = {"army": hex(og), "order": kid_id, "kind": "child"}
        if not r.get("ok"):
            entry["error"] = r.get("error")
        (deleted if r.get("ok") else errors).append(entry)
    for o in rows:
        oid = int(o["id"])
        cur_r, cur_k = _live_ids_lenient(g, armyops_win, og)
        if oid not in cur_r and oid not in cur_k:
            deleted.append(
                {
                    "army": hex(og),
                    "order": oid,
                    "kind": "root",
                    "type": o.get("type"),
                    "already_removed": True,
                }
            )
            continue
        r = g.delete_order(og, oid)
        entry = {"army": hex(og), "order": oid, "kind": "root", "type": o.get("type")}
        if not r.get("ok"):
            entry["error"] = r.get("error")
        (deleted if r.get("ok") else errors).append(entry)


def _purge_one_army_empty_orders(g, armyops_win, og, removed):
    """清扫单个集团军下的 0 师根订单与孤儿 0 师子订单，返回保留的有师根单数。"""
    try:
        rows = armyops_win.orders(g, og)
        kids = armyops_win.order_children(g, og)
    except Exception as e:
        removed.append({"army": hex(og), "error": repr(e)})
        return 0
    fed_roots = {o["id"] for o in rows if (o.get("assigned_divisions") or 0) > 0}
    # 有师前线根单下刚画出的 0 师 type-1 进攻箭头属合法待填充态，予以豁免
    empty_kids = [
        k["id"]
        for k in kids
        if not k.get("foreign_group")
        and (k.get("assigned") or 0) == 0
        and (k.get("root") not in fed_roots)
    ]
    empty_roots = [o["id"] for o in rows if (o.get("assigned_divisions") or 0) == 0]
    kept = len([o for o in rows if (o.get("assigned_divisions") or 0) > 0])
    empty_kid_set = set(empty_kids)
    # B7 根治：每步删除前实时回读现存订单，已被引擎级联移除的订单直接跳过不报假失败
    for oid in empty_kids + empty_roots:
        is_child = oid in empty_kid_set
        kind = "child" if is_child else "root"
        cur_roots, cur_kids = _live_ids_strict(g, armyops_win, og)
        if cur_roots is not None and oid not in cur_roots and oid not in cur_kids:
            removed.append(
                {
                    "army": hex(og),
                    "order": oid,
                    "kind": kind,
                    "ok": True,
                    "already_removed": True,
                    "error": "",
                }
            )
            continue
        r = g.delete_order(og, oid, allow_child=is_child)
        removed.append(
            {
                "army": hex(og),
                "order": oid,
                "kind": kind,
                "ok": r.get("ok"),
                "error": r.get("error"),
            }
        )
    return kept


class BattleplanOrderOpsMixin:
    """战役计划订单树单步操作、执行开关、空单扫描与批量清零子 Mixin。"""

    def orders_of(self, orders_group):
        """读取指定集团军的战役计划订单列表。"""
        import armyops_win

        return armyops_win.orders(self, orders_group)

    def execute_plan(self, orders_group, order_id=0, flag=1, executing=None):
        """开启或停止战役计划（支持单条 type-1 进攻箭头、单条 type-2 前线或全军转守）。"""
        eff_exec = bool(executing) if executing is not None else bool(int(flag))
        import armyops_win

        return armyops_win.set_plan_executing(
            self, orders_group, order_id=int(order_id or 0), executing=eff_exec
        )

    def offensive_line(
        self,
        orders_group,
        parent_order_id,
        provinces=None,
        divisions=None,
        enemy_tag=None,
        depth=1,
        allow_manual_fallback=False,
        enabled=True,
    ):
        """在指定前线根订单下绘制或关停 type-1 进攻箭头，并严格核验挂师数 > 0。"""
        if sys.platform != "win32":
            raise NotImplementedError("offensive_line is Windows-only for now")
        import armyops_win

        if enabled is False:
            res_off = armyops_win.set_plan_executing(
                self, orders_group, order_id=int(parent_order_id), executing=False
            )
            res_off["method"] = "disable_offensive"
            return res_off
        e_ok, e_err, e_info = armyops_win.engine_offensive(
            self,
            orders_group,
            parent_order_id,
            provinces,
            divisions,
            enemy_tag=enemy_tag,
            depth=depth,
        )
        if e_ok:
            return _format_engine_offensive_result(
                self, armyops_win, orders_group, parent_order_id, e_info
            )
        skipped = "engine_execute: %s" % e_err
        if "front-context layer empty" in (e_err or ""):
            return {
                "ok": False,
                "error": e_err,
                "method": "none",
                "skipped": skipped,
                "hint": (
                    "draw the front via the UI on this group, or "
                    "use hoi4_plan_front / hoi4_attack_country"
                ),
            }
        ok, err, _cmd = armyops_win.offensive_line(
            self, orders_group, parent_order_id, provinces, divisions
        )
        if ok:
            return _format_queue_offensive_result(
                self, armyops_win, orders_group, parent_order_id, skipped
            )
        if not allow_manual_fallback:
            return {
                "ok": False,
                "error": e_err or err or "engine_execute produced no offensive arrow",
                "blocked_by": "engine_offensive_failed",
                "method": "none",
                "skipped": "; ".join(x for x in (skipped, err) if x),
                "hint": (
                    "pass ENEMY target provinces (or enemy_tag='HOL') rather than own border "
                    "provinces; or use hoi4_plan_front(enemy_tag=..., armies=[...]) / "
                    "hoi4_attack_country(target_tag=...) to drive real attacks"
                ),
            }
        return _run_manual_offensive(
            self, armyops_win, orders_group, parent_order_id, provinces, e_err, err, skipped
        )

    def delete_order(self, orders_group, order_id, allow_child=False, tag=None):
        """安全删除集团军下的指定战役计划订单（支持名称解析及子命令清理回读）。"""
        if isinstance(orders_group, str) and hasattr(self, "_resolve_orders_group"):
            og_i, og_err, og_cands = self._resolve_orders_group(orders_group, tag=tag)
            if not og_i:
                out_e = {"ok": False, "blocked_by": "invalid_orders_group", "error": og_err}
                if og_cands:
                    out_e["available_order_groups"] = og_cands[:20]
                return out_e
            orders_group = og_i
        import armyops_win as _A

        return _A.delete_order(self, orders_group, order_id, allow_child=allow_child)

    def empty_order_scan(self, tag=None):
        """只读扫描所有 0 师战役计划订单（含孤儿 0 师子命令），防止解暂停触发空数组崩溃。"""
        if sys.platform != "win32":
            return []
        import armyops as _ao
        import armyops_win as A

        c = self._c(tag)
        out = []
        for og in [
            x for x in _ao.orders_groups(self, c) if not self.p.u8(x + A.OG_IS_GROUP)
        ]:
            try:
                rows = A.orders(self, og)
                kids = A.order_children(self, og)
            except Exception:
                continue
            fed = {o["id"] for o in rows if (o.get("assigned_divisions") or 0) > 0}
            for k in kids:
                if k.get("foreign_group"):
                    continue
                if (k.get("assigned") or 0) == 0 and (k.get("root") not in fed):
                    out.append(
                        {
                            "army": hex(og),
                            "order": k["id"],
                            "type": k.get("type"),
                            "kind": "child",
                        }
                    )
            for o in rows:
                if (o.get("assigned_divisions") or 0) == 0:
                    out.append(
                        {
                            "army": hex(og),
                            "order": o["id"],
                            "type": o.get("type"),
                            "kind": "root",
                        }
                    )
        return out

    def reset_battleplans(self, tag=None):
        """清空本国全部集团军的战役计划订单树（先子单后根单），消除读档残余悬空计划。"""
        if sys.platform != "win32":
            return {"ok": False, "error": "reset_battleplans is Windows-only"}
        import armyops as _ao
        import armyops_win as A

        c = self._c(tag)
        ogs = [
            og for og in _ao.orders_groups(self, c) if not self.p.u8(og + A.OG_IS_GROUP)
        ]
        deleted, errors = [], []
        for og in ogs:
            _reset_one_army_orders(self, A, og, deleted, errors)
        left = []
        try:
            left = self.empty_order_scan(tag)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('domains._bpo_orders.reset_battleplans', _diag_e)
        all_ok = (not errors) and (not left)
        return {
            "ok": all_ok,
            "armies": len(ogs),
            "deleted_count": len(deleted),
            "failed_count": len(errors),
            "deleted": deleted,
            "errors": errors,
            "orders_left": left,
            "note": (
                "every battle-plan order is gone; draw a fresh plan with "
                "hoi4_army_battleplans before any war"
                if all_ok
                else "reset_battleplans incomplete: %d error(s), %d order(s) left "
                "(check `errors` and `orders_left` before unpausing)"
                % (len(errors), len(left))
            ),
        }

    def purge_empty_orders(self, tag=None):
        """仅删除所有 0 师根订单与孤儿 0 师进攻子命令，保留健康有师订单。"""
        if sys.platform != "win32":
            return {"ok": False, "error": "purge_empty_orders is Windows-only"}
        import armyops as _ao
        import armyops_win as A

        c = self._c(tag)
        ogs = [
            og for og in _ao.orders_groups(self, c) if not self.p.u8(og + A.OG_IS_GROUP)
        ]
        removed, kept = [], 0
        for og in ogs:
            kept += _purge_one_army_empty_orders(self, A, og, removed)
        deleted_cnt = sum(1 for r in removed if r.get("ok") is True)
        failed_cnt = len(removed) - deleted_cnt
        try:
            left = self.empty_order_scan(tag) or []
        except Exception:
            left = []
        return {
            "ok": (failed_cnt == 0 and not left),
            "armies": len(ogs),
            "kept_orders": kept,
            "removed_count": deleted_cnt,
            "attempted_count": len(removed),
            "failed_count": failed_cnt,
            "removed": removed,
            "orders_left": left,
            "note": (
                "0-division orders crash the engine at hoi4.exe+0xB2E62E; "
                "this list should be empty before any war"
            ),
        }
