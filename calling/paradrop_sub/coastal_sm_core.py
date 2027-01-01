# -*- coding: utf-8 -*-
"""P3.1 海狮联合突击状态机核心操作（arm / disarm / status / poll）。"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from session_state import make_facade_hook as _mk_facade_hook
psm_hook = _mk_facade_hook(("paradrop_sm", "calling.paradrop_sm"))
from paradrop_sub.coastal_checks import evaluate_coastal_readiness
from paradrop_sub.paradrop_checks import (
    _infer_region_for_province,
    _pick_source_province,
)
from paradrop_sub.state_io import (
    DEFAULT_MIN_AIR_SUPERIORITY,
    DEFAULT_MIN_NAVAL_SUPREMACY,
    DEFAULT_MIN_TRANSPORT_PLANES,
    _coastal_path,
    _format_orders_group,
    _load_state,
    _save_state,
    _tag_of,
)


def _validate_coastal_arm_inputs(
    naval_orders_group: Any,
    naval_source_province: int,
    naval_target_province: int,
    target_enemy: str,
) -> Tuple[Optional[Tuple[str, int, int, str]], Optional[Dict[str, Any]]]:
    """校验海狮联合突击核心必填参数（目标敌国、起止省份与登陆集团军）。"""
    enemy_u = str(target_enemy or "").strip().upper()
    if not enemy_u:
        return None, {"ok": False, "error": "target_enemy is required"}
    try:
        src_p = int(naval_source_province)
        tgt_p = int(naval_target_province)
    except Exception:
        return None, {"ok": False, "error": "naval_source_province and naval_target_province must be integers"}
    if src_p <= 0 or tgt_p <= 0 or src_p == tgt_p:
        return None, {
            "ok": False,
            "error": "invalid naval_source_province/naval_target_province (%d -> %d)" % (src_p, tgt_p),
        }
    nav_og_str = _format_orders_group(naval_orders_group)
    if not nav_og_str:
        return None, {"ok": False, "error": "naval_orders_group is required"}
    return (enemy_u, src_p, tgt_p, nav_og_str), None


def _resolve_joint_paradrop_params(
    g: Any,
    me: str,
    paradrop_orders_group: Any,
    paradrop_source_province: Optional[int],
    paradrop_target_province: Optional[int],
    air_region: Optional[int],
) -> Tuple[Optional[str], Optional[int], Optional[int], Optional[int]]:
    """解析可选空降协同参数（伞兵集团军、起飞省、目标省与目标空域）。"""
    if not (paradrop_orders_group and paradrop_target_province):
        return None, None, None, None
    para_og_str = _format_orders_group(paradrop_orders_group)
    para_tgt_p = int(paradrop_target_province)
    if paradrop_source_province is not None:
        para_src_p = int(paradrop_source_province)
    else:
        picked = psm_hook("_pick_source_province", _pick_source_province)(g, me, para_tgt_p)
        para_src_p = picked["source_province"] if picked else 0
    infer_fn = psm_hook("_infer_region_for_province", _infer_region_for_province)
    eff_air_reg = int(air_region) if air_region is not None else infer_fn(para_tgt_p)
    return para_og_str, para_src_p, para_tgt_p, eff_air_reg


def _infer_target_sea_regions(sea_regions: Optional[Iterable[int]], tgt_p: int) -> List[int]:
    """规范化目标海域列表；未指定时自动推断邻接目标滩头的所有海域 ID。"""
    regs = [int(r) for r in (sea_regions or ()) if int(r) > 0]
    if regs:
        return regs
    try:
        import front_topology as _ft
        import mapdata
        _, ptype = mapdata.load_definitions()
        adj = mapdata.build_adjacency()
        sr = (_ft.load_strategic_regions() or {}).get("prov_to_region") or {}
        sea_nbs = [int(nb) for nb in (adj.get(tgt_p) or ()) if ptype.get(int(nb)) == "sea"]
        return sorted({int(sr[s]) for s in sea_nbs if s in sr})
    except Exception:
        return []


def _lock_coastal_army_roles(
    g: Any,
    nav_og_str: str,
    para_og_str: Optional[str],
    me: str,
    out: Dict[str, Any],
) -> None:
    """隔离参与海狮突击的登陆军与伞兵军，避免填线与自动编组误抽。"""
    locks: Dict[str, Any] = {}
    try:
        import divreserve as _dr
        locks["naval"] = _dr.set_army_role(g, nav_og_str, "manual", tag=me)
        if para_og_str:
            locks["paradrop"] = _dr.set_army_role(g, para_og_str, "manual", tag=me)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('paradrop_sub.coastal_sm_core._lock_coastal_army_roles', _diag_e)
    if locks:
        out["army_role_locks"] = locks


def arm_coastal_assault(
    g: Any,
    *,
    naval_orders_group: Any,
    naval_source_province: int,
    naval_target_province: int,
    target_enemy: str,
    naval_order_id: int = 0,
    sea_regions: Optional[Iterable[int]] = None,
    min_naval_supremacy: float = DEFAULT_MIN_NAVAL_SUPREMACY,
    paradrop_orders_group: Any = None,
    paradrop_source_province: Optional[int] = None,
    paradrop_target_province: Optional[int] = None,
    air_region: Optional[int] = None,
    min_air_superiority: float = DEFAULT_MIN_AIR_SUPERIORITY,
    min_transport_planes: int = DEFAULT_MIN_TRANSPORT_PLANES,
    tag: Optional[str] = None,
    dry_run: bool = False,
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """授权筹备海狮联合突击（两栖登陆 + 可选空降协同），进入 `ARMED` 等待 `turnloop` 窗触发。"""
    me = psm_hook("_tag_of", _tag_of)(g, tag)
    validated, err = _validate_coastal_arm_inputs(
        naval_orders_group, naval_source_province, naval_target_province, target_enemy
    )
    if err is not None:
        return err
    enemy_u, src_p, tgt_p, nav_og_str = validated

    para_og_str, para_src_p, para_tgt_p, eff_air_reg = _resolve_joint_paradrop_params(
        g, me, paradrop_orders_group, paradrop_source_province, paradrop_target_province, air_region
    )
    regs = _infer_target_sea_regions(sea_regions, tgt_p)

    task = {
        "tag": me,
        "naval_orders_group": nav_og_str,
        "naval_source_province": src_p,
        "naval_target_province": tgt_p,
        "naval_order_id": max(0, int(naval_order_id or 0)),
        "target_enemy": enemy_u,
        "sea_regions": regs,
        "min_naval_supremacy": max(0.0, min(1.0, float(min_naval_supremacy))),
        "paradrop_orders_group": para_og_str,
        "paradrop_source_province": para_src_p,
        "paradrop_target_province": para_tgt_p,
        "air_region": eff_air_reg,
        "min_air_superiority": max(0.50, min(1.0, float(min_air_superiority))),
        "min_transport_planes": max(1, int(min_transport_planes)),
        "status": "ARMED",
        "armed_at": round(time.time(), 2),
        "last_checked_at": None,
        "triggered_at": None,
        "trigger_result": None,
    }

    eval_fn = psm_hook("evaluate_coastal_readiness", evaluate_coastal_readiness)
    readiness = eval_fn(g, task)
    p = psm_hook("_coastal_path", _coastal_path)(state_path)
    out: Dict[str, Any] = {
        "ok": True,
        "status": "DRY_RUN" if dry_run else "ARMED",
        "dry_run": bool(dry_run),
        "task": task,
        "readiness": readiness,
        "stored_at": p,
    }
    if dry_run:
        return out

    _lock_coastal_army_roles(g, nav_og_str, para_og_str, me, out)
    st = psm_hook("_load_state", _load_state)(p)
    st["tasks"][me] = task
    psm_hook("_save_state", _save_state)(st, p)
    return out


def disarm_coastal_assault(
    g: Any = None,
    *,
    tag: Optional[str] = None,
    reason: str = "manual_disarm",
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """取消待命海狮联合突击任务。"""
    me = psm_hook("_tag_of", _tag_of)(g, tag)
    p = psm_hook("_coastal_path", _coastal_path)(state_path)
    st = psm_hook("_load_state", _load_state)(p)
    prev = st["tasks"].get(me)
    if not prev:
        return {"ok": True, "tag": me, "status": "IDLE", "note": "no coastal assault task"}
    prev["status"] = "DISARMED"
    prev["disarm_reason"] = str(reason or "manual_disarm")
    prev["disarmed_at"] = round(time.time(), 2)
    psm_hook("_save_state", _save_state)(st, p)
    return {"ok": True, "tag": me, "status": "DISARMED", "task": prev}


def coastal_assault_status(
    g: Any = None,
    *,
    tag: Optional[str] = None,
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """纯只读查询海狮联合突击状态机当前任务与实时就绪度。"""
    me = psm_hook("_tag_of", _tag_of)(g, tag)
    p = psm_hook("_coastal_path", _coastal_path)(state_path)
    st = psm_hook("_load_state", _load_state)(p)
    task = st["tasks"].get(me)
    if not task:
        return {"ok": True, "tag": me, "status": "IDLE", "task": None, "readiness": None}
    eval_fn = psm_hook("evaluate_coastal_readiness", evaluate_coastal_readiness)
    readiness = eval_fn(g, task) if (g is not None and task.get("status") == "ARMED") else None
    return {
        "ok": True,
        "tag": me,
        "status": task.get("status", "IDLE"),
        "task": dict(task),
        "readiness": readiness,
        "stored_at": p,
    }


def _build_coastal_dry_run_response(
    me: str,
    task: Dict[str, Any],
    readiness: Dict[str, Any],
) -> Dict[str, Any]:
    """构造海狮联合突击在 dry_run 演练模式下的就绪返回体。"""
    para_suffix = (
        " + paradrop %s" % task["paradrop_target_province"]
        if task.get("paradrop_orders_group")
        else ""
    )
    return {
        "active": True,
        "status": "READY_DRY_RUN",
        "ready": True,
        "triggered": False,
        "should_wake": True,
        "force_pause": True,
        "dry_run": True,
        "wake_reason": (
            "coastal_assault_ready (dry_run): %s naval %s (%s -> %s)%s"
            % (
                me,
                task["naval_orders_group"],
                task["naval_source_province"],
                task["naval_target_province"],
                para_suffix,
            )
        ),
        "checks": readiness["checks"],
    }


def _trigger_naval_invasion_cmd(g: Any, me: str, task: Dict[str, Any]) -> Dict[str, Any]:
    """同帧触发两栖登陆（优先复用预先规划的 naval_order_id，兼容旧版无 order_id 签名）。"""
    pre_order_id = max(0, int(task.get("naval_order_id") or 0))
    base_kw = {
        "source_province": task["naval_source_province"],
        "target_province": task["naval_target_province"],
        "confirm": True,
        "dry_run": False,
        "tag": me,
    }
    try:
        if pre_order_id > 0:
            try:
                return g.naval_invasion(task["naval_orders_group"], order_id=pre_order_id, **base_kw)
            except TypeError:
                return g.naval_invasion(task["naval_orders_group"], **base_kw)
        return g.naval_invasion(task["naval_orders_group"], **base_kw)
    except Exception as exc:
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}


def _trigger_joint_paradrop_cmd(g: Any, me: str, task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """若启用空降协同，则同帧触发原生空降命令。"""
    if not (task.get("paradrop_orders_group") and task.get("paradrop_target_province")):
        return None
    try:
        return g.paradrop(
            task["paradrop_orders_group"],
            source_province=task.get("paradrop_source_province"),
            target_province=task["paradrop_target_province"],
            confirm=True,
            dry_run=False,
            tag=me,
        )
    except Exception as exc:
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}


def _format_coastal_wake_reason(
    me: str,
    task: Dict[str, Any],
    ok: bool,
    nav_ok: bool,
    para_ok: bool,
    para_res: Optional[Dict[str, Any]],
) -> str:
    """格式化海狮联合突击触发成功或失败时的停表唤醒摘要文本。"""
    if ok:
        joint_txt = (
            " + joint paradrop -> %s" % task["paradrop_target_province"]
            if para_res is not None
            else ""
        )
        return (
            "coastal_assault_triggered: %s launched naval invasion %s (%s -> %s vs %s)%s; paused for model takeover"
            % (
                me,
                task["naval_orders_group"],
                task["naval_source_province"],
                task["naval_target_province"],
                task["target_enemy"],
                joint_txt,
            )
        )
    return (
        "coastal_assault_failed: %s naval_ok=%s para_ok=%s (%s -> %s vs %s); paused for model review"
        % (
            me,
            nav_ok,
            para_ok,
            task["naval_source_province"],
            task["naval_target_province"],
            task["target_enemy"],
        )
    )


def _execute_coastal_trigger(
    g: Any,
    me: str,
    task: Dict[str, Any],
    readiness: Dict[str, Any],
    now_ts: float,
    st: Dict[str, Any],
    path: str,
) -> Dict[str, Any]:
    """同帧执行两栖登陆与可选空降协同、落盘最终状态并构造强制停表返回体。"""
    nav_res = _trigger_naval_invasion_cmd(g, me, task)
    para_res = _trigger_joint_paradrop_cmd(g, me, task)
    nav_ok = bool(isinstance(nav_res, dict) and nav_res.get("ok"))
    para_ok = True if para_res is None else bool(isinstance(para_res, dict) and para_res.get("ok"))
    ok = bool(nav_ok and para_ok)

    task["status"] = "TRIGGERED" if ok else "FAILED"
    task["triggered_at"] = now_ts
    task["trigger_result"] = {"naval": nav_res, "paradrop": para_res}
    psm_hook("_save_state", _save_state)(st, path)

    wake_reason = _format_coastal_wake_reason(me, task, ok, nav_ok, para_ok, para_res)
    return {
        "active": True,
        "status": task["status"],
        "ready": True,
        "triggered": ok,
        "should_wake": True,
        "force_pause": True,
        "wake_reason": wake_reason,
        "result": task["trigger_result"],
        "checks": readiness["checks"],
        "task": dict(task),
    }


def poll_coastal_assault(
    g: Any,
    *,
    tag: Optional[str] = None,
    cur_enemies: Optional[Iterable[str]] = None,
    dry_run: bool = False,
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """供 `turnloop.TurnLoop.wait()` 每轮调用的海狮联合突击轻扫入口。"""
    p = psm_hook("_coastal_path", _coastal_path)(state_path)
    if not os.path.exists(p):
        return {"active": False, "should_wake": False, "force_pause": False}
    me = psm_hook("_tag_of", _tag_of)(g, tag)
    st = psm_hook("_load_state", _load_state)(p)
    task = st["tasks"].get(me)
    if not isinstance(task, dict) or task.get("status") != "ARMED":
        return {"active": False, "should_wake": False, "force_pause": False}

    eval_fn = psm_hook("evaluate_coastal_readiness", evaluate_coastal_readiness)
    readiness = eval_fn(g, task, cur_enemies=cur_enemies)
    now_ts = round(time.time(), 2)
    task["last_checked_at"] = now_ts
    task["last_missing"] = list(readiness.get("missing") or ())

    if not readiness.get("ready"):
        psm_hook("_save_state", _save_state)(st, p)
        return {
            "active": True,
            "status": "ARMED",
            "ready": False,
            "triggered": False,
            "should_wake": False,
            "force_pause": False,
            "missing": readiness["missing"],
            "checks": readiness["checks"],
        }

    if dry_run:
        return _build_coastal_dry_run_response(me, task, readiness)
    return _execute_coastal_trigger(g, me, task, readiness, now_ts, st, p)
