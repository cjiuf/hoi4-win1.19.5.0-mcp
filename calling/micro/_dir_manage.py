# -*- coding: utf-8 -*-
"""前线战区指令生命周期管理：设置、清除、状态查询与 frontd 实时唤醒确认。"""
from __future__ import annotations

from typing import Any

from ._dir_common import _dir_hook, _err_text, _game_pid
from .state_io import (
    FRONT_STANCES as _orig_front_stances,
    FRONT_STATE_PATH as _orig_front_state_path,
    _date_raw as _orig_date_raw,
    _game_date as _orig_game_date,
    _load_front_state as _orig_load_front_state,
    _now_text as _orig_now_text,
    _save_front_state as _orig_save_front_state,
)


def _resolve_enemy_tag(g, enemy_tag) -> str:
    """规范化敌国代码；当传入 AUTO/?/空字符串时自动取首个当前交战敌国。"""
    resolved = str(enemy_tag or "").upper()
    if resolved not in ("AUTO", "?", ""):
        return resolved
    try:
        import combat
        tags = combat.enemy_tags(g)
        return (tags[0] if tags else "").upper()
    except Exception:
        return ""


def _build_directive_record(
    g,
    enemy_tag: str,
    stance: str,
    priority_provinces,
    priority_states,
    min_garrison,
    battleplan,
    armies,
    prev: dict,
) -> dict:
    """构造持久化指令记录，并继承已存在的战线绘制/空军挂载状态避免重复下令。"""
    now_fn = _dir_hook("_now_text", _orig_now_text)
    game_date_fn = _dir_hook("_game_date", _orig_game_date)
    rec = {
        "enemy_tag": enemy_tag,
        "stance": stance,
        "priority_provinces": [int(x) for x in (priority_provinces or [])],
        "priority_states": [int(x) for x in (priority_states or [])],
        "min_garrison": max(1, min(2, int(min_garrison or 1))),
        "battleplan": bool(battleplan),
        "armies": [str(x) for x in armies] if armies else None,
        "updated": now_fn(),
        "date": game_date_fn(g).get("text"),
        "last_tick": prev.get("last_tick"),
    }
    if prev.get("battleplan_drawn"):
        rec["battleplan_drawn"] = prev.get("battleplan_drawn")
        rec["battleplan_result"] = prev.get("battleplan_result")
    if prev.get("air_attached"):
        rec["air_attached"] = True
        rec["air_attach_result"] = prev.get("air_attach_result")
    return rec


def _maybe_deploy_to_border(g, enemy_tag: str, stance: str, deploy, tag) -> dict | None:
    """按 deploy 参数（prepare 姿态默认开启）触发一次边境部署。"""
    should_deploy = (stance == "prepare") if deploy is None else bool(deploy)
    if not should_deploy:
        return None
    try:
        from . import pathing as _pathing
        return _pathing.deploy_to_border(g, enemy_tag, tag=tag)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _kick_frontd_worker(g) -> tuple[dict, dict]:
    """立即在当前线程触发一次 frontd.kick，并拉取后台 worker 心跳状态。"""
    arm = {"ok": False, "error": "not attempted"}
    try:
        import frontd
        arm = frontd.kick(g, force=True)
        worker = frontd.status()
    except Exception as exc:
        worker = {"error": _err_text(exc)}
    return arm, worker


def set_front_directive(
    g,
    enemy_tag,
    stance="balanced_attack",
    priority_provinces=None,
    priority_states=None,
    min_garrison=1,
    deploy=None,
    tag=None,
    battleplan=True,
    armies=None,
):
    """存储对指定敌国的战区战役指令，按需先行向边境部署并立即触发一次实战 tick 验证生效。

    默认 `battleplan=True` 会在首次战术 tick 为可用集团军绘制原生前线与进攻线，
    不抽调其他战线守军；传 `battleplan=False` 则切换为纯微操 tick。
    """
    stances = _dir_hook("FRONT_STANCES", _orig_front_stances)
    stance = str(stance or "balanced_attack").lower()
    if stance not in stances:
        return {"ok": False, "error": "stance must be one of %s" % (stances,)}
    enemy_tag = _resolve_enemy_tag(g, enemy_tag)
    if not enemy_tag:
        return {"ok": False, "error": "no enemy tag (pass enemy_tag or start a war first)"}

    load_fn = _dir_hook("_load_front_state", _orig_load_front_state)
    save_fn = _dir_hook("_save_front_state", _orig_save_front_state)
    st = load_fn()
    prev = st["directives"].get(enemy_tag) or {}
    rec = _build_directive_record(
        g, enemy_tag, stance, priority_provinces, priority_states,
        min_garrison, battleplan, armies, prev,
    )
    st["directives"][enemy_tag] = rec
    save_fn(st)
    _maybe_deploy_to_border(g, enemy_tag, stance, deploy, tag)

    arm, worker = _kick_frontd_worker(g)
    st2 = load_fn()
    rec2 = (st2.get("directives") or {}).get(enemy_tag) or {}
    lt = rec2.get("last_tick") or {}
    pid_now = _game_pid(g)
    armed = bool(lt and (lt.get("pid") in (None, pid_now)))
    state_path = _dir_hook("FRONT_STATE_PATH", _orig_front_state_path)
    return {
        "ok": True,
        "directive": rec2 or rec,
        "armed": armed,
        "arm_attempt": arm,
        "worker": worker,
        "last_tick": lt or None,
        "divisions_seen": lt.get("divisions_seen") if lt else None,
        "stored_at": state_path,
        "note": (
            None
            if armed
            else "directive stored but NO tactical tick has run: nothing is "
                 "driving the army yet. Check `worker.alive`; if it is false the "
                 "frontd thread is not running in any MCP server process."
        ),
    }


def clear_front_directive(enemy_tag=None):
    """清除指定敌国或全部已存储的前线战区指令。"""
    load_fn = _dir_hook("_load_front_state", _orig_load_front_state)
    save_fn = _dir_hook("_save_front_state", _orig_save_front_state)
    st = load_fn()
    if enemy_tag:
        st["directives"].pop(str(enemy_tag).upper(), None)
    else:
        st["directives"] = {}
    save_fn(st)
    return {"ok": True, "directives": sorted(st["directives"])}


def _compute_hours_since_tick(g, last_tick: dict) -> tuple[Any, Any]:
    """计算距上次 tick 经过的游戏小时数；若时钟读数倒退则返回告警信息。"""
    if g is None or not last_tick.get("raw"):
        return None, None
    try:
        cur_raw = _dir_hook("_date_raw", _orig_date_raw)(g)
        if cur_raw is None:
            return None, None
        delta = cur_raw - last_tick["raw"]
    except Exception:
        return None, None
    if delta < 0:
        return None, "clock reads %d game hours EARLIER than the last tick" % delta
    return delta, None


def _format_directive_row(g, directive: dict, pid_now: Any) -> dict:
    """补充单条战区指令的实时运行态、时钟偏移与是否已对当前游戏进程生效。"""
    row = dict(directive)
    lt = row.get("last_tick") or {}
    hours, warning = _compute_hours_since_tick(g, lt)
    row["hours_since_tick"] = hours
    if warning is not None:
        row["clock_warning"] = warning

    row["ticked"] = bool(lt)
    row["tick_pid_matches"] = bool(lt and (lt.get("pid") in (None, pid_now)))
    row["armed"] = bool(lt and row["tick_pid_matches"])
    row["tick_did_orders"] = lt.get("ok") if lt else None
    row["divisions_seen"] = lt.get("divisions_seen") if lt else None
    if not lt:
        row["armed_reason"] = "last_tick is null: the directive has never run"
    elif not row["tick_pid_matches"]:
        row["armed_reason"] = (
            "last_tick is from game pid %s, current pid is %s" % (lt.get("pid"), pid_now)
        )
    else:
        row["armed_reason"] = None
    return row


def _query_frontd_status() -> dict:
    """安全读取后台 frontd 线程心跳摘要。"""
    try:
        import frontd
        return frontd.status()
    except Exception as exc:
        return {"error": _err_text(exc)}


def front_directives(g=None):
    """查询全部前线指令及其真实生效状态（是否被当前进程 tick 驱动、frontd 是否存活）。"""
    st = _dir_hook("_load_front_state", _orig_load_front_state)()
    pid_now = _game_pid(g) if g is not None else None
    out = [_format_directive_row(g, d, pid_now) for d in st["directives"].values()]
    worker = _query_frontd_status()
    state_path = _dir_hook("FRONT_STATE_PATH", _orig_front_state_path)
    res = {
        "ok": True,
        "count": len(out),
        "directives": out,
        "armed_count": sum(1 for row in out if row["armed"]),
        "worker": worker,
        "state_path": state_path,
    }
    if out and not res["armed_count"]:
        res["warning"] = (
            "no armed directive: %d stored, none ticked. "
            "The army is NOT being commanded." % len(out)
        )
    elif out and not worker.get("alive"):
        res["warning"] = (
            "directives are armed but the frontd worker is not alive "
            "(heartbeat %s s old): nothing will tick them."
            % worker.get("heartbeat_age_s")
        )
    return res
