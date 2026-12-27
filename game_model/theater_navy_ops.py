# -*- coding: utf-8 -*-
"""战区后勤、驻军覆盖、陆军协同与海军部署合规写命令 L1 独立组合服务（6 项，PE 1.19.5.0 实证）。

全部复用 L0 `engine_abi.command.dispatch_command` 与 `engine_abi/spec/abi_spec.json`：
  1. `set_state_garrison_template`  —— `CSetStateGarrisonTemplateCommand`（单州驻军编制覆盖/重置）
  2. `update_supply_node_settings`  —— `CUpdateSupplyNodeCountrySettingsCommand`（补给枢纽摩托化与盟友开关）
  3. `navy_repair_now`              —— `CNavyRepairNowCommand`（特遣队立即进港大修）
  4. `set_naval_deployment_target`  —— `CSetNavalDeploymentTargetCommand`（船坞新舰默认入列目标）
  5. `support_attack`               —— `CSupportAttackCommand`（原地支援进攻不前出、不丢堑壕）
  6. `merge_armies`                 —— `CMergeArmiesCommand`（将多支集团军合并入目标集团军）
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from engine_abi.command import dispatch_command

from ._abi_offsets import build_base_init_bytes, load_scalars, resolve_command_spec, resolve_country
from .logistics_ops import (
    _MOTORIZATION_MAP,
    _default_alloc_va,
    _pack_handle,
    _parse_enum,
    _parse_int,
    _resolve_order_group,
)
from .tactical_ops import _collect_unit_handles


def _resolve_template_handle_or_zero(game: Any, template: Any, tag: str, sc: Dict[str, int]) -> int:
    """将师编制名/句柄解析为 64 位句柄；传入 None 或空字符串返回 0（清空覆盖）。"""
    if template is None or (isinstance(template, str) and not template.strip()):
        return 0
    if isinstance(template, (list, tuple)) and len(template) == 2:
        return _pack_handle(template)
    if hasattr(game, "division_templates"):
        want = str(template).strip().lower()
        for row in (game.division_templates(tag) or []):
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "")
            ptr_s = str(row.get("ptr") or "").lower()
            if want in (name.lower(), ptr_s):
                if row.get("handle") is not None:
                    return _pack_handle(row["handle"])
                ptr = _parse_int(row["ptr"])
                proc = getattr(game, "p", None)
                if proc is not None and ptr:
                    return int(proc.u64(ptr + int(sc.get("TMPL_HANDLE", 0x08))))
    val = _parse_int(template)
    proc = getattr(game, "p", None)
    if proc is not None and val > 0x10000 and (val >> 32) < 0x10000:
        return int(proc.u64(val + int(sc.get("TMPL_HANDLE", 0x08))))
    return val & 0xFFFFFFFFFFFFFFFF


def _resolve_naval_handle(game: Any, raw: Any, handle_off: int) -> int:
    """将海军特遣队/舰队/船坞产线引用（None/0/指针/句柄/[type,id]）解析为 64 位句柄。"""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return 0
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        return _pack_handle(raw)
    val = _parse_int(raw)
    if val <= 0:
        return 0
    proc = getattr(game, "p", None)
    if proc is not None and val > 0x10000 and (val >> 32) < 0x10000:
        h = int(proc.u64(val + handle_off))
        if h > 0:
            return h
    return val & 0xFFFFFFFFFFFFFFFF


def set_state_garrison_template(
    game: Any,
    state: int,
    template: Any = None,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """为指定占领州设置或清空单独驻军编制（`CSetStateGarrisonTemplateCommand`, size=0x38）。

    PE 1.19.5.0 静态布局：`+0x28` `i32 tag_id`，`+0x2C` `i32 state_id`，`+0x30` `u64 template_handle`（0=重置跟随默认）。
    """
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    sid = int(state)
    if sid <= 0:
        raise ValueError(f"state 必须为正整数，实际: {state!r}")
    th = _resolve_template_handle_or_zero(game, template, eff_tag, sc)
    spec = resolve_command_spec(game, "CSetStateGarrisonTemplateCommand", "LOGI_STATE_GARRISON_TPL", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[(0x28, "<i", int(country.tag_id)), (0x2C, "<i", sid), (0x30, "<Q", th)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "state": sid, "template_handle": hex(th), "cleared": th == 0},
    )


def update_supply_node_settings(
    game: Any,
    province: int,
    *,
    motorization: Any = None,
    disable_for_allies: Optional[bool] = None,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """调整补给枢纽的摩托化等级（0/1/2）与禁止盟友补给开关（`CUpdateSupplyNodeCountrySettingsCommand`, size=0x38）。

    PE 1.19.5.0 静态布局（`Execute@0x11e93bd` 断言实证）：
      - `+0x28` `i32`: `_CountryTag`
      - `+0x2C` `u8`: `_IsDisabledForAllies.value`（1=禁止盟友使用，0=允许）
      - `+0x2D` `u8`: `_IsDisabledForAllies.has_value`
      - `+0x2E` `u8`: `_MotorizationLevel.value`（0=马车 / 1=单卡车 / 2=双卡车）
      - `+0x2F` `u8`: `_MotorizationLevel.has_value`
      - `+0x30` `i32`: 补给枢纽所在省份 ID
    """
    if motorization is None and disable_for_allies is None:
        raise ValueError("motorization 与 disable_for_allies 至少提供一项")
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    prov = int(province)
    if prov <= 0:
        raise ValueError(f"province 必须为正整数，实际: {province!r}")
    has_ally = 1 if disable_for_allies is not None else 0
    val_ally = 1 if disable_for_allies else 0
    has_moto = 1 if motorization is not None else 0
    val_moto = _parse_enum(motorization, _MOTORIZATION_MAP, "supply node motorization") if has_moto else 0

    spec = resolve_command_spec(
        game, "CUpdateSupplyNodeCountrySettingsCommand", "LOGI_SUPPLY_NODE_SETTINGS", sc
    )
    return dispatch_command(
        game,
        spec,
        field_writes=[
            (0x28, "<i", int(country.tag_id)),
            (0x2C, "<B", val_ally),
            (0x2D, "<B", has_ally),
            (0x2E, "<B", val_moto),
            (0x2F, "<B", has_moto),
            (0x30, "<Q", prov),
        ],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={
            "tag": eff_tag,
            "province": prov,
            "motorization": val_moto if has_moto else None,
            "disable_for_allies": bool(val_ally) if has_ally else None,
        },
    )


def navy_repair_now(
    game: Any,
    task_force: Any,
    port_province: int = 0,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """命令海军特遣队立即进港大修（`CNavyRepairNowCommand`, size=0x38）。

    PE 1.19.5.0 静态布局：`+0x28` `u64 task_force_handle`，`+0x30` `i32 port_province_id`（0=自动寻找最近军港）。
    """
    sc = load_scalars(game)
    _, eff_tag = resolve_country(game, tag)
    tf_h = _resolve_naval_handle(game, task_force, int(sc.get("NAVAL_TF_HANDLE", 0x18)))
    if not tf_h:
        raise ValueError(f"无效特遣队标识: {task_force!r}")
    port = int(port_province or 0)
    if port < 0:
        raise ValueError(f"port_province 不可为负: {port_province!r}")
    spec = resolve_command_spec(game, "CNavyRepairNowCommand", "NAVY_REPAIR_NOW", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[(0x28, "<Q", tf_h), (0x30, "<i", port)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "task_force_handle": hex(tf_h), "port_province": port},
    )


def set_naval_deployment_target(
    game: Any,
    line: Any,
    *,
    task_force: Any = None,
    fleet: Any = None,
    port_province: int = 0,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """设置船坞产线新造舰艇的默认入列特遣队/舰队/港口（`CSetNavalDeploymentTargetCommand`, size=0x48）。

    PE 1.19.5.0 静态布局：`+0x28` `u64 line_handle`，`+0x30` `u64 tf_handle`，`+0x38` `u64 fleet_handle`，`+0x40` `i32 province_id`。
    """
    sc = load_scalars(game)
    _, eff_tag = resolve_country(game, tag)
    line_h = _resolve_naval_handle(game, line, int(sc.get("ML_HANDLE", 0x08)))
    if not line_h and hasattr(game, "production_lines"):
        idx = _parse_int(line)
        lines = game.production_lines(eff_tag) or []
        if 0 <= idx < len(lines) and lines[idx].get("ptr"):
            line_h = _resolve_naval_handle(game, lines[idx]["ptr"], int(sc.get("ML_HANDLE", 0x08)))
    if not line_h:
        raise ValueError(f"无法解析船坞产线句柄: {line!r}")
    tf_h = _resolve_naval_handle(game, task_force, int(sc.get("NAVAL_TF_HANDLE", 0x18)))
    fl_h = _resolve_naval_handle(game, fleet, int(sc.get("NAVAL_FLEET_HANDLE", 0x18)))
    port = int(port_province or 0)
    if port < 0:
        raise ValueError(f"port_province 不可为负: {port_province!r}")

    spec = resolve_command_spec(game, "CSetNavalDeploymentTargetCommand", "NAVY_DEPLOY_TARGET", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[(0x28, "<Q", line_h), (0x30, "<Q", tf_h), (0x38, "<Q", fl_h), (0x40, "<i", port)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={
            "tag": eff_tag,
            "line_handle": hex(line_h),
            "task_force_handle": hex(tf_h),
            "fleet_handle": hex(fl_h),
            "port_province": port,
        },
    )


def support_attack(
    game: Any,
    target_province: int,
    *,
    divisions: Optional[Sequence[Any]] = None,
    orders_group: Any = None,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """下达原地支援进攻命令（`CSupportAttackCommand`, size=0x38, +0x28 unit_h, +0x30 target_prov）。

    参战师协助友军进攻目标省份，战斗胜利后停留在原位不前出，避免打穿阵线或丢弃堑壕。
    """
    sc = load_scalars(game)
    _, eff_tag = resolve_country(game, tag)
    tgt = int(target_province)
    if tgt <= 0:
        raise ValueError(f"target_province 必须为正整数，实际: {target_province!r}")
    handles, parse_errs = _collect_unit_handles(
        game, sc, divisions=divisions, orders_group=orders_group, tag=eff_tag
    )
    if not handles:
        return {"ok": False, "tag": eff_tag, "error": "未找到可支援进攻的师句柄", "errors": parse_errs}

    spec = resolve_command_spec(game, "CSupportAttackCommand", "TACT_SUPPORT_ATTACK", sc)
    results: List[Dict[str, Any]] = []
    for uh in handles:
        results.append(
            dispatch_command(
                game,
                spec,
                field_writes=[(0x28, "<Q", uh), (0x30, "<i", tgt)],
                base_init=build_base_init_bytes(),
                dry_run=dry_run,
                backend=backend,
            )
        )
    ok_cnt = sum(1 for r in results if r.get("ok"))
    return {
        "ok": ok_cnt > 0,
        "tag": eff_tag,
        "target_province": tgt,
        "dry_run": bool(dry_run),
        "requested": len(handles),
        "dispatched": ok_cnt,
        "results": results,
        "parse_errors": parse_errs,
    }


def merge_armies(
    game: Any,
    target_army: Any,
    source_armies: Sequence[Any],
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """将多个源集团军合并入目标集团军（`CMergeArmiesCommand`, size=0x48）。

    PE 1.19.5.0 静态布局：`+0x28` `u64 target_army_handle`，`+0x30` `CPdxArray<u64>`（24B 源集团军句柄数组）。
    """
    if not source_armies:
        raise ValueError("source_armies 不可为空")
    sc = load_scalars(game)
    _, eff_tag = resolve_country(game, tag)
    tgt_h, _, tgt_label = _resolve_order_group(game, target_army, eff_tag)
    if not tgt_h:
        raise ValueError(f"无法解析目标集团军: {target_army!r}")
    src_handles: List[int] = []
    seen = {tgt_h}
    for item in source_armies:
        sh, _, _ = _resolve_order_group(game, item, eff_tag)
        if sh and sh not in seen:
            seen.add(sh)
            src_handles.append(sh)
    if not src_handles:
        raise ValueError("source_armies 中无有效且不同于 target_army 的集团军句柄")

    spec = resolve_command_spec(game, "CMergeArmiesCommand", "TACT_MERGE_ARMIES", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[(0x28, "<Q", tgt_h)],
        handle_array_fields=[(0x30, src_handles, _default_alloc_va(game, sc))],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={
            "tag": eff_tag,
            "target_army": tgt_label,
            "target_handle": hex(tgt_h),
            "merged_count": len(src_handles),
            "source_handles": [hex(h) for h in src_handles],
        },
    )
