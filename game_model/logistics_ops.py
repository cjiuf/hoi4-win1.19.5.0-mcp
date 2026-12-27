# -*- coding: utf-8 -*-
"""后勤、工业与国防行政合规写命令 L1 独立组合服务。

全部 7 项能力经 PE 1.19.5.0 静态反汇编逐字节实证，并统一复用 L0
`engine_abi.command.dispatch_command` 与 `engine_abi/spec/abi_spec.json`：
  1. `set_army_motorization`      —— `CSetOrderGroupMotorizationCommand`（集团军卡车补给等级 0/1/2）
  2. `build_railway`              —— `CBuildRailwayCommand`（沿省路径修/升 1..5 级铁路）
  3. `set_naval_region_access`    —— `CSetNavalRegionAccessCommand`（封锁/避开/放开海域禁行区）
  4. `set_max_repair_factories`   —— `CSetMaxAllowedRepairFactoriesCommand`（民工最大自动维修配额）
  5. `set_equipment_priority`     —— `CSetCountry{Reinforcement,Upgrade,Garrison}PriorityCommand`
  6. `set_production_convert`     —— `CSetProductionLineConvertCommand`（开关产线旧装备改装）
  7. `set_main_garrison_template` —— `CSetMainGarrisonTemplateCommand`（切换全国默认驻军编制）
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Sequence, Tuple

from engine_abi.command import dispatch_command

from ._abi_offsets import (
    build_base_init_bytes,
    is_live_cpp_ptr,
    load_scalars,
    read_array_ptrs,
    resolve_command_spec,
    resolve_country,
)

_MOTORIZATION_MAP: Dict[str, int] = {
    "0": 0, "cavalry": 0, "horse": 0, "none": 0,
    "1": 1, "motorized": 1, "truck": 1, "trucks": 1,
    "2": 2, "heavy": 2, "heavy_motorized": 2, "more_trucks": 2, "max": 2,
}
_NAVAL_ACCESS_MAP: Dict[str, int] = {
    "0": 0, "allowed": 0, "allow": 0, "green": 0, "open": 0,
    "1": 1, "avoid": 1, "yellow": 1,
    "2": 2, "blocked": 2, "block": 2, "red": 2, "forbid": 2,
}
_PRIORITY_MAP: Dict[str, int] = {
    "0": 0, "low": 0,
    "1": 1, "medium": 1, "normal": 1, "default": 1,
    "2": 2, "high": 2,
}
_PRIORITY_CATEGORIES: Dict[str, Tuple[str, str]] = {
    "reinforcement": ("CSetCountryReinforcementPriorityCommand", "LOGI_REINFORCE_PRIO"),
    "reinforcements": ("CSetCountryReinforcementPriorityCommand", "LOGI_REINFORCE_PRIO"),
    "upgrade": ("CSetCountryUpgradePriorityCommand", "LOGI_UPGRADE_PRIO"),
    "upgrades": ("CSetCountryUpgradePriorityCommand", "LOGI_UPGRADE_PRIO"),
    "garrison": ("CSetCountryGarrisonPriorityCommand", "LOGI_GARRISON_PRIO"),
    "garrisons": ("CSetCountryGarrisonPriorityCommand", "LOGI_GARRISON_PRIO"),
}


def _parse_int(raw: Any) -> int:
    if isinstance(raw, bool):
        raise ValueError(f"bool 不可作为整数/句柄: {raw!r}")
    if isinstance(raw, int):
        return raw
    s = str(raw).strip()
    return int(s, 16) if s.lower().startswith("0x") else int(s)


def _pack_handle(raw: Any) -> int:
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        return (_parse_int(raw[0]) & 0xFFFFFFFF) | ((_parse_int(raw[1]) & 0xFFFFFFFF) << 32)
    return _parse_int(raw) & 0xFFFFFFFFFFFFFFFF


def _parse_enum(raw: Any, table: Dict[str, int], label: str) -> int:
    if isinstance(raw, int) and not isinstance(raw, bool):
        if raw in set(table.values()):
            return raw
        raise ValueError(f"{label} 非法数值: {raw!r}（合法集合: {sorted(set(table.values()))}）")
    key = str(raw or "").strip().lower()
    if key in table:
        return table[key]
    raise ValueError(f"{label} 非法取值: {raw!r}（合法示例: {sorted(table.keys())}）")


def _default_alloc_va(game: Any, sc: Dict[str, int]) -> int:
    base = int(getattr(getattr(game, "p", None), "base", 0) or 0)
    return base + int(sc["G_DEFAULT_ALLOC"])


def _resolve_order_group(game: Any, orders_group: Any, tag: str) -> Tuple[int, int, str]:
    """将集团军名称/下标/指针/句柄解析为 `(packed_handle, ptr_or_0, label)`。"""
    if isinstance(orders_group, (list, tuple)) and len(orders_group) == 2:
        return _pack_handle(orders_group), 0, str(orders_group)
    if hasattr(game, "order_groups"):
        raw = game.order_groups(tag)
        rows = (raw.get("groups") or raw.get("order_groups") or []) if isinstance(raw, dict) else list(raw or [])
        want = str(orders_group).strip().lower()
        for idx, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "")
            ptr_s = str(row.get("ptr") or "").lower()
            if want in (str(idx), name.lower(), ptr_s):
                ptr = _parse_int(row["ptr"]) if row.get("ptr") else 0
                h = row.get("handle")
                if h is not None:
                    return _pack_handle(h), ptr, name or str(idx)
                if ptr and hasattr(game, "handle_of"):
                    hd = game.handle_of(ptr)
                    return _pack_handle([hd["type"], hd["id"]]), ptr, name or str(idx)
    val = _parse_int(orders_group)
    proc = getattr(game, "p", None)
    if is_live_cpp_ptr(proc, val):
        if hasattr(game, "handle_of"):
            hd = game.handle_of(val)
            return _pack_handle([hd["type"], hd["id"]]), val, hex(val)
        return int(proc.u64(val + int(load_scalars(game).get("OG_HANDLE", 0x08)))), val, hex(val)
    return val & 0xFFFFFFFFFFFFFFFF, 0, hex(val)


def set_army_motorization(
    game: Any,
    orders_group: Any,
    level: Any,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """设置集团军/集团军群卡车补给摩托化等级（`CSetOrderGroupMotorizationCommand`：0=马车/1=卡车/2=大量卡车）。"""
    sc = load_scalars(game)
    _, eff_tag = resolve_country(game, tag)
    lvl = _parse_enum(level, _MOTORIZATION_MAP, "motorization level")
    og_handle, og_ptr, og_label = _resolve_order_group(game, orders_group, eff_tag)
    if not og_handle:
        return {"ok": False, "error": f"无法解析集团军句柄: {orders_group!r}"}

    mot_off = int(sc["ORDER_OG_MOTORIZATION"])
    before_lvl = int(game.p.u8(og_ptr + mot_off)) if (og_ptr and hasattr(game.p, "u8")) else None
    spec = resolve_command_spec(game, "CSetOrderGroupMotorizationCommand", "LOGI_MOTORIZATION", sc)

    def _verify() -> Dict[str, Any]:
        if og_ptr and hasattr(game.p, "u8"):
            after = int(game.p.u8(og_ptr + mot_off))
            return {"motorization_after": after, "matched": after == lvl}
        return {"matched": True}

    return dispatch_command(
        game,
        spec,
        field_writes=[(0x28, "<Q", og_handle), (0x30, "<B", lvl)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        verify=_verify,
        extra_meta={"tag": eff_tag, "orders_group": og_label, "before": before_lvl, "level": lvl},
    )


def build_railway(
    game: Any,
    provinces: Sequence[int],
    level: int = 1,
    *,
    move_to_top: bool = False,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """沿合法相邻省份路径修筑或升级铁路（`CBuildRailwayCommand`，level 1..5）。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    provs = [int(p) for p in (provinces or ())]
    if len(provs) < 2:
        raise ValueError("build_railway 至少需要 2 个省份组成的连续路径")
    lvl = int(level)
    if not (1 <= lvl <= 5):
        raise ValueError(f"铁路目标等级必须在 1..5 之间，实际: {lvl}")
    spec = resolve_command_spec(game, "CBuildRailwayCommand", "LOGI_BUILD_RAILWAY", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[
            (0x28, "<i", int(country.tag_id)),
            (0x48, "<i", lvl),
            (0x4C, "<B", 1 if move_to_top else 0),
        ],
        i32_array_fields=[(0x30, provs, _default_alloc_va(game, sc))],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "provinces": provs, "level": lvl, "move_to_top": bool(move_to_top)},
    )


def set_naval_region_access(
    game: Any,
    regions: Sequence[int] = (),
    access: Any = "blocked",
    *,
    reset_all: bool = False,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """设置海域通行权限（`CSetNavalRegionAccessCommand`：allowed=0 / avoid=1 / blocked=2，或 reset_all=True）。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    acc = _parse_enum(access, _NAVAL_ACCESS_MAP, "naval access")
    reg_ids = [int(r) for r in (regions or ())]
    if not reset_all and not reg_ids:
        raise ValueError("未设 reset_all=True 时必须提供至少 1 个战略海域 ID")
    spec = resolve_command_spec(game, "CSetNavalRegionAccessCommand", "LOGI_NAVAL_REGION_ACCESS", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[
            (0x28, "<i", int(country.tag_id)),
            (0x48, "<B", acc),
            (0x49, "<B", 1 if reset_all else 0),
        ],
        i32_array_fields=[(0x30, reg_ids, _default_alloc_va(game, sc))],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "regions": reg_ids, "access": acc, "reset_all": bool(reset_all)},
    )


def set_max_repair_factories(
    game: Any,
    max_factories: int,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """设置民工最大自动维修配额（`CSetMaxAllowedRepairFactoriesCommand`）。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    val = int(max_factories)
    if val < 0:
        raise ValueError(f"max_factories 不能为负数: {val}")
    spec = resolve_command_spec(game, "CSetMaxAllowedRepairFactoriesCommand", "LOGI_MAX_REPAIR_FACTORIES", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[(0x28, "<i", int(country.tag_id)), (0x2C, "<i", val)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "max_factories": val},
    )


def set_equipment_priority(
    game: Any,
    category: str,
    priority: Any,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """设置全国装备补给/换装/驻军优先级（0=low / 1=medium / 2=high）。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    cat_key = str(category or "").strip().lower()
    if cat_key not in _PRIORITY_CATEGORIES:
        raise ValueError(f"未知优先级分类 {category!r}，可选: reinforcement / upgrade / garrison")
    prio = _parse_enum(priority, _PRIORITY_MAP, "equipment priority")
    cls_name, prefix = _PRIORITY_CATEGORIES[cat_key]
    spec = resolve_command_spec(game, cls_name, prefix, sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[(0x28, "<i", int(country.tag_id)), (0x2C, "<i", prio)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "category": cat_key, "priority": prio},
    )


def _line_ptr_to_handle(game: Any, ptr: int, sc: Dict[str, int]) -> int:
    """将活体产线指针转换为 64 位打包句柄（优先 handle_of，回退直读 +ML_HANDLE）。"""
    if not ptr:
        return 0
    if hasattr(game, "handle_of"):
        hd = game.handle_of(ptr)
        if hd:
            return _pack_handle([hd["type"], hd["id"]])
    proc = getattr(game, "p", None)
    if proc is not None:
        return int(proc.u64(ptr + int(sc.get("ML_HANDLE", 0x08))))
    return 0


def _fallback_line_ptr_by_index(game: Any, idx: int, tag: str, sc: Dict[str, int]) -> int:
    """当 production_lines() 行未携带 ptr/handle 时，从 CProductionStatus.PS_LINES 直读第 idx 条产线指针。"""
    proc = getattr(game, "p", None)
    if proc is None or not hasattr(game, "_c"):
        return 0
    try:
        co = game._c(tag)
        co_prod = int(sc.get("CO_PRODUCTION", 0))
        ps_lines = int(sc.get("PS_LINES", 0))
        if not co_prod or not getattr(co, "ptr", 0):
            return 0
        ps = int(proc.u64(int(co.ptr) + co_prod))
        if not ps:
            return 0
        ptrs = read_array_ptrs(proc, ps, ps_lines)
        return int(ptrs[idx]) if 0 <= idx < len(ptrs) else 0
    except Exception:
        return 0


def _resolve_production_line_handle(game: Any, line: Any, tag: str) -> Tuple[int, str]:
    """将产线行号、装备名、活体指针或句柄解析为 `(packed_handle, label)`。"""
    if line is None or (isinstance(line, str) and not line.strip()):
        return 0, str(line)
    if isinstance(line, (list, tuple)) and len(line) == 2:
        return _pack_handle(line), str(line)
    sc = load_scalars(game)
    # 明确的大整数/十六进制地址或 64 位打包句柄优先直解，避免被误当作小下标
    parsed_val: Optional[int] = None
    try:
        parsed_val = _parse_int(line)
    except (TypeError, ValueError):
        parsed_val = None
    if parsed_val is not None and parsed_val > 0x10000:
        proc = getattr(game, "p", None)
        if is_live_cpp_ptr(proc, parsed_val):
            return _line_ptr_to_handle(game, parsed_val, sc), hex(parsed_val)
        return parsed_val & 0xFFFFFFFFFFFFFFFF, hex(parsed_val)

    want_s = str(line).strip().lower()
    matched_idx: Optional[int] = None
    matched_label = str(line)
    if hasattr(game, "production_lines"):
        rows = game.production_lines(tag, include_obsolete=True) or []
        for idx, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            row_idx = row.get("index", row.get("line", idx))
            eq = str(row.get("equipment") or "").lower()
            vname = str(row.get("variant_name") or "").lower()
            if (
                (parsed_val is not None and parsed_val == idx)
                or want_s == str(idx)
                or want_s == str(row_idx)
                or (want_s and want_s in (eq, vname))
            ):
                label = f"line {idx} ({row.get('equipment')})"
                h = row.get("handle")
                if h is not None:
                    return _pack_handle(h), label
                ptr = row.get("ptr")
                if ptr:
                    lh = _line_ptr_to_handle(game, _parse_int(ptr), sc)
                    if lh:
                        return lh, label
                matched_idx, matched_label = idx, label
                break
    # 行号匹配但字典不含 ptr/handle 时，尝试从内存产线数组兜底；绝不把小整数行号当 64 位句柄返回
    fb_idx = matched_idx if matched_idx is not None else (parsed_val if (parsed_val is not None and parsed_val >= 0) else None)
    if fb_idx is not None:
        ln_ptr = _fallback_line_ptr_by_index(game, fb_idx, tag, sc)
        if ln_ptr:
            lh = _line_ptr_to_handle(game, ln_ptr, sc)
            if lh:
                return lh, matched_label
    return 0, str(line)


def set_production_convert(
    game: Any,
    line: Any,
    convert: bool = True,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """开关指定产线的旧库存装备改装开关（`CSetProductionLineConvertCommand`）。"""
    sc = load_scalars(game)
    _, eff_tag = resolve_country(game, tag)
    line_handle, label = _resolve_production_line_handle(game, line, eff_tag)
    if not line_handle:
        return {"ok": False, "error": f"无法解析产线句柄: {line!r}"}
    spec = resolve_command_spec(game, "CSetProductionLineConvertCommand", "LOGI_PROD_CONVERT", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[(0x28, "<Q", line_handle), (0x30, "<B", 1 if convert else 0)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "line": label, "convert": bool(convert)},
    )


def _resolve_template_handle(game: Any, template: Any, tag: str) -> Tuple[int, str]:
    """将师编制名称、下标或句柄解析为 `(packed_handle, label)`。"""
    if isinstance(template, (list, tuple)) and len(template) == 2:
        return _pack_handle(template), str(template)
    if hasattr(game, "division_templates"):
        rows = game.division_templates(tag) or []
        want = str(template).strip().lower()
        for idx, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            nm = str(row.get("name") or "")
            if want in (str(idx), str(row.get("index", "")), nm.lower()):
                if row.get("handle") is not None:
                    return _pack_handle(row["handle"]), nm or str(idx)
                if row.get("ptr") and hasattr(game, "handle_of"):
                    hd = game.handle_of(_parse_int(row["ptr"]))
                    return _pack_handle([hd["type"], hd["id"]]), nm or str(idx)
    val = _parse_int(template)
    return val & 0xFFFFFFFFFFFFFFFF, hex(val)


def set_main_garrison_template(
    game: Any,
    template: Any,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """切换全国默认占领区驻军师编制（`CSetMainGarrisonTemplateCommand`）。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    tpl_handle, label = _resolve_template_handle(game, template, eff_tag)
    if not tpl_handle:
        return {"ok": False, "error": f"无法解析师编制句柄: {template!r}"}
    spec = resolve_command_spec(game, "CSetMainGarrisonTemplateCommand", "LOGI_MAIN_GARRISON_TPL", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[(0x28, "<i", int(country.tag_id)), (0x2C, "<Q", tpl_handle)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "template": label},
    )
