# -*- coding: utf-8 -*-
"""空军联队战术控制合规写命令 L1 独立组合服务（5 项，PE 1.19.5.0 字节级实证）。

全部复用 L0 `engine_abi.command.dispatch_command` 与 `engine_abi/spec/abi_spec.json`：
  1. `set_air_wing_day_night`       —— `CStratAirDayNightCommand`（昼夜出击时段：day=0 / night=1 / both=2）
  2. `set_air_wing_aggressiveness`  —— `CStratAirChangeAggressivnessCommand`（出击激进度：0/1/2）
  3. `split_air_wing`               —— `CStratAirSplitCommand`（拆分联队，+0x30 拆出架数，默认对半）
  4. `delete_air_wings`             —— `CDeleteAirWingCommand`（解散联队将飞机退回库存池）
  5. `detach_air_wings`             —— `CDetachAirWingFromArmyCommand`（解除联队对集团军的挂载）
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
from .logistics_ops import _default_alloc_va, _pack_handle, _parse_enum, _parse_int

# CAirMission::ctor @ 0xff9a6b 初始化 period=2（全天候昼夜），0=仅白天 / 1=仅夜间 / 2=昼夜全天候
_DAY_NIGHT_MAP: Dict[str, int] = {
    "0": 0, "day": 0, "day_only": 0, "only_day": 0,
    "1": 1, "night": 1, "night_only": 1, "only_night": 1,
    "2": 2, "both": 2, "day_and_night": 2, "all": 2,
}
# CAirMission::ctor @ 0xff9a6f 初始化 aggressiveness=0（正常出击）；支持整数 0/1/2 与语义别名
_AGGRESSIVENESS_MAP: Dict[str, int] = {
    "0": 0, "normal": 0, "default": 0, "standard": 0,
    "1": 1, "low": 1, "careful": 1, "low_intensity": 1,
    "2": 2, "high": 2, "no_retreat": 2, "aggressive": 2,
}


def _resolve_air_wing_handle(game: Any, wing_ref: Any, sc: Dict[str, int]) -> Tuple[int, int]:
    """将空军联队指针/句柄/[type,id]解析为 `(packed_handle, wing_ptr_or_0)`。"""
    if isinstance(wing_ref, (list, tuple)) and len(wing_ref) == 2:
        return _pack_handle(wing_ref), 0
    val = _parse_int(wing_ref)
    if val <= 0:
        raise ValueError(f"无效空军联队标识: {wing_ref!r}")
    proc = getattr(game, "p", None)
    if is_live_cpp_ptr(proc, val):
        h_off = int(sc.get("AIR_WING_HANDLE", 0x18))
        handle = int(proc.u64(val + h_off))
        if handle > 0:
            return handle, val
    return val & 0xFFFFFFFFFFFFFFFF, 0


def _collect_air_wing_handles(
    game: Any,
    wings: Sequence[Any],
    sc: Dict[str, int],
) -> List[int]:
    """批量解析并去重空军联队句柄列表。"""
    if not wings:
        raise ValueError("wings 不可为空")
    out: List[int] = []
    seen: set[int] = set()
    for w in wings:
        h, _ = _resolve_air_wing_handle(game, w, sc)
        if h and h not in seen:
            seen.add(h)
            out.append(h)
    if not out:
        raise ValueError("未能解析任何有效空军联队句柄")
    return out


def set_air_wing_day_night(
    game: Any,
    wing: Any,
    mode: Any,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """设置空军联队昼夜出击时段（`CStratAirDayNightCommand`, size=0x38, +0x28 wing_h, +0x30 mode）。"""
    sc = load_scalars(game)
    _, eff_tag = resolve_country(game, tag)
    mode_val = _parse_enum(mode, _DAY_NIGHT_MAP, "day_night mode")
    wh, wptr = _resolve_air_wing_handle(game, wing, sc)
    spec = resolve_command_spec(game, "CStratAirDayNightCommand", "AIR_DAY_NIGHT", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[(0x28, "<Q", wh), (0x30, "<i", mode_val)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "wing_handle": hex(wh), "wing_ptr": hex(wptr) if wptr else None, "mode": mode_val},
    )


def set_air_wing_aggressiveness(
    game: Any,
    wing: Any,
    level: Any,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """设置空军联队出击激进度（`CStratAirChangeAggressivnessCommand`, size=0x38, +0x28 wing_h, +0x30 level）。"""
    sc = load_scalars(game)
    _, eff_tag = resolve_country(game, tag)
    lv = _parse_enum(level, _AGGRESSIVENESS_MAP, "air aggressiveness")
    wh, wptr = _resolve_air_wing_handle(game, wing, sc)
    spec = resolve_command_spec(game, "CStratAirChangeAggressivnessCommand", "AIR_AGGRESSIVENESS", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[(0x28, "<Q", wh), (0x30, "<i", lv)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "wing_handle": hex(wh), "wing_ptr": hex(wptr) if wptr else None, "level": lv},
    )


def split_air_wing(
    game: Any,
    wing: Any,
    count: Optional[int] = None,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """拆分空军联队（`CStratAirSplitCommand`, size=0x38, +0x28 wing_h, +0x30 split_count）。

    `count` 为拆出新联队的飞机数（0 < count < 当前架数）；省略时若可读取联队指针 `+0x7C` 则默认对半拆出。
    """
    sc = load_scalars(game)
    _, eff_tag = resolve_country(game, tag)
    wh, wptr = _resolve_air_wing_handle(game, wing, sc)
    split_n = int(count) if count is not None else 0
    if split_n <= 0:
        proc = getattr(game, "p", None)
        if proc is not None and wptr:
            cur = int(proc.i32(wptr + int(sc.get("AIR_WING_COUNT", 0x7C))))
            split_n = cur // 2
    if split_n <= 0:
        raise ValueError("split_air_wing 需要正整数 count（或传入可读飞机数的联队指针以自动对半拆分）")
    spec = resolve_command_spec(game, "CStratAirSplitCommand", "AIR_SPLIT_WING", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[(0x28, "<Q", wh), (0x30, "<i", split_n)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "wing_handle": hex(wh), "split_count": split_n},
    )


def delete_air_wings(
    game: Any,
    wings: Sequence[Any],
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """解散一个或多个空军联队并将飞机退回库存池（`CDeleteAirWingCommand`, size=0x48）。

    PE 1.19.5.0 静态布局：`+0x28` `CPdxArray<u64>`（24B 联队句柄数组），`+0x40` `i32 tag_id`。
    """
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    handles = _collect_air_wing_handles(game, wings, sc)
    spec = resolve_command_spec(game, "CDeleteAirWingCommand", "AIR_DELETE_WING", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[(0x40, "<i", int(country.tag_id))],
        handle_array_fields=[(0x28, handles, _default_alloc_va(game, sc))],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "wings_count": len(handles), "wing_handles": [hex(h) for h in handles]},
    )


def detach_air_wings(
    game: Any,
    wings: Sequence[Any],
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """解除一个或多个空军联队对集团军的挂载（`CDetachAirWingFromArmyCommand`, size=0x40）。

    PE 1.19.5.0 静态布局：`+0x28` `CPdxArray<u64>`（24B 联队句柄数组）。
    """
    sc = load_scalars(game)
    _, eff_tag = resolve_country(game, tag)
    handles = _collect_air_wing_handles(game, wings, sc)
    spec = resolve_command_spec(game, "CDetachAirWingFromArmyCommand", "AIR_DETACH_WING", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[],
        handle_array_fields=[(0x28, handles, _default_alloc_va(game, sc))],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "wings_count": len(handles), "wing_handles": [hex(h) for h in handles]},
    )
