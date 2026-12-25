# -*- coding: utf-8 -*-
"""海军扩展服务（L1 独立组合模块）：海军指挥部、舰队挂将、合并、分离维修、交战优先级与自动补充。

全部写操作复用 `engine_abi.command.dispatch_command`（含句柄数组托管分配与异常/拒绝自动释放），
零 `calling/` 依赖、零裸 RVA、零跨层私有导入：
  - 海军指挥部（拆至 `navy_hq.py` 并全量重导出）：`list_naval_headquarters` / `assign_admiral_to_hq` / `remove_admiral_from_hq`
  - 舰队挂将：`set_fleet_leader`
  - 舰队设置：`list_fleet_settings` / `set_engagement` / `set_repair_mode` / `set_auto_reinforce`
  - 编队重组：`merge_task_forces` / `detach_ships_and_repair`
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from engine_abi.command import dispatch_command

from ._abi_offsets import (
    build_base_init_bytes,
    load_scalars,
    resolve_command_spec,
    resolve_country,
)
from .navy_hq import (
    assign_admiral_to_hq,
    is_valid_ptr as _is_ptr,
    list_naval_headquarters,
    match_admiral_handle as _match_admiral_handle,
    pack_handle_bytes as _pack_handle_bytes,
    parse_handle as _parse_handle,
    remove_admiral_from_hq,
)

ENGAGEMENT_LEVELS: Dict[str, int] = {
    "do_not_engage": 0,
    "low_risk": 1,
    "medium_risk": 2,
    "high_risk": 3,
    "always_engage": 4,
}
ENGAGEMENT_NAMES: Dict[int, str] = {v: k for k, v in ENGAGEMENT_LEVELS.items()}

REPAIR_PRIORITIES: Dict[str, int] = {
    "do_not_repair": 0,
    "low": 1,
    "medium": 2,
    "high": 3,
}
REPAIR_NAMES: Dict[int, str] = {v: k for k, v in REPAIR_PRIORITIES.items()}


def _resolve_tf_handles(refs: Iterable[Any]) -> List[Tuple[int, int]]:
    if isinstance(refs, (str, bytes)):
        raise ValueError("句柄列表必须为序列，不能直接传字符串")
    out: List[Tuple[int, int]] = []
    for ref in refs:
        h = _parse_handle(ref)
        if h is None:
            raise ValueError(f"无效的句柄: {ref!r}（支持 'type:id'、[type,id] 或 '0x...'）")
        out.append(h)
    if not out:
        raise ValueError("句柄列表不能为空")
    return out


def _normalize_enum(val: Any, mapping: Dict[str, int], label: str) -> int:
    if isinstance(val, int) and not isinstance(val, bool):
        if val in mapping.values():
            return val
        raise ValueError(f"{label} 超出合法范围: {val}（允许 {sorted(mapping.values())}）")
    key = str(val or "").strip().lower()
    if key in mapping:
        return mapping[key]
    if key.isdigit() and int(key) in mapping.values():
        return int(key)
    raise ValueError(f"未知 {label}: {val!r}（允许 {sorted(mapping)}）")


def _verify_tf_snapshot(game: Any, tag: str, targets: Sequence[Tuple[int, int]]) -> Dict[str, Any]:
    """回读目标特遣舰队当前交战、维修与舰数状态。"""
    want = {(int(h[0]), int(h[1])) for h in targets}
    st = list_fleet_settings(game, tag)
    matched: List[Dict[str, Any]] = []
    for fl in st.get("fleets") or ():
        for tf in fl.get("task_forces") or ():
            th = tf.get("handle")
            if isinstance(th, list) and len(th) == 2 and (th[0], th[1]) in want:
                matched.append({
                    "handle": th,
                    "ships": tf.get("ships"),
                    "engagement": tf.get("engagement"),
                    "engagement_name": tf.get("engagement_name"),
                    "repair_priority": tf.get("repair_priority"),
                    "repair_priority_name": tf.get("repair_priority_name"),
                    "auto_split_repair": tf.get("auto_split_repair"),
                })
    return {"task_forces": matched, "matched_count": len(matched)}


def set_fleet_leader(
    game: Any,
    fleet: Any,
    admiral: Any = None,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """为舰队挂载或撤下海军上将（`CSetFleetLeaderCommand`；`admiral=None/'none'` 为撤将）。"""
    sc = load_scalars(game)
    _c, eff_tag = resolve_country(game, tag)
    fl_h = _parse_handle(fleet)
    if fl_h is None:
        raise ValueError(f"无效的舰队句柄: {fleet!r}")
    is_clear = admiral is None or str(admiral).strip().lower() in ("", "none", "null", "0")
    adm_h = (0, 0) if is_clear else _match_admiral_handle(game, admiral, eff_tag)
    spec = resolve_command_spec(game, "CSetFleetLeaderCommand", "NAVY_SET_FLEET_LEADER", sc)
    return dispatch_command(
        game, spec,
        field_writes=[(0x28, "raw", _pack_handle_bytes(adm_h)), (0x30, "raw", _pack_handle_bytes(fl_h))],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        verify=lambda: {"fleet_count": list_fleet_settings(game, eff_tag).get("fleet_count")},
        extra_meta={"tag": eff_tag, "fleet_handle": list(fl_h), "admiral_handle": list(adm_h)},
    )


def set_engagement(
    game: Any,
    task_forces: Sequence[Any],
    level: Any,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """设置特遣舰队交战/侵略优先级（`do_not_engage`..`always_engage` 或 `0..4`）。"""
    sc = load_scalars(game)
    _c, eff_tag = resolve_country(game, tag)
    tfs = _resolve_tf_handles(task_forces)
    lv = _normalize_enum(level, ENGAGEMENT_LEVELS, "engagement")
    spec = resolve_command_spec(game, "CSetNavyEngagementCommand", "NAVY_SET_ENGAGEMENT", sc)
    alloc_va = game.p.base + sc["G_DEFAULT_ALLOC"]
    return dispatch_command(
        game, spec,
        field_writes=[(0x40, "<i", lv)],
        handle_array_fields=[(0x28, tfs, alloc_va)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        verify=lambda: _verify_tf_snapshot(game, eff_tag, tfs),
        extra_meta={"tag": eff_tag, "task_forces": [list(h) for h in tfs], "engagement": lv, "engagement_name": ENGAGEMENT_NAMES[lv]},
    )


def set_repair_mode(
    game: Any,
    task_forces: Sequence[Any],
    *,
    priority: Any = None,
    auto_split: Optional[bool] = None,
    cancel_repair: bool = False,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """设置特遣舰队维修优先级与自动分离维修（`CNavyRepairModeCommand`）。"""
    if priority is None and auto_split is None and not cancel_repair:
        raise ValueError("priority / auto_split / cancel_repair 至少提供一项")
    sc = load_scalars(game)
    _c, eff_tag = resolve_country(game, tag)
    tfs = _resolve_tf_handles(task_forces)
    spec = resolve_command_spec(game, "CNavyRepairModeCommand", "NAVY_REPAIR_MODE", sc)
    writes: List[Tuple[int, str, Any]] = []
    if priority is not None:
        pv = _normalize_enum(priority, REPAIR_PRIORITIES, "repair_priority")
        writes.extend([(0x40, "<B", 1), (0x44, "<i", pv)])
    if auto_split is not None:
        writes.extend([(0x48, "<B", 1), (0x49, "<B", 1 if auto_split else 0)])
    if cancel_repair:
        writes.append((0x4A, "<B", 1))
    alloc_va = game.p.base + sc["G_DEFAULT_ALLOC"]
    return dispatch_command(
        game, spec,
        field_writes=writes,
        handle_array_fields=[(0x28, tfs, alloc_va)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        verify=lambda: _verify_tf_snapshot(game, eff_tag, tfs),
        extra_meta={"tag": eff_tag, "task_forces": [list(h) for h in tfs], "priority": priority, "auto_split": auto_split},
    )


def set_auto_reinforce(
    game: Any,
    task_forces: Sequence[Any],
    enabled: bool,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """开启或关闭特遣舰队自动补充舰船（`CSetTaskForceAutoReinforcementCommand`）。"""
    sc = load_scalars(game)
    _c, eff_tag = resolve_country(game, tag)
    tfs = _resolve_tf_handles(task_forces)
    spec = resolve_command_spec(game, "CSetTaskForceAutoReinforcementCommand", "NAVY_AUTO_REINFORCE", sc)
    alloc_va = game.p.base + sc["G_DEFAULT_ALLOC"]
    return dispatch_command(
        game, spec,
        field_writes=[(0x40, "<B", 1 if enabled else 0)],
        handle_array_fields=[(0x28, tfs, alloc_va)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        verify=lambda: _verify_tf_snapshot(game, eff_tag, tfs),
        extra_meta={"tag": eff_tag, "task_forces": [list(h) for h in tfs], "enabled": bool(enabled)},
    )


def merge_task_forces(
    game: Any,
    task_forces: Sequence[Any],
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """合并多个特遣舰队至首个特遣舰队（`CMergeNaviesCommand`）。"""
    sc = load_scalars(game)
    _c, eff_tag = resolve_country(game, tag)
    tfs = _resolve_tf_handles(task_forces)
    if len(tfs) < 2:
        raise ValueError("merge_task_forces 至少需要 2 个特遣舰队句柄")
    spec = resolve_command_spec(game, "CMergeNaviesCommand", "NAVY_MERGE", sc)
    alloc_va = game.p.base + sc["G_DEFAULT_ALLOC"]
    return dispatch_command(
        game, spec,
        handle_array_fields=[(0x28, tfs, alloc_va)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        verify=lambda: _verify_tf_snapshot(game, eff_tag, [tfs[0]]),
        extra_meta={"tag": eff_tag, "task_forces": [list(h) for h in tfs]},
    )


def detach_ships_and_repair(
    game: Any,
    task_force: Any,
    ships: Sequence[Any],
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """从特遣舰队分离指定舰船前往维修（`CNavyDetachShipsAndRepairCommand`）。"""
    sc = load_scalars(game)
    _c, eff_tag = resolve_country(game, tag)
    tf_h = _parse_handle(task_force)
    if tf_h is None:
        raise ValueError(f"无效的特遣舰队句柄: {task_force!r}")
    ship_hs = _resolve_tf_handles(ships)
    spec = resolve_command_spec(game, "CNavyDetachShipsAndRepairCommand", "NAVY_DETACH_REPAIR", sc)
    alloc_va = game.p.base + sc["G_DEFAULT_ALLOC"]
    return dispatch_command(
        game, spec,
        field_writes=[(0x40, "raw", _pack_handle_bytes(tf_h))],
        handle_array_fields=[(0x28, ship_hs, alloc_va)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        verify=lambda: _verify_tf_snapshot(game, eff_tag, [tf_h]),
        extra_meta={"tag": eff_tag, "task_force": list(tf_h), "ships": [list(h) for h in ship_hs]},
    )


def list_fleet_settings(game: Any, tag: Optional[str] = None) -> Dict[str, Any]:
    """只读读取本国全部舰队及特遣舰队句柄、交战优先级、维修优先级与自动分离开关。"""
    sc = load_scalars(game)
    _c, eff_tag = resolve_country(game, tag)
    p = game.p
    fleets_out: List[Dict[str, Any]] = []
    for fl in (game.fleets(eff_tag) or []):
        fp = int(fl["ptr"], 16) if isinstance(fl.get("ptr"), str) else int(fl.get("ptr") or 0)
        if not _is_ptr(fp):
            continue
        fh = [int(p.i32(fp + sc["NAVAL_FLEET_HANDLE_OFF"])), int(p.i32(fp + sc["NAVAL_FLEET_HANDLE_OFF"] + 4))]
        tf_arr = p.u64(fp + sc["NAVAL_FLEET_TF_ARRAY_OFF"])
        tf_cnt = p.i32(fp + sc["NAVAL_FLEET_TF_ARRAY_OFF"] + 0x0C)
        tfs: List[Dict[str, Any]] = []
        if _is_ptr(tf_arr) and 0 < tf_cnt <= 128:
            for i in range(tf_cnt):
                tfp = p.u64(tf_arr + i * 8)
                if not _is_ptr(tfp):
                    continue
                th = [int(p.i32(tfp + sc["NAVAL_TF_HANDLE_OFF"])), int(p.i32(tfp + sc["NAVAL_TF_HANDLE_OFF"] + 4))]
                eng = int(p.i32(tfp + sc["NAVY_TF_ENGAGEMENT_OFF"]))
                rep = int(p.i32(tfp + sc["NAVY_TF_REPAIR_PRIO_OFF"]))
                tfs.append({
                    "handle": th,
                    "handle_str": f"{th[0]}:{th[1]}",
                    "ships": int(p.i32(tfp + sc["NAVAL_TF_SHIP_COUNT_OFF"])),
                    "mission": int(p.i32(tfp + sc["NAVAL_TF_MISSION_TYPE_OFF"])),
                    "engagement": eng,
                    "engagement_name": ENGAGEMENT_NAMES.get(eng, f"unknown_{eng}"),
                    "repair_priority": rep,
                    "repair_priority_name": REPAIR_NAMES.get(rep, f"unknown_{rep}"),
                    "auto_split_repair": bool(p.u8(tfp + sc["NAVY_TF_AUTO_SPLIT_OFF"])),
                })
        fleets_out.append({
            "name": fl.get("name"),
            "handle": fh,
            "handle_str": f"{fh[0]}:{fh[1]}",
            "task_force_count": len(tfs),
            "task_forces": tfs,
        })
    return {"ok": True, "tag": eff_tag, "fleet_count": len(fleets_out), "fleets": fleets_out}


__all__ = [
    "ENGAGEMENT_LEVELS",
    "ENGAGEMENT_NAMES",
    "REPAIR_PRIORITIES",
    "REPAIR_NAMES",
    "list_naval_headquarters",
    "assign_admiral_to_hq",
    "remove_admiral_from_hq",
    "set_fleet_leader",
    "set_engagement",
    "set_repair_mode",
    "set_auto_reinforce",
    "merge_task_forces",
    "detach_ships_and_repair",
    "list_fleet_settings",
]
