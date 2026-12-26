# -*- coding: utf-8 -*-
"""内政、科研、基建、顾问、大宗派与游戏调速命令构造与投递。"""
from __future__ import annotations

import struct
import time as _t

import offsets as O
from engine_abi.version_gate import ensure_live_version as _ensure_live_version

from . import constants as C
from ._facade import cw_hook
from .core import (
    _tag_block,
    alloc,
    attach_fake_vtable,
    build_by_vt,
    can_exec,
    enqueue,
    player_tag_id,
    post_drained,
)


def make_national_focus(game, focus_ptr, tag_id):
    """构造 CSetNationalFocusCommand。"""
    p = game.p
    cmd = cw_hook("alloc", alloc)(game, 0x40)
    tagp = _tag_block(game, tag_id)
    game.call(p.base + C.CTOR_SET_NATIONAL_FOCUS, (cmd, tagp, focus_ptr), absolute=True, force=True)
    if p.u64(cmd) != p.base + C.VT_SET_NATIONAL_FOCUS or p.i32(cmd + 0x28) != tag_id:
        raise RuntimeError(
            "CSetNationalFocusCommand ctor did not produce the expected object (vptr=%#x tag=%d)"
            % (p.u64(cmd), p.i32(cmd + 0x28))
        )
    cw_hook("attach_fake_vtable", attach_fake_vtable)(game, cmd, C.VT_SET_NATIONAL_FOCUS)
    return cmd


def set_national_focus(game, focus_ptr, tag_id=None):
    """选定国家焦点并投递队列。"""
    try:
        cur = game.current_focus()
    except Exception:
        cur = None
    if isinstance(cur, dict) and cur.get("ptr") == focus_ptr:
        return {"ok": False, "posted": 0, "reason": "focus already selected"}
    if tag_id is None:
        tag_id = int(game.player_tag_id())
    cmd = cw_hook("make_national_focus", make_national_focus)(game, focus_ptr, tag_id)
    ok = cw_hook("enqueue", enqueue)(game, cmd)
    return {"ok": bool(ok), "cmd": cmd, "posted": ok}


def make_drop_national_focus(game, tag_id):
    """构造 CDropCurrentNationalFocusCommand。"""
    p = game.p
    cmd = cw_hook("alloc", alloc)(game, C.SIZE_DROP_NATIONAL_FOCUS)
    tagp = _tag_block(game, tag_id)
    game.call(p.base + C.CTOR_DROP_NATIONAL_FOCUS, (cmd, tagp), absolute=True, force=True)
    got_vt, got_tag = p.u64(cmd), p.i32(cmd + 0x28)
    if got_vt != p.base + C.VT_DROP_NATIONAL_FOCUS or got_tag != tag_id:
        raise RuntimeError(
            "CDropCurrentNationalFocusCommand ctor did not produce the expected object (vptr=%#x tag=%d)"
            % (got_vt, got_tag)
        )
    cw_hook("attach_fake_vtable", attach_fake_vtable)(game, cmd, C.VT_DROP_NATIONAL_FOCUS)
    return cmd


def drop_national_focus(game, tag_id=None):
    """取消当前进行中的国家焦点。"""
    if tag_id is None:
        tag_id = int(game.player_tag_id())
    if not tag_id:
        raise RuntimeError("not in a game yet (player tag is 0)")
    cur = game.current_focus()
    if not cur:
        return {"ok": False, "posted": 0, "reason": "no focus in progress"}
    cmd = cw_hook("make_drop_national_focus", make_drop_national_focus)(game, tag_id)
    ok = cw_hook("enqueue", enqueue)(game, cmd)
    return {"ok": bool(ok), "cmd": cmd, "posted": ok, "was": cur.get("key")}


def make_research(game, tech_ptr, slot, tag_id, flags=(0, 0, 0)):
    """手工按 ctor 布局构造 CSetResearchCommand。"""
    p = game.p
    cmd = cw_hook("alloc", alloc)(game, 0x40)
    blob = bytearray(0x40)
    struct.pack_into("<Q", blob, 0x00, p.base + C.VT_SET_RESEARCH)
    blob[0x08] = 0
    struct.pack_into("<i", blob, 0x0C, -1)
    struct.pack_into("<Q", blob, 0x10, 0)
    struct.pack_into("<I", blob, 0x18, 0xFFFF)
    struct.pack_into("<Q", blob, 0x1C, 0)
    struct.pack_into("<i", blob, 0x28, int(tag_id))
    struct.pack_into("<Q", blob, 0x30, int(tech_ptr))
    struct.pack_into("<i", blob, 0x38, int(slot))
    blob[0x3C], blob[0x3D], blob[0x3E] = flags[0] & 0xFF, flags[1] & 0xFF, flags[2] & 0xFF
    p.write(cmd, bytes(blob))
    cw_hook("attach_fake_vtable", attach_fake_vtable)(game, cmd, C.VT_SET_RESEARCH)
    return cmd


def set_research(game, tech_ptr, slot, tag_id=None, check=True):
    """在指定科研槽启动科技研发（入参必须为 CTechnologyTemplate*）。"""
    if tag_id is None:
        tag_id = int(game.player_tag_id())
    cmd = cw_hook("make_research", make_research)(game, tech_ptr, slot, tag_id)
    can = None
    if check:
        can = cw_hook("can_exec", can_exec)(game, cmd, C.CANEXEC_SET_RESEARCH)
        if not can:
            return {
                "ok": False, "cmd": cmd, "posted": 0, "can_execute": False,
                "error": "CSetResearchCommand::CanExecute refused",
            }
    r = cw_hook("post_drained", post_drained)(game, cmd)
    return {
        "ok": bool(r.get("posted")), "cmd": cmd, "posted": r.get("posted"),
        "drained": r.get("drained"), "can_execute": can,
    }


def make_add_construction(game, state_id, building_type_id, level=1, priority=2, type_field=None):
    """构造 0x50 字节 CAddConstructionCommand（cmd+0x28 为目标国家 tag_id）。"""
    p = game.p
    if type_field is None:
        tid = int(cw_hook("player_tag_id", player_tag_id)(game) or 0)
        if tid <= 0:
            raise RuntimeError("not in a game yet (player tag_id is 0)")
    else:
        tid = int(type_field)
        if tid <= 0:
            raise ValueError("invalid country tag_id for CAddConstructionCommand: %r" % (type_field,))
    cmd = cw_hook("alloc", alloc)(game, 0x50)
    c = bytearray(0x50)
    struct.pack_into("<Q", c, 0x00, p.base + C.VT_ADD_CONSTRUCTION)
    struct.pack_into("<i", c, 0x0C, -1)
    struct.pack_into("<I", c, 0x18, 0xFFFF)
    struct.pack_into("<i", c, 0x28, tid)
    struct.pack_into("<Q", c, 0x30, p.base + C.VT_BUILDING_REF)
    struct.pack_into("<i", c, 0x38, int(state_id))
    struct.pack_into("<i", c, 0x3C, int(building_type_id))
    struct.pack_into("<i", c, 0x40, 0)
    struct.pack_into("<i", c, 0x48, int(level))
    c[0x4C] = int(priority) & 0xFF
    p.write(cmd, bytes(c))
    cw_hook("attach_fake_vtable", attach_fake_vtable)(game, cmd, C.VT_ADD_CONSTRUCTION)
    return cmd


def add_construction(game, state_id, building_type_id, level=1, priority=2, drain=False, tag_id=None):
    """向建造队列添加建筑；drain=True 时暂停态也会立刻排空消费。"""
    cmd = cw_hook("make_add_construction", make_add_construction)(
        game, state_id, building_type_id, level, priority, type_field=tag_id
    )
    if drain:
        res = cw_hook("post_drained", post_drained)(game, cmd)
        res.update(ok=bool(res.get("posted")), cmd=cmd)
        return res
    ok = cw_hook("enqueue", enqueue)(game, cmd)
    return {"ok": bool(ok), "cmd": cmd, "posted": ok}


def make_add_advisor(game, packed_handle, slot):
    """构造 CAddAdvisorCommand（按 MSVC std::string SSO/堆串布局装配）。"""
    name = slot.encode("utf-8") if isinstance(slot, str) else bytes(slot)
    if not name:
        raise ValueError("advisor slot name is empty")
    if len(name) <= 15:
        str_fields = [(0x30, "16s", name.ljust(16, b"\0")), (0x40, "<Q", len(name)), (0x48, "<Q", 15)]
    else:
        data = cw_hook("alloc", alloc)(game, len(name) + 1)
        game.p.write(data, name + b"\0")
        str_fields = [(0x30, "<Q", data), (0x40, "<Q", len(name)), (0x48, "<Q", len(name))]
    return cw_hook("build_by_vt", build_by_vt)(
        game, C.VT_ADD_ADVISOR, C.ADD_ADVISOR_SIZE,
        [(0x28, "<Q", int(packed_handle) & 0xFFFFFFFFFFFFFFFF)] + str_fields,
    )


def make_unlock_doctrine(game, doctrine_ptr, tag_id=None):
    """构造 CUnlockGrandDoctrineCommand。"""
    if tag_id is None:
        tag_id = cw_hook("player_tag_id", player_tag_id)(game)
    return cw_hook("build_by_vt", build_by_vt)(
        game, C.VT_UNLOCK_DOCTRINE, C.UNLOCK_DOCTRINE_SIZE,
        [(0x28, "<Q", int(doctrine_ptr) & 0xFFFFFFFFFFFFFFFF), (0x30, "<i", int(tag_id))],
    )


def can_unlock_doctrine(game, doctrine_ptr, tag_id=None):
    """调用引擎 CanExecute 判断大宗派当前是否可解锁。"""
    if tag_id is None:
        tag_id = cw_hook("player_tag_id", player_tag_id)(game)
    cmd = cw_hook("make_unlock_doctrine", make_unlock_doctrine)(game, doctrine_ptr, tag_id)
    try:
        return bool(game.call(game.p.base + C.CANEXEC_UNLOCK_DOCTRINE, (cmd, 0), absolute=True, force=True) & 0xFF)
    except Exception:
        return None


def can_add_advisor(game, packed_handle, slot):
    """调用引擎 CanExecute 判断顾问当前是否可雇佣。"""
    cmd = cw_hook("make_add_advisor", make_add_advisor)(game, packed_handle, slot)
    try:
        return bool(game.call(game.p.base + C.CANEXEC_ADD_ADVISOR, (cmd, 0), absolute=True, force=True) & 0xFF)
    except Exception:
        return None


def game_speed_seconds(game):
    """读取引擎 NGame::GAME_SPEED_SECONDS（每小时对应真实秒数，5 档 float）。"""
    p = game.p
    rva = getattr(O, "G_GAME_SPEED_SECONDS", None)
    if rva:
        try:
            arr_ptr = p.u64(p.base + rva)
            arr_sz = p.i32(p.base + rva + 0x0C)
            if 0x10000 < arr_ptr < 0x7F0000000000 and 1 <= arr_sz <= 16:
                vals = struct.unpack("<%df" % arr_sz, p.read(arr_ptr, 4 * arr_sz))
                if all(0.0 <= v <= 60.0 for v in vals):
                    return tuple(round(float(v), 4) for v in vals)
        except Exception:
            pass
    return C._DEFAULT_SPEED_SECONDS


def get_game_speed(game):
    """纯只读获取当前引擎速度档位（CCurrentGameState+0x4BC，范围 0..4）。"""
    p = game.p
    gs = p.u64(p.base + O.G_GAMESTATE)
    if not gs:
        return None
    return int(p.i32(gs + getattr(O, "GS_GAME_SPEED", 0x4BC)))


def _effective_max_engine_speed(allow_max_speed=None):
    """解析当前允许的最高引擎速度档位（默认 4=UI 5 速；allow_max_speed=False 钳至 3=UI 4 速）。"""
    if allow_max_speed is True:
        return 4
    if allow_max_speed is False:
        return 3
    return int(C.MAX_TOOL_ENGINE_SPEED)


def make_set_game_speed(game, speed, allow_max_speed=None):
    """构造 CSetGameSpeedCommand（默认支持 0..4 / UI 1..5 速，超 4 钳位至最高合法档）。"""
    speed = int(speed)
    if not 0 <= speed <= 5:
        raise ValueError("speed must be between 0 and 5")
    engine_speed = min(speed, _effective_max_engine_speed(allow_max_speed))
    return cw_hook("build_by_vt", build_by_vt)(
        game, C.VT_SET_GAME_SPEED, C.SIZE_SET_GAME_SPEED, [(0x28, "<i", engine_speed)]
    )


def _apply_speed_write(game, gs, off, requested, engine_speed, speed_before, use_command):
    """执行调速写入（命令队列或直写），返回 (early_err_dict, method, posted, cmd_error)。"""
    if not use_command:
        game.p.write(gs + off, struct.pack("<i", engine_speed))
        return None, "gamestate_direct", 0, None
    cmd = cw_hook("make_set_game_speed", make_set_game_speed)(game, engine_speed)
    if not cw_hook("can_exec", can_exec)(game, cmd, C.CANEXEC_SET_GAME_SPEED):
        return {
            "ok": False, "verified": False, "method": "command", "requested": requested,
            "speed": engine_speed, "ui_speed": engine_speed + 1, "speed_before": speed_before,
            "speed_after": speed_before, "can_execute": False, "posted": 0,
            "error": "CSetGameSpeedCommand::CanExecute refused",
        }, "command", 0, None
    dr = cw_hook("post_drained", post_drained)(game, cmd)
    posted = int(bool(dr.get("posted")))
    return None, "command", posted, (None if posted else "CSetGameSpeedCommand failed to post")


def _read_paused_flag(game):
    """纯 C-L0 读取游戏暂停态（若 session / calling.session 已加载则兼容其 is_paused 猴补丁）。"""
    import sys as _sys
    sess_mod = _sys.modules.get("session") or _sys.modules.get("calling.session")
    if sess_mod is not None and callable(getattr(sess_mod, "is_paused", None)):
        return bool(sess_mod.is_paused(game))
    p = game.p
    idl = p.u64(p.base + O.G_IDLER)
    if not idl:
        return None
    addr = idl + O.SESSION_IDLER_PAUSED
    raw = p.u8(addr) if hasattr(p, "u8") else p.read(addr, 1)[0]
    return bool(raw)


def _sample_live_clock_rate(game, was_paused, m_sec):
    """在指定秒数窗口内实测游戏时钟推进速率（天/秒），结束后恢复暂停态。"""
    p = game.p
    idl, temp_unpaused = 0, False
    try:
        if was_paused:
            idl = p.u64(p.base + O.G_IDLER)
            if idl:
                p.write(idl + O.SESSION_IDLER_PAUSED, b"\x00")
                temp_unpaused = True
                _t.sleep(0.05)
        h0, t0 = int(game.date_raw()), _t.monotonic()
        _t.sleep(m_sec)
        h1, dt = int(game.date_raw()), _t.monotonic() - t0
        hours = int(h1 - h0)
        return round((hours / 24.0) / max(dt, 1e-6), 4), hours, round(dt, 3), "memory_and_clock", None
    except Exception as e:
        return None, None, None, "memory_readback", "clock measurement error: %s" % e
    finally:
        if temp_unpaused and idl:
            try:
                p.write(idl + O.SESSION_IDLER_PAUSED, b"\x01")
            except Exception as _pe:
                import diag as _diag
                _diag.warn("cmdwin.set_game_speed.restore_pause", _pe)


def _format_speed_response(
    requested, engine_speed, speed_before, speed_after, mem_ok, method, posted,
    sec_per_hour, was_paused, measure_tuple, cmd_error, max_engine_speed=None,
):
    """组装 set_game_speed 的结构化回执字典（含 speed_cap_mode / speed_note / 钳位说明）。"""
    cap_spd = int(C.MAX_TOOL_ENGINE_SPEED if max_engine_speed is None else max_engine_speed)
    clamped = (engine_speed != requested)
    theo_dps = (round(1.0 / (sec_per_hour * 24.0), 4) if (sec_per_hour and sec_per_hour > 0) else None)
    m_rate, m_hours, m_sec_act, verify_mode, measure_note = measure_tuple
    out = {
        "ok": bool(mem_ok), "verified": bool(mem_ok), "verify_mode": verify_mode, "method": method,
        "requested": requested, "speed": speed_after, "engine_speed": engine_speed,
        "ui_speed": speed_after + 1 if 0 <= speed_after <= 4 else None,
        "max_engine_speed": cap_spd, "max_ui_speed": cap_spd + 1,
        "clamped": clamped, "speed_before": speed_before, "speed_after": speed_after,
        "changed": speed_after != speed_before, "seconds_per_hour": sec_per_hour,
        "speed_cap_mode": ("unlimited" if sec_per_hour == 0.0 else "fixed_interval") if sec_per_hour is not None else None,
        "theoretical_days_per_second": theo_dps, "paused": was_paused, "measured_rate": m_rate,
        "measured_hours": m_hours, "measured_seconds": m_sec_act, "posted": posted,
    }
    if sec_per_hour == 0.0:
        out["speed_note"] = (
            "UI speed 5 (engine_speed=4) runs uncapped (seconds_per_hour=0.0 in NGame::GAME_SPEED_SECONDS), "
            "so theoretical_days_per_second is null and measured_rate reflects actual CPU speed."
        )
    elif clamped:
        out["speed_note"] = (
            "Speed cap enforced: max allowed is UI speed %d (engine_speed=%d)."
            % (cap_spd + 1, cap_spd)
        )
        out["note"] = (
            "tool max game speed is capped at engine speed %d (UI speed %d); requested %d clamped to %d"
            % (cap_spd, cap_spd + 1, requested, engine_speed)
        )
    if measure_note:
        out["measure_note"] = measure_note
    if not mem_ok:
        out["error"] = cmd_error or ("wrote CCurrentGameState+0x4BC=%d but read back %d" % (engine_speed, speed_after))
    return out


def set_game_speed(game, speed, measure_seconds=None, use_command=False, allow_max_speed=None):
    """设置游戏速度（默认支持 0..4 / UI 1..5 速），回读验证并按需采样真实日推进速率。"""
    requested = int(speed)
    if not 0 <= requested <= 5:
        raise ValueError("speed must be between 0 and 5")
    cap_spd = _effective_max_engine_speed(allow_max_speed)
    engine_speed = min(requested, cap_spd)
    p = game.p
    cw_hook("_ensure_live_version", _ensure_live_version)(game, only_if_live=True)
    gs = p.u64(p.base + O.G_GAMESTATE)
    if not gs:
        return {
            "ok": False, "verified": False, "requested": requested, "speed": engine_speed,
            "ui_speed": engine_speed + 1, "max_engine_speed": cap_spd,
            "max_ui_speed": cap_spd + 1, "error": "no CCurrentGameState (not in a game yet)",
        }

    off = getattr(O, "GS_GAME_SPEED", 0x4BC)
    speed_before = int(p.i32(gs + off))
    early, method, posted, cmd_error = _apply_speed_write(
        game, gs, off, requested, engine_speed, speed_before, use_command
    )
    if early is not None:
        return early

    _t.sleep(0.08)
    speed_after = int(p.i32(gs + off))
    mem_ok = (speed_after == engine_speed) and (cmd_error is None)
    tbl = cw_hook("game_speed_seconds", game_speed_seconds)(game)
    sec_per_hour = tbl[engine_speed] if 0 <= engine_speed < len(tbl) else None

    try:
        was_paused = _read_paused_flag(game)
    except Exception:
        was_paused = None
    m_sec = (2.2 if (mem_ok and was_paused is False) else 0.0) if measure_seconds is None else max(0.0, min(float(measure_seconds), 20.0))

    if mem_ok and m_sec > 0.0:
        measure_tuple = _sample_live_clock_rate(game, was_paused, m_sec)
    elif mem_ok and was_paused:
        note = "game is paused; speed verified via CCurrentGameState+0x4BC readback without advancing the clock (pass measure_seconds>0 or unpause to sample live days/sec)"
        measure_tuple = (None, None, None, "memory_readback", note)
    else:
        measure_tuple = (None, None, None, "memory_readback", None)

    return _format_speed_response(
        requested, engine_speed, speed_before, speed_after, mem_ok, method, posted,
        sec_per_hour, was_paused, measure_tuple, cmd_error, max_engine_speed=cap_spd,
    )
