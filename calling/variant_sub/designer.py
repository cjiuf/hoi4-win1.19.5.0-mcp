# -*- coding: utf-8 -*-
"""自由定制装备设计器（三层门禁 + 派生底盘安全切换 + 三态回读）与老手蓝图预设。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import designmeta as _DM
import offsets as O
from domains._shared import _arr, enter_read_scope

from . import catalog as CAT
from . import commands as CMD
from . import constants as C
from . import inspect as INSP
from session_state import make_facade_hook as _mk_facade_hook
vw_hook = _mk_facade_hook(("variant_win", "calling.variant_win"))
@dataclass
class _DesignCtx:
    """内部设计流程上下文，用于在各子阶段之间传递已校验的状态与资源。"""
    c: Any
    chassis: str
    effective_chassis: str
    role_type: Any
    clean_name: str
    parent: Dict[str, Any]
    cat: Dict[str, Any]
    db: Dict[str, Any]
    xp_branch: str
    xp_cost: float
    have_xp: float
    dry_run: bool
    probe_can_execute: bool
    skip_static_validation: bool


# ---------------------------------------------------------------------------
# design_equipment 拆解子阶段辅助函数
# ---------------------------------------------------------------------------

def _find_design_parent(
    g: Any, tag: str, chassis: str, db: Dict[str, Any], cat: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """在本国查找请求底盘或其基础底盘对应的父模板变体。"""
    find_fn = vw_hook("_find_parent_variant_for_chassis", CMD._find_parent_variant_for_chassis)
    parent = find_fn(g, tag, chassis, catalog=cat)
    if parent:
        return parent
    base_chassis = _DM.resolve_base_chassis_key(chassis, db=db)
    if base_chassis and base_chassis != chassis:
        return find_fn(g, tag, base_chassis, catalog=cat)
    return None


def _collect_known_modules(
    g: Any, tag: str, v_full_cache: Optional[Dict[str, Any]]
) -> Tuple[Dict[str, Any], Set[str]]:
    """复用预扫变体或全量扫描本国变体，提取已出现模块集合（兼容历史开局赠送模块）。"""
    if isinstance(v_full_cache, dict) and "variants" in v_full_cache:
        v_full = v_full_cache
    else:
        v_full = vw_hook("equipment_variants", INSP.equipment_variants)(
            g, tag, include_obsolete=True, include_blank_chassis=True, designable_only=True
        )
    known_mods = {
        mk for row in (v_full.get("variants") or ())
        for mk in (row.get("modules") or {}).values()
    }
    return v_full, known_mods


def _build_design_preview_out(ctx: _DesignCtx, val: Dict[str, Any]) -> Dict[str, Any]:
    """根据校验结果与上下文构造设计器统一预览输出字典。"""
    return {
        "tag": ctx.c.tag, "chassis": ctx.effective_chassis, "requested_chassis": ctx.chassis,
        "effective_chassis": ctx.effective_chassis, "role_type": ctx.role_type, "name": ctx.clean_name,
        "domain": val.get("domain") or ctx.parent.get("domain"), "parent_handle": ctx.parent["handle"],
        "xp_branch": ctx.xp_branch, "xp_cost": ctx.xp_cost, "xp_before": ctx.have_xp,
        "modules": val.get("modules") or {}, "upgrades": val.get("upgrades") or {},
        "preview_stats": val.get("preview_stats") or {}, "resources": val.get("resources") or {},
        "warnings": val.get("warnings") or [], "dry_run": bool(ctx.dry_run),
    }


def _validate_and_prepare_ctx(
    g: Any, c: Any, chassis: str, clean_name: str, modules: Dict[str, str],
    upgrades: Optional[Dict[str, int]], parent: Dict[str, Any], known_mods: Set[str],
    cat: Dict[str, Any], db: Dict[str, Any],
    dry_run: bool, probe_can_execute: bool, skip_static_validation: bool,
) -> Tuple[bool, _DesignCtx, Dict[str, Any]]:
    """执行层 1 静态校验、派生底盘推导、预览字典构造与 XP 预算拦截。"""
    xp_before = vw_hook("read_country_xp", CAT.read_country_xp)(g, c.tag)
    techs = set(g.researched(c.tag) or ())
    val = _DM.validate_design(
        chassis, modules, upgrades=upgrades, researched_techs=techs,
        parent_modules=parent.get("modules"), parent_upgrades=parent.get("upgrades"),
        db=db, known_active_modules=known_mods, check_techs=not skip_static_validation,
    )
    xp_branch = val.get("xp_branch") or _DM._domain_to_xp_branch(parent.get("domain", "land"))
    xp_cost = float(val.get("xp_cost") or 0.0)
    have_xp = float(xp_before.get(xp_branch, 0.0))

    # 根据主武器 type_override 推导引擎真实的派生装备类型，防止角色/类型错配崩溃
    clean_mods = dict(
        val.get("modules") or {sk: mk for sk, mk in (modules or {}).items() if mk and mk != "empty"}
    )
    effective_chassis, role_type = _DM.resolve_effective_chassis_key(chassis, clean_mods, db=db)

    ctx = _DesignCtx(
        c=c, chassis=chassis, effective_chassis=effective_chassis, role_type=role_type,
        clean_name=clean_name, parent=parent, cat=cat, db=db,
        xp_branch=xp_branch, xp_cost=xp_cost, have_xp=have_xp,
        dry_run=dry_run, probe_can_execute=probe_can_execute,
        skip_static_validation=skip_static_validation,
    )
    out = _build_design_preview_out(ctx, val)
    if not skip_static_validation and not val.get("ok"):
        errs = val.get("errors") or []
        out.update(
            ok=False, status="rejected", blocked_by="invalid_design",
            errors=errs, error="; ".join(errs) if errs else "设计未通过静态校验",
        )
        return False, ctx, out
    if not skip_static_validation and have_xp < xp_cost:
        out.update(
            ok=False, status="rejected", blocked_by="insufficient_xp",
            error=f"{xp_branch} XP 不足：需要 {xp_cost:.1f}，当前仅有 {have_xp:.1f}",
        )
        return False, ctx, out
    return True, ctx, out


def _resolve_effective_eq_target(
    g: Any, ctx: _DesignCtx, out: Dict[str, Any]
) -> Tuple[bool, Dict[str, Any]]:
    """解析最终引擎侧 CEquipmentType*、父变体句柄与默认图标（处理角色派生安全切换）。"""
    parent = ctx.parent
    target: Dict[str, Any] = {
        "eq_type_ptr": parent["eq_type_ptr_int"],
        "parent_var_ptr": parent["ptr_int"],
        "parent_packed_handle": parent["packed_handle"],
        "icon": int(parent.get("icon") or 0),
    }
    if ctx.effective_chassis == parent["chassis"]:
        return True, target

    find_fn = vw_hook("_find_parent_variant_for_chassis", CMD._find_parent_variant_for_chassis)
    derived_parent = find_fn(g, ctx.c.tag, ctx.effective_chassis, catalog=ctx.cat)
    derived_et_rec = (ctx.cat.get("eq_types_by_key") or {}).get(ctx.effective_chassis) or {}
    derived_et_ptr = int(
        (derived_parent or {}).get("eq_type_ptr_int") or derived_et_rec.get("ptr") or 0
    )
    if not derived_et_ptr:
        if (not ctx.dry_run) or ctx.probe_can_execute:
            out.update(
                ok=False, status="rejected", blocked_by="derived_eq_type_unresolved",
                error=(
                    f"无法在活内存 CEquipmentDatabase 解析派生装备类型 {ctx.effective_chassis!r}"
                    f"（由 {ctx.chassis!r} + 角色 {ctx.role_type!r} 推导）；为防止制造类型/角色错配变体导致崩溃，已拒绝执行"
                ),
            )
            return False, target
        derived_et_ptr = target["eq_type_ptr"]

    target["eq_type_ptr"] = derived_et_ptr
    if derived_parent and derived_parent.get("is_blank_chassis"):
        target["parent_var_ptr"] = derived_parent["ptr_int"]
        target["parent_packed_handle"] = derived_parent["packed_handle"]
        out["parent_handle"] = derived_parent["handle"]
    else:
        target["parent_packed_handle"] = None
        out["parent_handle"] = None
    if derived_parent and int(derived_parent.get("icon") or 0) > 0:
        target["icon"] = int(derived_parent["icon"])
    return True, target


def _resolve_slot_module_pairs(
    g: Any, ctx: _DesignCtx, eq_type_ptr: int, clean_mods: Dict[str, str], out: Dict[str, Any]
) -> Tuple[bool, List[Tuple[int, int]]]:
    """将 slot_key/module_key 按引擎槽位顺序翻译为活内存 (slot_id, CEquipmentModule*)。"""
    read_slots_fn = vw_hook("read_eq_type_slots", CAT.read_eq_type_slots)
    live_slots = read_slots_fn(g, eq_type_ptr)
    if not live_slots and eq_type_ptr != ctx.parent["eq_type_ptr_int"]:
        live_slots = read_slots_fn(g, ctx.parent["eq_type_ptr_int"])
    slot_key_to_live = {s["slot_key"]: s for s in live_slots}
    mods_by_key = ctx.cat.get("modules_by_key") or {}

    ordered_keys = [s["slot_key"] for s in live_slots if s["slot_key"] in clean_mods]
    ordered_keys.extend(sk for sk in clean_mods if sk not in ordered_keys)

    pairs: List[Tuple[int, int]] = []
    for sk in ordered_keys:
        mk = clean_mods[sk]
        s_info = slot_key_to_live.get(sk)
        m_info = mods_by_key.get(mk)
        if not s_info or not m_info:
            if not ctx.skip_static_validation:
                out.update(
                    ok=False, status="rejected", blocked_by="live_symbol_unresolved",
                    error=f"无法在活内存数据库解析槽位或模块：slot={sk!r}({bool(s_info)}) module={mk!r}({bool(m_info)})",
                )
                return False, []
            sid = int(s_info["slot_id"]) if s_info else -1
            mptr = int(m_info["ptr"]) if m_info else 0
            pairs.append((sid, mptr))
            continue
        pairs.append((int(s_info["slot_id"]), int(m_info["ptr"])))
    return True, pairs


def _collect_old_same_chassis_handles(
    v_full: Dict[str, Any], effective_chassis: str, mark_old_obsolete: bool
) -> List[Any]:
    """收集同派生底盘旧的非过时命名设计句柄（严禁触碰空白父底盘或其它角色）。"""
    if not mark_old_obsolete:
        return []
    return [
        row["handle"]
        for row in (v_full.get("variants") or ())
        if row["chassis"] == effective_chassis
        and not row["is_obsolete"]
        and not row.get("is_blank_chassis")
    ]


def _check_create_done(g: Any, tag: str, before_active: Set[int]) -> bool:
    """轮询检查国家 PS_VARIANTS_ACTIVE 是否已出现新变体。"""
    try:
        ps_now = g.p.u64(g._c(tag).ptr + O.CO_PRODUCTION_STATUS)
        cur_act = set(_arr(g.p, ps_now, O.PS_VARIANTS_ACTIVE))
        return bool(cur_act - before_active)
    except Exception:
        return False


def _pick_new_variant_ptr(p: Any, new_ptrs: Sequence[int], clean_name: str) -> int:
    """从新增变体指针列表中选出匹配名称的变体，默认取最后一个新增项。"""
    for vp in new_ptrs:
        if CAT._read_std_string(p, vp + C.VARIANT_NAME) == clean_name:
            return int(vp)
    return int(new_ptrs[-1])


def _readback_created_variant(
    g: Any, ctx: _DesignCtx, before_active: Set[int], before_all: Set[int]
) -> Dict[str, Any]:
    """命令投递后回读 PS_VARIANTS_ACTIVE 与对应军种 XP 完成三态验真。"""
    ps_now = g.p.u64(g._c(ctx.c.tag).ptr + O.CO_PRODUCTION_STATUS)
    after_active = _arr(g.p, ps_now, O.PS_VARIANTS_ACTIVE)
    after_all = _arr(g.p, ps_now, O.PS_VARIANTS_ALL)
    new_ptrs = [vp for vp in after_active if vp not in before_active]
    if not new_ptrs:
        new_ptrs = [vp for vp in after_all if vp not in before_all]
    xp_after_map = vw_hook("read_country_xp", CAT.read_country_xp)(g, ctx.c.tag)
    xp_after = float(xp_after_map.get(ctx.xp_branch, 0.0))
    xp_spent = round(ctx.have_xp - xp_after, 2)
    if not new_ptrs:
        return {
            "ok": False, "status": "unverified", "xp_after": xp_after, "xp_spent": xp_spent,
            "error": "命令已投递但 PS_VARIANTS_ACTIVE 未出现新变体",
        }
    chosen_vp = _pick_new_variant_ptr(g.p, new_ptrs, ctx.clean_name)
    detail = vw_hook("read_variant_detail", INSP.read_variant_detail)(
        g, chosen_vp, catalog=ctx.cat, active_ptrs=after_active, db=ctx.db
    )
    name_ok = detail["name"] == ctx.clean_name
    chassis_ok = detail["chassis"] == ctx.effective_chassis
    xp_ok = (ctx.xp_cost <= 0.01) or (abs(xp_spent - ctx.xp_cost) <= 0.5)
    verified = bool(name_ok and chassis_ok and detail["is_active"])
    err = "" if verified else f"新变体回读校验不一致 (name={detail['name']!r}, chassis={detail['chassis']!r})"
    return {
        "ok": verified, "status": "verified" if verified else "unverified",
        "xp_after": xp_after, "xp_spent": xp_spent, "xp_match": xp_ok,
        "variant_ptr": detail["ptr"], "variant_handle": detail["handle"],
        "created_variant": {k: v for k, v in detail.items() if not k.endswith("_int")},
        "error": err,
    }


def _apply_post_create_actions(
    g: Any, ctx: _DesignCtx, out: Dict[str, Any],
    mark_old_obsolete: bool, old_same_chassis: Sequence[Any], auto_produce: bool,
) -> None:
    """新变体验真通过后，按需淘汰同底盘旧变体并自动建立军工产线。"""
    if mark_old_obsolete and old_same_chassis:
        obs_fn = vw_hook("set_variant_obsolete", CMD.set_variant_obsolete)
        out["obsoleted_old"] = [
            obs_fn(g, oh, obsolete=True, tag=ctx.c.tag, dry_run=False) for oh in old_same_chassis
        ]
    if auto_produce and out.get("variant_handle"):
        try:
            prod_res = g.create_production_line(
                ctx.effective_chassis, tag=ctx.c.tag, dry_run=False, variant_handle=out["variant_handle"]
            )
        except TypeError:
            prod_res = g.create_production_line(ctx.effective_chassis, tag=ctx.c.tag, dry_run=False)
        out["production_line"] = prod_res


def _execute_create_pipeline(
    g: Any, ctx: _DesignCtx, target: Dict[str, Any],
    slot_module_pairs: Sequence[Tuple[int, int]], out: Dict[str, Any],
    mark_old_obsolete: bool, old_same_chassis: Sequence[Any], auto_produce: bool,
) -> Dict[str, Any]:
    """通过 L0 CommandPipeline 完成命令构造、CanExecute 探针/投递与回读收口。"""
    import cmdwin as _cw
    from engine_abi.pipeline import CommandPipeline
    ps = g.p.u64(ctx.c.ptr + O.CO_PRODUCTION_STATUS)
    before_active = set(_arr(g.p, ps, O.PS_VARIANTS_ACTIVE))
    before_all = set(_arr(g.p, ps, O.PS_VARIANTS_ALL))
    pipe = CommandPipeline(g, require_exact_version=True, only_if_live=True, backend=_cw)

    res = pipe.run(
        build_fn=lambda _g: vw_hook("build_create_variant_cmd", CMD.build_create_variant_cmd)(
            _g, tag_id=int(ctx.c.tag_id), eq_type_ptr=target["eq_type_ptr"],
            parent_var_ptr=target["parent_var_ptr"], parent_packed_handle=target["parent_packed_handle"],
            name=ctx.clean_name, slot_module_pairs=slot_module_pairs, upgrades=out["upgrades"],
            xp_cost=ctx.xp_cost, icon=target["icon"], mio_handle=0,
            auto_upgrade_lines=False, catalog=ctx.cat,
        ),
        vt_rva=C.DESIGN_VT_CREATE, can_exec_rva=C.DESIGN_CANEXEC_CREATE,
        drain=True, seconds=2.5,
        done_fn=lambda: _check_create_done(g, ctx.c.tag, before_active),
        dry_run=bool(ctx.dry_run),
        readback_fn=lambda _g, _cmd, _post: _readback_created_variant(_g, ctx, before_active, before_all),
    )
    d = res.to_dict()
    out.update(d)
    if ctx.dry_run:
        out["status"] = "can_execute_ok" if d.get("can_execute") else "rejected"
        return out
    if d.get("blocked_by") == "can_execute_refused":
        out["status"] = "rejected"
        return out
    if out.get("status") == "verified":
        _apply_post_create_actions(g, ctx, out, mark_old_obsolete, old_same_chassis, auto_produce)
    return out


# ---------------------------------------------------------------------------
# 公开高层入口：自由定制与老手蓝图预设
# ---------------------------------------------------------------------------

def design_equipment(
    g: Any, chassis: str, name: str, modules: Dict[str, str], *,
    upgrades: Optional[Dict[str, int]] = None, mark_old_obsolete: bool = False,
    auto_produce: bool = False, dry_run: bool = True, probe_can_execute: bool = False,
    tag: Optional[str] = None, db: Optional[Dict[str, Any]] = None,
    skip_static_validation: bool = False, _v_full_cache: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """自由定制并创建装备变体（完整三层门禁 + 回读三态核验）。

    - ``dry_run=True``（默认）：0 注入返回静态校验、XP 预算与属性预览；
      传入 ``probe_can_execute=True`` 时调用真实引擎 ``CanExecute`` 探针而不修改存档。
    - ``dry_run=False``：经 ``CommandPipeline`` 投递并回读 ``PS_VARIANTS_ACTIVE`` 与 XP 验真。
    """
    clean_name = str(name or "").strip()
    if not clean_name:
        return {"ok": False, "status": "rejected", "blocked_by": "empty_name", "error": "变体名称不能为空"}

    c = g._c(tag)
    db = db or _DM.load_design_db()
    cat = vw_hook("load_live_equipment_catalog", CAT.load_live_equipment_catalog)(g)
    parent = _find_design_parent(g, c.tag, chassis, db, cat)
    if not parent:
        return {
            "ok": False, "status": "rejected", "blocked_by": "chassis_not_unlocked",
            "chassis": chassis, "tag": c.tag, "error": f"{c.tag} 尚未解锁可设计底盘 {chassis!r}",
        }

    v_full, known_mods = _collect_known_modules(g, c.tag, _v_full_cache)
    ok_gate, ctx, out = _validate_and_prepare_ctx(
        g, c, chassis, clean_name, modules, upgrades, parent, known_mods,
        cat, db, dry_run, probe_can_execute, skip_static_validation,
    )
    if not ok_gate:
        return out

    ok_target, target = _resolve_effective_eq_target(g, ctx, out)
    if not ok_target:
        return out

    ok_pairs, slot_module_pairs = _resolve_slot_module_pairs(
        g, ctx, target["eq_type_ptr"], dict(out["modules"]), out
    )
    if not ok_pairs:
        return out

    if dry_run and not probe_can_execute:
        out.update(ok=True, status="dry_run")
        return out

    old_same_chassis = _collect_old_same_chassis_handles(v_full, ctx.effective_chassis, mark_old_obsolete)
    return _execute_create_pipeline(
        g, ctx, target, slot_module_pairs, out, mark_old_obsolete, old_same_chassis, auto_produce
    )


def design_equipment_preset(
    g: Any, preset: str, *, name: Optional[str] = None, auto_produce: bool = False,
    mark_old_obsolete: bool = False, dry_run: bool = True, probe_can_execute: bool = False,
    tag: Optional[str] = None, db: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """一键老手蓝图预设（含科技自适应降级裁剪 + XP/属性预览 + 实机三态闭环）。"""
    with enter_read_scope(g):
        c = g._c(tag)
        db = db or _DM.load_design_db()
        techs = set(g.researched(c.tag) or ())
        v_full = vw_hook("equipment_variants", INSP.equipment_variants)(
            g, c.tag, include_obsolete=True, include_blank_chassis=True, designable_only=True
        )
        avail_chassis, parent_mods, parent_ups, known_mods = INSP._extract_owned_chassis_baseline(v_full)
        resolved = _DM.resolve_preset(
            preset, techs, available_chassis=avail_chassis,
            parent_modules_by_chassis=parent_mods, parent_upgrades_by_chassis=parent_ups,
            custom_name=name, db=db, known_active_modules=known_mods,
        )
        if not resolved.get("ok"):
            return {
                "ok": False, "status": "rejected", "blocked_by": "preset_unavailable",
                "preset": preset, "tag": c.tag, "chassis": resolved.get("chassis"),
                "adaptations": resolved.get("adaptations") or [],
                "errors": resolved.get("errors") or [],
                "error": resolved.get("error") or "; ".join(resolved.get("errors") or ["预设不可用"]),
            }

        res = vw_hook("design_equipment", design_equipment)(
            g, chassis=resolved["chassis"], name=resolved["name"], modules=resolved["modules"],
            upgrades=resolved.get("upgrades"), mark_old_obsolete=mark_old_obsolete,
            auto_produce=auto_produce, dry_run=dry_run, probe_can_execute=probe_can_execute,
            tag=c.tag, db=db, _v_full_cache=v_full,
        )
        res["preset"] = preset
        res["preset_title"] = resolved.get("title")
        res["adaptations"] = resolved.get("adaptations") or []
        return res
