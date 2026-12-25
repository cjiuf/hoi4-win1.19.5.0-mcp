# -*- coding: utf-8 -*-
"""单次战区 Tick 执行引擎：空军挂载/原生战线准备、防御与进攻法则调度及纯矛头步进。"""
from __future__ import annotations

from ._dir_common import _bump_tick_gc, _dir_hook, _err_text
from .state_io import _game_date as _orig_game_date

_OFFENSIVE_STANCES = ("balanced_attack", "blitzkrieg")


def _run_spearhead_only_tick(g, enemy_tag, dry_run=False):
    """Compact 模式纯矛头调度 tick：仅驱动注册了 spearhead_task 的装甲矛头集团军。

    严格零干扰普通填线集团军与驻防军，绝不调用补洞、二线填满、后方前推或原生画线，
    仅执行态势扫描与 spearhead_tactical_step。
    """
    from . import front_state as _fs
    from . import tactics as _tac

    enemy = str(enemy_tag).upper()
    st = _fs._front_state(g, enemy)
    with g:
        spearhead = _tac.spearhead_tactical_step(g, st, directive=None, dry_run=dry_run)
    _bump_tick_gc()
    game_date_fn = _dir_hook("_game_date", _orig_game_date)
    return {
        "ok": bool(spearhead.get("orders")),
        "mode": "spearhead_only",
        "enemy": enemy,
        "date": game_date_fn(g).get("text"),
        "border_provinces": len(st.get("border") or ()),
        "exempt_paratroopers": int(st.get("para_count", 0)),
        "protected_spearhead_divisions": len(st.get("spearhead_rows") or ()),
        "protected_manual_divisions": len(st.get("manual_rows") or ()),
        "spearhead_orders": int(spearhead.get("orders") or 0),
        "dry_run": bool(dry_run),
        "laws": {"spearhead": spearhead},
    }


def _attach_air_wings_once(g, directive: dict) -> None:
    """在首次进攻 tick 时将航空联队挂载到集团军并下达制空/近距支援任务（需在冻结外执行）。"""
    if directive.get("air_attached"):
        return
    try:
        air_res = g.attach_air_wings_to_armies()
    except Exception as exc:
        air_res = {"error": _err_text(exc)}
    directive["air_attached"] = True
    directive["air_attach_result"] = {
        "attached": air_res.get("attached_count", 0),
        "scanned": air_res.get("scanned_wings", 0),
        "refused": air_res.get("refused"),
        "error": air_res.get("error"),
        "wings": (air_res.get("attached") or [])[:8],
    }
    try:
        directive["air_missions"] = g.set_air_missions()
    except Exception as exc:
        directive["air_missions"] = {"error": _err_text(exc)}


def _draw_battleplan_once(g, directive: dict, enemy: str) -> None:
    """按战区指令首次绘制原生前线与进攻线（需在冻结外等待游戏命令队列消化）。"""
    if not directive.get("battleplan", True) or directive.get("battleplan_drawn"):
        return
    try:
        dir_armies = directive.get("armies") or None
        force_bp = bool(directive.get("force_battleplan", False))
        bp = g.plan_front(enemy, armies=dir_armies, split=True, force=force_bp)
    except Exception as exc:
        bp = {"ok": False, "error": _err_text(exc)}
    steps = (bp or {}).get("steps") or {}
    directive["battleplan_drawn"] = bool((bp or {}).get("ok"))
    directive["battleplan_result"] = {
        "ok": (bp or {}).get("ok"),
        "error": (bp or {}).get("error"),
        "mode": (bp or {}).get("mode"),
        "front": steps.get("front"),
        "armies": steps.get("armed"),
    }


def _prepare_offensive_theater(g, directive: dict, enemy: str, stance: str, dry_run: bool) -> None:
    """进攻姿态前置准备：在非冻结状态下一次性完成空军挂军与原生作战计划绘制。"""
    if dry_run or stance not in _OFFENSIVE_STANCES:
        return
    _attach_air_wings_once(g, directive)
    _draw_battleplan_once(g, directive, enemy)


def _resolve_staging_lock(st: dict, directive: dict, fs_mod) -> list[int]:
    """在防御法则运行前解析并锁定多轴集结目标及发起省，防止被补洞/换防抽走兵力。"""
    raw_targets = [int(q) for q in (directive.get("staging_targets") or [])]
    legacy_t = directive.get("staging_target")
    if legacy_t and int(legacy_t) not in raw_targets:
        raw_targets.insert(0, int(legacy_t))
    valid_targets = [int(q) for q in raw_targets if fs_mod._lock_valid(st, int(q))][:3]
    if not valid_targets:
        directive["staging_targets"] = []
        directive["staging_target"] = None
        directive["staging_ticks"] = 0
        st["locked_target"] = None
        st["locked_launch"] = []
        return []
    locked_lps: set[int] = set()
    for target in valid_targets:
        locked_lps.update(fs_mod._launch_provs(st, target))
    directive["staging_targets"] = valid_targets
    directive["staging_target"] = valid_targets[0]
    directive["staging_ticks"] = int(directive.get("staging_ticks") or 0) + 1
    st["locked_target"] = valid_targets[0]
    st["locked_launch"] = sorted(locked_lps)
    return valid_targets


def _run_defensive_laws(g, st: dict, directive: dict, dry_run: bool, tac_mod) -> tuple:
    """按既定顺序执行稳线法则：新占追踪 -> 新占守城 -> 补洞 -> 二线枢纽填满 -> 换防。"""
    captured = tac_mod._update_captured_tracker(g, st, directive)
    garr = tac_mod._garrison_captured(
        g, st, directive, target_garrison=3, max_moves=16, dry_run=dry_run
    )
    min_garrison = int(directive.get("min_garrison") or 1)
    gaps = tac_mod._plug_state(g, st, min_garrison, dry_run=dry_run, directive=directive)
    hubfill = tac_mod._fill_reserve_hubs(g, st, dry_run=dry_run)
    cycle = tac_mod._org_cycle(
        g, st, min_garrison, dry_run=dry_run, locked=st.get("locked_launch")
    )
    return captured, garr, gaps, hubfill, cycle


def _activate_optin_battleplan(g, directive: dict, enemy: str, dry_run: bool) -> None:
    """兼容旧版显式开启 battleplan_enabled 的激活钩子（避免静默回退旧方案）。"""
    if dry_run or not directive.get("battleplan_enabled") or directive.get("battleplan_activated"):
        return
    directive["battleplan_activated"] = True
    try:
        directive["battleplan_optin_result"] = g.activate_army_battleplans(enemy)
    except Exception as exc:
        directive["battleplan_optin_result"] = {"error": str(exc)}


def _mark_divisions_moving(st: dict, used_ptrs: set[int]) -> None:
    """在冻结窗口内把本 tick 已发令师就地标为 moving=True，防止后续法则覆盖同师命令。"""
    if not used_ptrs:
        return
    for rows in st["ours_by"].values():
        for row in rows:
            if row["ptr"] in used_ptrs:
                row["moving"] = True


def _collect_attack_ptrs(attack: dict) -> set[int]:
    """收集宽幅进攻中发令成功的师指针集合。"""
    return {
        int(item["division"], 16)
        for target in (attack.get("targets") or [])
        for item in (target.get("results") or [])
        if item.get("ok") and item.get("division")
    }


def _collect_pin_ptrs(pin: dict) -> set[int]:
    """收集牵制进攻中已下令的师指针集合，容错跳过格式异常项。"""
    ptrs: set[int] = set()
    for item in pin.get("pins") or ():
        div_hex = item.get("division") if isinstance(item, dict) else None
        if not div_hex:
            continue
        try:
            ptrs.add(int(div_hex, 16))
        except (ValueError, TypeError):
            continue
    return ptrs


def _merge_staged_into_attack(attack: dict, staged: dict) -> None:
    """将预备队集结延期说明与集结到位后发起的突击结果合并到 attack 摘要中。"""
    if staged.get("staged"):
        attack["deferred"] = (
            "staging %d division(s) towards %s"
            % (staged["staged"], staged.get("target"))
        )
    if staged.get("attacked"):
        attack["accepted_total"] = (
            int(attack.get("accepted_total") or 0) + int(staged["attacked"])
        )
        attack.setdefault("targets", []).append({
            "province": staged.get("target"),
            "results": staged.get("moves", []),
            "from_staging": True,
        })


def _run_offensive_laws(
    g,
    st: dict,
    directive: dict,
    enemy: str,
    stance: str,
    valid_targets: list[int],
    dry_run: bool,
    tac_mod,
) -> tuple:
    """执行进攻态法则：宽幅进攻、牵制进攻、多轴集结与后方前推（原生战线开启时让引擎接管）。"""
    fwd = {"ok": True, "moved": 0, "note": "hold stance"}
    attack = {"targets": [], "accepted_total": 0, "refused_total": 0, "skipped": []}
    pin = {"pins": [], "pinned": 0}
    staged = {"ok": True, "staged": 0}
    if stance not in _OFFENSIVE_STANCES:
        return fwd, attack, pin, staged

    _activate_optin_battleplan(g, directive, enemy, dry_run)
    if directive.get("battleplan_drawn"):
        # 原生前线 + 进攻线已生效时，由游戏引擎按宽幅与补给分配进攻，避免微操叠兵断补给
        return (
            {"ok": True, "moved": 0, "skipped": "battleplan"},
            {"targets": [], "accepted_total": 0, "skipped": "battleplan"},
            {"pins": [], "pinned": 0, "skipped": "battleplan"},
            {"ok": True, "staged": 0, "skipped": "battleplan"},
        )

    d2 = dict(directive)
    if valid_targets:
        d2["priority_provinces"] = list(valid_targets) + [
            p for p in (directive.get("priority_provinces") or [])
            if p not in valid_targets
        ]
    attack = tac_mod._width_attack(g, st, d2, stance, dry_run=dry_run)
    _mark_divisions_moving(st, _collect_attack_ptrs(attack))

    pin = tac_mod._pinning_attack(g, st, directive, attack, max_pins=3, dry_run=dry_run)
    _mark_divisions_moving(st, _collect_pin_ptrs(pin))

    # 切勿在冻结窗口内重扫 _front_state：命令队列尚未消化，重扫会把刚发令的师误判为空闲
    staged = tac_mod._stage_reserves(
        g, st, directive, dry_run=dry_run, max_axes=2, max_stage_per_axis=6
    )
    fwd = tac_mod._forward_rear_divisions(g, st, directive, max_moves=10, dry_run=dry_run)
    _merge_staged_into_attack(attack, staged)
    return fwd, attack, pin, staged


def _build_front_tick_report(
    g,
    enemy: str,
    stance: str,
    st: dict,
    roles: dict,
    directive: dict,
    laws: dict,
    dry_run: bool,
) -> dict:
    """汇总单次战区 tick 的全部指标与各法则明细，保持历史返回契约 100% 兼容。"""
    captured = laws["captured"]
    garr = laws["garr"]
    gaps = laws["gaps"]
    hubfill = laws["hubfill"]
    cycle = laws["cycle"]
    fwd = laws["fwd"]
    attack = laws["attack"]
    pin = laws["pin"]
    staged = laws["staged"]
    abort = laws["abort"]
    spearhead = laws["spearhead"]
    game_date_fn = _dir_hook("_game_date", _orig_game_date)
    did_any = bool(
        gaps.get("plugged_gaps")
        or attack.get("accepted_total")
        or cycle.get("moved")
        or pin.get("pinned")
        or staged.get("staged")
        or fwd.get("moved")
        or hubfill.get("moved")
        or spearhead.get("orders")
    )
    return {
        "ok": did_any,
        "enemy": enemy,
        "stance": stance,
        "date": game_date_fn(g).get("text"),
        "border_provinces": len(st["border"]),
        "exempt_paratroopers": int(st.get("para_count", st.get("reserved_count", 0))),
        "protected_spearhead_divisions": len(st.get("spearhead_rows") or ()),
        "protected_manual_divisions": len(st.get("manual_rows") or ()),
        "protected_total": int(st.get("reserved_count", 0)),
        "roles": roles["counts"],
        "required_garrison": st.get("required") or {},
        "plugged_gaps": gaps.get("plugged_gaps", 0),
        "still_empty": gaps.get("still_empty", []),
        "org_rotated": cycle.get("moved", 0),
        "forwarded": fwd.get("moved", 0),
        "reserve_hubs": st.get("reserve_hubs") or [],
        "reserve_hub_moved": hubfill.get("moved", 0),
        "reserve_hub_garrison": {
            str(h): st["staying"].get(h, 0) for h in (st.get("reserve_hubs") or [])
        },
        "schwerpunkte": staged.get("schwerpunkte", 0) or attack.get("schwerpunkte", 0),
        "empty_grabs": attack.get("empty_grabs", 0),
        "staged": staged.get("staged", 0),
        "staging_towards": staged.get("target"),
        "staging_axes": staged.get("axes", []),
        "staging_targets": directive.get("staging_targets") or [],
        "recent_captured": sorted(captured)[:20],
        "garrisoned": garr.get("reinforced", 0),
        "staging_ticks": directive.get("staging_ticks"),
        "locked_launch": st.get("locked_launch") or [],
        "staging_detail": {
            "needed": staged.get("needed"),
            "ready": staged.get("ready"),
            "waiting": staged.get("waiting"),
        },
        "accepted_total": attack.get("accepted_total", 0),
        "refused_total": attack.get("refused_total", 0),
        "attacks": attack.get("targets", []),
        "pinned": pin.get("pinned", 0),
        "pins": pin.get("pins", []),
        "aborted": abort.get("aborted", 0),
        "cancelled": abort.get("cancelled", []),
        "spearhead_orders": spearhead.get("orders", 0),
        "skipped": attack.get("skipped", []),
        "dry_run": bool(dry_run),
        "laws": {
            "hold": gaps,
            "org_cycle": cycle,
            "staging": staged,
            "forward": fwd,
            "attack": attack,
            "pinning": pin,
            "abort": abort,
            "reserve_hubs": hubfill,
            "spearhead": spearhead,
        },
    }


def _run_front_tick(g, directive, dry_run=False):
    """对单个敌国前线指令执行完整一轮微操法则（读内存与原生画线均在冻结窗口之外完成）。"""
    from . import front_state as _fs
    from . import tactics as _tac

    enemy = directive["enemy_tag"]
    stance = directive.get("stance") or "balanced_attack"
    st = _fs._front_state(g, enemy)
    roles = _fs._classify_roles(g, st)
    _prepare_offensive_theater(g, directive, enemy, stance, dry_run)

    with g:
        valid_targets = _resolve_staging_lock(st, directive, _fs)
        captured, garr, gaps, hubfill, cycle = _run_defensive_laws(
            g, st, directive, dry_run, _tac
        )
        fwd, attack, pin, staged = _run_offensive_laws(
            g, st, directive, enemy, stance, valid_targets, dry_run, _tac
        )
        abort = _tac._abort_losing_attacks(g, st, directive, dry_run=dry_run)
        spearhead = _tac.spearhead_tactical_step(g, st, directive, dry_run=dry_run)

    _bump_tick_gc()
    laws = {
        "captured": captured,
        "garr": garr,
        "gaps": gaps,
        "hubfill": hubfill,
        "cycle": cycle,
        "fwd": fwd,
        "attack": attack,
        "pin": pin,
        "staged": staged,
        "abort": abort,
        "spearhead": spearhead,
    }
    return _build_front_tick_report(g, enemy, stance, st, roles, directive, laws, dry_run)
