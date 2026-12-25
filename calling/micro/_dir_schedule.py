# -*- coding: utf-8 -*-
"""前线战术 Tick 调度层：多敌国派发、时钟节流门控、读档重置与纯矛头自动发现。"""
from __future__ import annotations

import time
from typing import Any

from ._dir_common import (
    _SPEARHEAD_TICK_STATE,
    _dir_hook,
    _err_text,
    _game_pid,
    _is_game_paused,
)
from ._dir_tick import (
    _run_front_tick as _orig_run_front_tick,
    _run_spearhead_only_tick as _orig_run_spearhead_only_tick,
)
from .state_io import (
    TICK_HOURS as _orig_tick_hours,
    _date_raw as _orig_date_raw,
    _game_date as _orig_game_date,
    _load_front_state as _orig_load_front_state,
    _merge_save_front_state as _orig_merge_save_front_state,
)

_CAMPAIGN_VOLATILE_KEYS = (
    "known_own_provs",
    "captured_at",
    "staging_targets",
    "staging_target",
    "staging_ticks",
)


def _discover_spearhead_enemies(g) -> set[str]:
    """同步发现 army_roles.json 中激活的 spearhead_tasks 目标敌国，兼容 Compact 纯矛头模式。"""
    enemies: set[str] = set()
    try:
        import divreserve as _dr
        for task in (_dr.get_spearhead_tasks(g, active_only=True) or ()):
            enemy = str(task.get("target_enemy") or "").upper()
            if enemy:
                enemies.add(enemy)
    except Exception:
        return set()
    return enemies


def _should_skip_by_gate(
    g,
    raw: Any,
    last: Any,
    wall_ts: Any,
    force: bool,
    dry_run: bool,
    tick_hours: int,
) -> bool:
    """按 1 游戏日周期门控执行节流；若墙钟已超 8 秒且游戏运行中则放行逃生阀防止时钟卡死。"""
    gate = bool(
        not force
        and not dry_run
        and raw is not None
        and last
        and raw >= last
        and (raw - last) < tick_hours
    )
    if not gate:
        return False
    wall_elapsed = time.time() - float(wall_ts or 0)
    if wall_elapsed >= 8.0:
        return _is_game_paused(g, default=False)
    return True


def _tick_spearhead_enemy(
    g,
    key: str,
    raw: Any,
    pid_now: Any,
    force: bool,
    dry_run: bool,
) -> dict:
    """对未注册前线指令但存在激活矛头任务的敌国执行纯矛头微操步进。"""
    sp_key = (pid_now, key)
    sp_lt = _SPEARHEAD_TICK_STATE.get(sp_key) or {}
    sp_last = sp_lt.get("raw")
    if sp_last is not None and raw is not None and raw < sp_last:
        sp_last = None
        sp_lt = {}
    tick_hours = _dir_hook("TICK_HOURS", _orig_tick_hours)
    game_date_fn = _dir_hook("_game_date", _orig_game_date)
    if _should_skip_by_gate(g, raw, sp_last, sp_lt.get("wall_ts"), force, dry_run, tick_hours):
        return {
            "enemy": key,
            "mode": "spearhead_only",
            "ok": True,
            "skipped": True,
            "hours_until_next": tick_hours - (raw - sp_last),
            "date": game_date_fn(g).get("text"),
        }
    run_sp_fn = _dir_hook("_run_spearhead_only_tick", _orig_run_spearhead_only_tick)
    try:
        res = run_sp_fn(g, key, dry_run=dry_run)
    except Exception as exc:
        res = {
            "ok": False,
            "mode": "spearhead_only",
            "enemy": key,
            "error": _err_text(exc),
            "date": game_date_fn(g).get("text"),
        }
    if not dry_run:
        _SPEARHEAD_TICK_STATE[sp_key] = {"raw": raw, "wall_ts": time.time()}
    return res


def _reset_stale_directive_if_needed(directive: dict, raw: Any, pid_now: Any) -> tuple[dict, Any]:
    """检测新游戏进程或读旧档时钟倒退，必要时清空粘性战役标记并返回重置后的 last_tick。"""
    lt = directive.get("last_tick") or {}
    last = lt.get("raw")
    last_pid = lt.get("pid")
    pid_changed = (
        last_pid is not None and pid_now is not None and int(last_pid) != int(pid_now)
    )
    clock_rewound = (not pid_changed) and (last is not None and raw is not None and raw < last)
    if not (pid_changed or clock_rewound):
        return lt, last
    directive["battleplan_drawn"] = False
    directive["air_attached"] = False
    for field in _CAMPAIGN_VOLATILE_KEYS:
        directive.pop(field, None)
    return {}, None


def _build_last_tick_record(res: dict, pid_now: Any, raw: Any) -> dict:
    """构造写回 front_directives.json 的 last_tick 审计摘要。"""
    roles = res.get("roles") or {}
    return {
        "pid": pid_now,
        "raw": raw,
        "date": res.get("date"),
        "ts": time.time(),
        "wall_ts": time.time(),
        "plugged_gaps": res.get("plugged_gaps", 0),
        "accepted_total": res.get("accepted_total", 0),
        "refused_total": res.get("refused_total", 0),
        "staged": res.get("staged", 0),
        "pinned": res.get("pinned", 0),
        "aborted": res.get("aborted", 0),
        # ok 仅表示本 tick 实际发出了至少一条命令，不应被误读为执行器死亡
        "ok": res.get("ok"),
        "divisions_seen": (
            int(roles.get("spearhead") or 0) + int(roles.get("line_holder") or 0)
        ),
        "border_provinces": res.get("border_provinces"),
        "error": res.get("error"),
    }


def _tick_directive_enemy(
    g,
    key: str,
    directive: dict,
    raw: Any,
    force: bool,
    dry_run: bool,
) -> dict:
    """对已配置前线指令的敌国执行节流检查、完整战区 tick 与 last_tick 落盘准备。"""
    pid_now = _game_pid(g)
    lt, last = _reset_stale_directive_if_needed(directive, raw, pid_now)
    tick_hours = _dir_hook("TICK_HOURS", _orig_tick_hours)
    game_date_fn = _dir_hook("_game_date", _orig_game_date)
    if _should_skip_by_gate(g, raw, last, lt.get("wall_ts"), force, dry_run, tick_hours):
        return {
            "enemy": key,
            "ok": True,
            "skipped": True,
            "hours_until_next": tick_hours - (raw - last),
            "date": game_date_fn(g).get("text"),
        }
    run_tick_fn = _dir_hook("_run_front_tick", _orig_run_front_tick)
    try:
        res = run_tick_fn(g, directive, dry_run=dry_run)
    except Exception as exc:
        res = {
            "ok": False,
            "enemy": key,
            "error": _err_text(exc),
            "date": game_date_fn(g).get("text"),
        }
    if not dry_run:
        directive["last_tick"] = _build_last_tick_record(res, pid_now, raw)
    return res


def tactical_front_tick(g, enemy_tag=None, force=False, dry_run=False):
    """驱动所有已登记前线指令与 Compact 模式下激活的 spearhead_tasks 执行战术步进。"""
    load_fn = _dir_hook("_load_front_state", _orig_load_front_state)
    st = load_fn()
    dirs = st.get("directives") or {}
    sp_enemies = _discover_spearhead_enemies(g)
    if not dirs and not sp_enemies:
        return {
            "ok": True,
            "ticks": [],
            "note": (
                "no front directive or active spearhead task; "
                "call set_spearhead_task or set_front_directive"
            ),
        }

    keys = (
        [str(enemy_tag).upper()]
        if enemy_tag
        else list(dirs) + [e for e in sorted(sp_enemies) if e not in dirs]
    )
    raw = _dir_hook("_date_raw", _orig_date_raw)(g)
    pid_now = _game_pid(g)
    out = []
    for key in keys:
        directive = dirs.get(key)
        if directive:
            out.append(_tick_directive_enemy(g, key, directive, raw, force, dry_run))
        elif key in sp_enemies:
            out.append(_tick_spearhead_enemy(g, key, raw, pid_now, force, dry_run))
        else:
            out.append({"enemy": key, "ok": False, "error": "no directive for this tag"})

    if not dry_run:
        merge_save_fn = _dir_hook("_merge_save_front_state", _orig_merge_save_front_state)
        merge_save_fn({k: dirs[k] for k in keys if k in dirs})
    game_date_fn = _dir_hook("_game_date", _orig_game_date)
    return {
        "ok": any(item.get("ok") for item in out),
        "date": game_date_fn(g).get("text"),
        "ticks": out,
    }
