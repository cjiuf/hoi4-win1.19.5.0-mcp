# -*- coding: utf-8 -*-
"""P2.2 空降突袭状态机核心操作（arm / disarm / status / poll）。"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, Iterable, Optional, Tuple

from session_state import make_facade_hook as _mk_facade_hook
psm_hook = _mk_facade_hook(("paradrop_sm", "calling.paradrop_sm"))
from paradrop_sub.paradrop_checks import (
    _count_transport_planes_at,
    _infer_region_for_province,
    _pick_source_province,
    evaluate_readiness,
)
from paradrop_sub.state_io import (
    DEFAULT_MIN_AIR_SUPERIORITY,
    DEFAULT_MIN_TRANSPORT_PLANES,
    _format_orders_group,
    _load_state,
    _path,
    _save_state,
    _tag_of,
)


def _resolve_paradrop_source(
    g: Any,
    me: str,
    tgt_p: int,
    source_province: Optional[int],
) -> Tuple[int, Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """解析或自动挑选空降起飞机场省，并拦截缺失与起止同省错误。"""
    picked_src = None
    if source_province is None:
        pick_fn = psm_hook("_pick_source_province", _pick_source_province)
        picked_src = pick_fn(g, me, tgt_p)
        src_p = picked_src["source_province"] if picked_src else 0
    else:
        src_p = int(source_province)
    if src_p <= 0:
        return 0, None, {
            "ok": False,
            "blocked_by": "no_source_airbase",
            "error": "未指定 source_province 且未能从可用机场中解析到起飞省",
        }
    if src_p == tgt_p:
        return 0, None, {"ok": False, "blocked_by": "same_province", "error": "起飞省与目标省不能相同"}
    return src_p, picked_src, None


def _validate_paradrop_arm_inputs(
    g: Any,
    me: str,
    orders_group: Any,
    target_province: int,
    target_enemy: str,
    source_province: Optional[int],
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """校验空降突袭授权入参并解析起飞省、目标省与集团军标识。"""
    enemy_u = str(target_enemy or "").strip().upper()
    if not enemy_u:
        return None, {"ok": False, "error": "target_enemy is required"}
    try:
        tgt_p = int(target_province)
    except Exception:
        return None, {"ok": False, "error": "invalid target_province: %r" % (target_province,)}
    if tgt_p <= 0:
        return None, {"ok": False, "error": "target_province must be > 0"}
    og_str = _format_orders_group(orders_group)
    if not og_str:
        return None, {"ok": False, "error": "orders_group is required"}
    src_p, picked_src, err = _resolve_paradrop_source(g, me, tgt_p, source_province)
    if err is not None:
        return None, err
    return {
        "enemy_u": enemy_u,
        "tgt_p": tgt_p,
        "og_str": og_str,
        "src_p": src_p,
        "picked_src": picked_src,
    }, None


def _lock_paradrop_army_role(g: Any, og_str: str, me: str, out: Dict[str, Any]) -> None:
    """隔离伞兵集团军为 manual，避免填线与自动编组误抽。"""
    try:
        import divreserve as _dr
        out["army_role_lock"] = _dr.set_army_role(g, og_str, "manual", tag=me)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('paradrop_sub.paradrop_sm_core._lock_paradrop_army_role', _diag_e)


def _maybe_transfer_transport_planes(
    g: Any,
    me: str,
    src_p: int,
    readiness: Dict[str, Any],
    out: Dict[str, Any],
) -> None:
    """若运输机不足且启用自动转场，尝试将空闲运输机转场至起飞州。"""
    if readiness["checks"]["transport_ok"]:
        return
    try:
        count_tr = psm_hook("_count_transport_planes_at", _count_transport_planes_at)
        tr_info = count_tr(g, me, src_p)
        tgt_sid = tr_info.get("state_id")
        if tgt_sid is None:
            import mapdata
            _, p2st = mapdata.load_state_provinces()
            tgt_sid = p2st.get(src_p)
        if tgt_sid is not None and hasattr(g, "air_transfer"):
            out["transport_transfer"] = g.air_transfer(
                target_state=int(tgt_sid), wing_type="transport_plane", tag=me
            )
    except Exception as exc:
        out["transport_transfer"] = {"ok": False, "error": str(exc)}


def arm_paradrop_assault(
    g: Any,
    orders_group: Any,
    target_province: int,
    target_enemy: str,
    *,
    source_province: Optional[int] = None,
    air_region: Optional[int] = None,
    min_air_superiority: float = DEFAULT_MIN_AIR_SUPERIORITY,
    min_transport_planes: int = DEFAULT_MIN_TRANSPORT_PLANES,
    auto_transfer_transport: bool = False,
    tag: Optional[str] = None,
    dry_run: bool = False,
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """授权筹备空降突袭任务，进入 `ARMED` 状态等待 `turnloop` 窗触发。"""
    me = psm_hook("_tag_of", _tag_of)(g, tag)
    parsed, err = _validate_paradrop_arm_inputs(
        g, me, orders_group, target_province, target_enemy, source_province
    )
    if err is not None:
        return err

    infer_fn = psm_hook("_infer_region_for_province", _infer_region_for_province)
    reg_id = int(air_region) if air_region is not None else infer_fn(parsed["tgt_p"])
    task = {
        "tag": me,
        "orders_group": parsed["og_str"],
        "source_province": parsed["src_p"],
        "target_province": parsed["tgt_p"],
        "target_enemy": parsed["enemy_u"],
        "air_region": reg_id,
        "min_air_superiority": max(0.50, min(1.0, float(min_air_superiority))),
        "min_transport_planes": max(1, int(min_transport_planes)),
        "auto_transfer_transport": bool(auto_transfer_transport),
        "status": "ARMED",
        "armed_at": round(time.time(), 2),
        "last_checked_at": None,
        "triggered_at": None,
        "trigger_result": None,
    }

    eval_fn = psm_hook("evaluate_readiness", evaluate_readiness)
    readiness = eval_fn(g, task)
    out: Dict[str, Any] = {
        "ok": True,
        "status": "DRY_RUN" if dry_run else "ARMED",
        "dry_run": bool(dry_run),
        "task": task,
        "readiness": readiness,
        "picked_source": parsed["picked_src"],
        "stored_at": psm_hook("_path", _path)(state_path),
    }
    if dry_run:
        return out

    _lock_paradrop_army_role(g, parsed["og_str"], me, out)
    if auto_transfer_transport:
        _maybe_transfer_transport_planes(g, me, parsed["src_p"], readiness, out)

    load_fn = psm_hook("_load_state", _load_state)
    save_fn = psm_hook("_save_state", _save_state)
    st = load_fn(state_path)
    st["tasks"][me] = task
    save_fn(st, state_path)
    return out


def disarm_paradrop_assault(
    g: Any = None,
    *,
    tag: Optional[str] = None,
    reason: str = "manual_disarm",
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """取消待命空降突袭任务。"""
    me = psm_hook("_tag_of", _tag_of)(g, tag)
    st = psm_hook("_load_state", _load_state)(state_path)
    prev = st["tasks"].get(me)
    if not prev:
        return {"ok": True, "tag": me, "status": "IDLE", "note": "no paradrop assault task"}
    prev["status"] = "DISARMED"
    prev["disarm_reason"] = str(reason or "manual_disarm")
    prev["disarmed_at"] = round(time.time(), 2)
    psm_hook("_save_state", _save_state)(st, state_path)
    return {"ok": True, "tag": me, "status": "DISARMED", "task": prev}


def paradrop_assault_status(
    g: Any = None,
    *,
    tag: Optional[str] = None,
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """纯只读查询空降突袭状态机当前任务与实时就绪度。"""
    me = psm_hook("_tag_of", _tag_of)(g, tag)
    st = psm_hook("_load_state", _load_state)(state_path)
    task = st["tasks"].get(me)
    if not task:
        return {"ok": True, "tag": me, "status": "IDLE", "task": None, "readiness": None}
    eval_fn = psm_hook("evaluate_readiness", evaluate_readiness)
    readiness = eval_fn(g, task) if (g is not None and task.get("status") == "ARMED") else None
    return {
        "ok": True,
        "tag": me,
        "status": task.get("status", "IDLE"),
        "task": dict(task),
        "readiness": readiness,
        "stored_at": psm_hook("_path", _path)(state_path),
    }


def _build_paradrop_dry_run_response(
    me: str,
    task: Dict[str, Any],
    readiness: Dict[str, Any],
) -> Dict[str, Any]:
    """构造空降条件已齐但处于 dry_run 演练模式时的唤醒返回体。"""
    return {
        "active": True,
        "status": "READY_DRY_RUN",
        "ready": True,
        "triggered": False,
        "should_wake": True,
        "force_pause": True,
        "dry_run": True,
        "wake_reason": (
            "paradrop_assault_ready (dry_run): %s %s -> prov %s (air_sup=%s)"
            % (
                me,
                task["orders_group"],
                task["target_province"],
                readiness["checks"].get("air_superiority"),
            )
        ),
        "checks": readiness["checks"],
    }


def _execute_paradrop_trigger(
    g: Any,
    me: str,
    task: Dict[str, Any],
    readiness: Dict[str, Any],
    now_ts: float,
    st: Dict[str, Any],
    path: str,
) -> Dict[str, Any]:
    """同帧执行原生空降命令、落盘最终状态并构造强制停表返回体。"""
    try:
        drop_res = g.paradrop(
            task["orders_group"],
            source_province=task["source_province"],
            target_province=task["target_province"],
            confirm=True,
            dry_run=False,
            tag=me,
        )
    except Exception as exc:
        drop_res = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}

    ok = bool(isinstance(drop_res, dict) and drop_res.get("ok"))
    task["status"] = "TRIGGERED" if ok else "FAILED"
    task["triggered_at"] = now_ts
    task["trigger_result"] = drop_res
    psm_hook("_save_state", _save_state)(st, path)

    if ok:
        wake_reason = (
            "paradrop_assault_triggered: %s dropped %s (%s -> prov %s vs %s); paused for model takeover"
            % (me, task["orders_group"], task["source_province"], task["target_province"], task["target_enemy"])
        )
    else:
        err_msg = drop_res.get("error") if isinstance(drop_res, dict) else drop_res
        wake_reason = (
            "paradrop_assault_failed: %s %s (%s -> prov %s vs %s): %s; paused for model review"
            % (me, task["orders_group"], task["source_province"], task["target_province"], task["target_enemy"], err_msg)
        )

    return {
        "active": True,
        "status": task["status"],
        "ready": True,
        "triggered": ok,
        "should_wake": True,
        "force_pause": True,
        "wake_reason": wake_reason,
        "result": drop_res,
        "checks": readiness["checks"],
        "task": dict(task),
    }


def poll_paradrop_assault(
    g: Any,
    *,
    tag: Optional[str] = None,
    cur_enemies: Optional[Iterable[str]] = None,
    dry_run: bool = False,
    state_path: Optional[str] = None,
) -> Dict[str, Any]:
    """供 `turnloop.TurnLoop.wait()` 每轮调用的空降突袭轻扫入口。"""
    p = psm_hook("_path", _path)(state_path)
    if not os.path.exists(p):
        return {"active": False, "should_wake": False, "force_pause": False}
    me = psm_hook("_tag_of", _tag_of)(g, tag)
    st = psm_hook("_load_state", _load_state)(p)
    task = st["tasks"].get(me)
    if not isinstance(task, dict) or task.get("status") != "ARMED":
        return {"active": False, "should_wake": False, "force_pause": False}

    eval_fn = psm_hook("evaluate_readiness", evaluate_readiness)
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
        return _build_paradrop_dry_run_response(me, task, readiness)
    return _execute_paradrop_trigger(g, me, task, readiness, now_ts, st, p)
