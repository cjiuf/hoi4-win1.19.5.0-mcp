# -*- coding: utf-8 -*-
"""战区紧急调度、部队解散、国策跳过与焦土政策 L1 独立组合服务。

全部 5 项能力经 PE 1.19.5.0 静态反汇编逐字节实证，并统一复用 L0
`engine_abi.command.dispatch_command` 与 `engine_abi/spec/abi_spec.json`：
  1. `strategic_redeploy`  —— `CStrategicRedeploymentCommand`（内嵌 `CUnitStrategicMoveAction` 铁路战略重部署）
  2. `deploy_training_line` —— `CDeployConveyorLineCommand`（紧急强行提前部署未训满新兵师）
  3. `disband_divisions`   —— `CDeleteUnitCommand`（解散多余/被围师回收人力装备）
  4. `bypass_focus`        —— `CBypassNationalFocusCommand`（主动跳过满足绕过条件的国策）
  5. `set_scorched_state`  —— `CSetScorchedStateCommand`（焦土炸毁指定州铁路/基建）
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from engine_abi.command import dispatch_command

from ._abi_offsets import (
    build_base_init_bytes,
    is_live_cpp_ptr,
    load_scalars,
    resolve_command_spec,
    resolve_country,
)
from .transport_unit import _collect_group_divisions, _pack_handle, _parse_int


def _resolve_unit_handle(game: Any, raw_div: Any, sc: Dict[str, int]) -> Tuple[int, Optional[str]]:
    """将单个师引用（指针/句柄/[type,id]）解析为 64 位打包句柄。"""
    if isinstance(raw_div, (list, tuple)) and len(raw_div) == 2:
        h = _pack_handle(raw_div)
        return (h, None) if h else (0, f"无效师句柄: {raw_div!r}")
    try:
        val = _parse_int(raw_div)
    except (ValueError, TypeError) as exc:
        return 0, f"无效师标识 {raw_div!r}: {exc}"
    if val <= 0:
        return 0, f"师指针/句柄必须为正值: {raw_div!r}"

    proc = getattr(game, "p", None)
    if is_live_cpp_ptr(proc, val):
        try:
            h_off = int(sc["ORDER_CARMY_HANDLE"])
            handle = int(proc.u64(val + h_off))
            if handle > 0:
                return handle, None
        except (OSError, ValueError, TypeError, OverflowError):
            return 0, f"读取师 {val:#x} 句柄失败"
    return val & 0xFFFFFFFFFFFFFFFF, None


def _collect_unit_handles(
    game: Any,
    sc: Dict[str, int],
    *,
    divisions: Optional[Sequence[Any]],
    orders_group: Any,
    tag: str,
) -> Tuple[List[int], List[Dict[str, Any]]]:
    raw_list: List[Any] = list(divisions or [])
    if not raw_list and orders_group is not None:
        raw_list = _collect_group_divisions(game, orders_group, tag)
    handles: List[int] = []
    errors: List[Dict[str, Any]] = []
    seen: set[int] = set()
    for item in raw_list:
        h, err = _resolve_unit_handle(game, item, sc)
        if err:
            errors.append({"division": str(item), "error": err})
            continue
        if h not in seen:
            seen.add(h)
            handles.append(h)
    return handles, errors


def strategic_redeploy(
    game: Any,
    target_province: int,
    *,
    divisions: Optional[Sequence[Any]] = None,
    orders_group: Any = None,
    append: bool = False,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """对指定师或整支集团军下达铁路战略重部署命令（`CStrategicRedeploymentCommand`）。"""
    sc = load_scalars(game)
    _, eff_tag = resolve_country(game, tag)
    tgt = int(target_province)
    if tgt <= 0:
        raise ValueError(f"target_province 必须为正整数，实际: {target_province!r}")

    handles, parse_errs = _collect_unit_handles(
        game, sc, divisions=divisions, orders_group=orders_group, tag=eff_tag
    )
    if not handles:
        return {"ok": False, "tag": eff_tag, "error": "未找到可重部署的师句柄", "errors": parse_errs}

    spec = resolve_command_spec(game, "CStrategicRedeploymentCommand", "TACT_STRAT_REDEPLOY", sc)
    base_addr = int(getattr(getattr(game, "p", None), "base", 0) or 0)
    act_vt_va = base_addr + int(sc["TACT_VT_UNIT_STRAT_MOVE_ACT"])
    act_token = int(sc["TACT_UNIT_STRAT_MOVE_TOKEN"])
    results: List[Dict[str, Any]] = []
    for uh in handles:
        writes = [
            (0x28, "<Q", act_vt_va),
            (0x30, "<I", act_token),
            (0x38, "<Q", uh),
            (0x40, "<i", tgt),
            (0x44, "<B", 1 if append else 0),
            (0x48, "<i", 0),
        ]
        results.append(
            dispatch_command(
                game,
                spec,
                field_writes=writes,
                base_init=build_base_init_bytes(),
                dry_run=dry_run,
                backend=backend,
                extra_meta={"unit_handle": hex(uh), "target_province": tgt},
            )
        )
    ok_cnt = sum(1 for r in results if r.get("ok"))
    return {
        "ok": ok_cnt > 0 and ok_cnt == len(results) and not parse_errs,
        "dry_run": bool(dry_run),
        "tag": eff_tag,
        "target_province": tgt,
        "dispatched": ok_cnt,
        "total": len(results),
        "results": results,
        "errors": parse_errs,
    }


def _extract_conveyor_line_handle(game: Any, row: Dict[str, Any]) -> int:
    """从单条训练排线或旧式训练行字典中提取 64 位打包句柄。"""
    for key in ("packed_handle", "line_handle", "handle"):
        if row.get(key) is not None:
            return _pack_handle(row[key])
    raw_ptr = row.get("line_ptr") or row.get("ptr")
    if raw_ptr:
        ptr = _parse_int(raw_ptr)
        if ptr and hasattr(game, "handle_of"):
            hd = game.handle_of(ptr)
            if hd:
                return _pack_handle([hd["type"], hd["id"]])
        proc = getattr(game, "p", None)
        if is_live_cpp_ptr(proc, ptr):
            return int(proc.u64(ptr + 0x08))
    return 0


def _resolve_conveyor_line_handle(
    game: Any,
    conveyor_index: Optional[int],
    conveyor_handle: Any,
    tag: str,
) -> Tuple[int, str]:
    if conveyor_handle is not None:
        if isinstance(conveyor_handle, (list, tuple)) and len(conveyor_handle) == 2:
            return _pack_handle(conveyor_handle), str(conveyor_handle)
        val = _parse_int(conveyor_handle)
        proc = getattr(game, "p", None)
        if is_live_cpp_ptr(proc, val):
            if hasattr(game, "handle_of"):
                hd = game.handle_of(val)
                if hd:
                    return _pack_handle([hd["type"], hd["id"]]), hex(val)
            return int(proc.u64(val + 0x08)), hex(val)
        return val & 0xFFFFFFFFFFFFFFFF, str(conveyor_handle)
    if conveyor_index is None:
        raise ValueError("必须提供 conveyor_index 或 conveyor_handle")
    idx = int(conveyor_index)
    if idx < 0:
        raise ValueError(f"conveyor_index 不可为负: {idx}")
    if hasattr(game, "conveyors"):
        convs = game.conveyors(tag) or []
        # 优先按传送带下标取该带中训练进度最高且具备有效排线句柄的 CDeploymentConveyorLine
        if 0 <= idx < len(convs) and isinstance(convs[idx], dict):
            details = [d for d in (convs[idx].get("lines_detail") or []) if isinstance(d, dict)]
            details_sorted = sorted(details, key=lambda d: float(d.get("progress") or 0.0), reverse=True)
            for lrow in details_sorted:
                lh = _extract_conveyor_line_handle(game, lrow)
                if lh:
                    return lh, f"conveyor[{idx}]"
            ch = _extract_conveyor_line_handle(game, convs[idx])
            if ch:
                return ch, f"conveyor[{idx}]"
        # 若 idx 超出传送带数，则回退按全部传送带展平后的排线下标定位
        flat_lines = [
            d for cv in convs if isinstance(cv, dict)
            for d in (cv.get("lines_detail") or []) if isinstance(d, dict)
        ]
        if 0 <= idx < len(flat_lines):
            lh = _extract_conveyor_line_handle(game, flat_lines[idx])
            if lh:
                return lh, f"conveyor_line[{idx}]"
    if hasattr(game, "training_lines"):
        rows = game.training_lines(tag) or []
        if isinstance(rows, dict):
            rows = rows.get("lines") or rows.get("conveyors") or []
        if 0 <= idx < len(rows) and isinstance(rows[idx], dict):
            lh = _extract_conveyor_line_handle(game, rows[idx])
            if lh:
                return lh, f"conveyor[{idx}]"
    raise ValueError(f"无法解析训练队列下标 {idx} 的句柄")


def deploy_training_line(
    game: Any,
    *,
    conveyor_index: Optional[int] = None,
    conveyor_handle: Any = None,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """紧急强行提前部署指定训练队列的新兵师（`CDeployConveyorLineCommand`）。"""
    sc = load_scalars(game)
    _, eff_tag = resolve_country(game, tag)
    h, label = _resolve_conveyor_line_handle(game, conveyor_index, conveyor_handle, eff_tag)
    if not h:
        return {"ok": False, "error": f"无效训练队列句柄: {label}"}
    spec = resolve_command_spec(game, "CDeployConveyorLineCommand", "TACT_DEPLOY_CONVEYOR", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[(0x28, "<Q", h)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "conveyor": label},
    )


def disband_divisions(
    game: Any,
    divisions: Sequence[Any],
    *,
    force_without_return: bool = False,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """解散指定师列表（`CDeleteUnitCommand`，正常情况下人力与装备退回库存池）。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    handles, parse_errs = _collect_unit_handles(
        game, sc, divisions=divisions, orders_group=None, tag=eff_tag
    )
    if not handles:
        return {"ok": False, "tag": eff_tag, "error": "未找到可解散的师句柄", "errors": parse_errs}

    spec = resolve_command_spec(game, "CDeleteUnitCommand", "TACT_DELETE_UNIT", sc)
    results: List[Dict[str, Any]] = []
    for uh in handles:
        writes = [
            (0x28, "<Q", uh),
            (0x30, "<B", 1 if force_without_return else 0),
            (0x34, "<i", int(country.tag_id)),
        ]
        results.append(
            dispatch_command(
                game,
                spec,
                field_writes=writes,
                base_init=build_base_init_bytes(),
                dry_run=dry_run,
                backend=backend,
                extra_meta={"unit_handle": hex(uh)},
            )
        )
    ok_cnt = sum(1 for r in results if r.get("ok"))
    return {
        "ok": ok_cnt > 0 and ok_cnt == len(results) and not parse_errs,
        "dry_run": bool(dry_run),
        "tag": eff_tag,
        "disbanded": ok_cnt,
        "total": len(results),
        "results": results,
        "errors": parse_errs,
    }


def bypass_focus(
    game: Any,
    focus_key: str,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """主动跳过满足绕过条件的国家国策（`CBypassNationalFocusCommand`）。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    key = str(focus_key or "").strip()
    if not key:
        raise ValueError("focus_key 不能为空")
    focus_ptr = game.find_focus(key, eff_tag) if hasattr(game, "find_focus") else 0
    if not focus_ptr:
        return {"ok": False, "tag": eff_tag, "focus_key": key, "error": f"国策树中未找到 {key!r}"}
    spec = resolve_command_spec(game, "CBypassNationalFocusCommand", "TACT_BYPASS_FOCUS", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[(0x28, "<i", int(country.tag_id)), (0x30, "<Q", int(focus_ptr))],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "focus_key": key, "focus_ptr": hex(int(focus_ptr))},
    )


def _resolve_state_ptr(game: Any, state_id: int, tag: str) -> int:
    sid = int(state_id)
    if hasattr(game, "states"):
        for row in (game.states(tag) or []):
            if isinstance(row, dict) and int(row.get("id") or -1) == sid and row.get("ptr"):
                return _parse_int(row["ptr"])
    if hasattr(game, "state_detail"):
        det = game.state_detail(sid, tag) or {}
        if isinstance(det, dict) and det.get("ptr"):
            return _parse_int(det["ptr"])
    return 0


def set_scorched_state(
    game: Any,
    state_id: int,
    scorched: bool = True,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """对指定州启用或取消焦土政策（`CSetScorchedStateCommand`，炸毁铁路与基建迟滞敌军）。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    sid = int(state_id)
    st_ptr = _resolve_state_ptr(game, sid, eff_tag)
    if not st_ptr:
        return {"ok": False, "tag": eff_tag, "state_id": sid, "error": f"未找到州 {sid} 的实时 CState* 指针"}
    spec = resolve_command_spec(game, "CSetScorchedStateCommand", "TACT_SCORCHED_STATE", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[
            (0x28, "<i", int(country.tag_id)),
            (0x30, "<Q", int(st_ptr)),
            (0x38, "<B", 1 if scorched else 0),
        ],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "state_id": sid, "state_ptr": hex(int(st_ptr)), "scorched": bool(scorched)},
    )
