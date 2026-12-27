# -*- coding: utf-8 -*-
"""外交动作命令构造与投递：宣战、造战争借口及 19 项通用多态外交动作。"""
from __future__ import annotations

import struct

from engine_abi.command import BASE_INIT

from . import constants as C
from ._facade import cw_hook
from .core import (
    _i32buf,
    alloc,
    attach_fake_vtable,
    can_exec,
    enqueue,
    fake_vtable,
    player_tag_id,
    post_drained,
)


def _wrap_diplo_cmd(game, from_id, act_ptr):
    """用 0x30 字节 CDiplomaticActionCommand 包装一个已构造的 CDiplomaticAction*。"""
    p = game.p
    cmd = cw_hook("alloc", alloc)(game, 0x30)
    blob = bytearray(0x30)
    struct.pack_into("<Q", blob, 0x00, p.base + C.VT_DIPLO_CMD)
    for off, fmt, val in BASE_INIT:
        struct.pack_into(fmt, blob, off, val)
    struct.pack_into("<i", blob, 0x24, int(from_id))
    struct.pack_into("<Q", blob, 0x28, int(act_ptr))
    p.write(cmd, bytes(blob))
    cw_hook("attach_fake_vtable", attach_fake_vtable)(game, cmd, C.VT_DIPLO_CMD)
    return cmd


def make_declare_war(game, to_id, from_id=None, wargoal=0, force=True):
    """构造 CDeclareWarAction + CDiplomaticActionCommand（不投递）。"""
    p = game.p
    if from_id is None:
        from_id = cw_hook("player_tag_id", player_tag_id)(game)
    if not from_id:
        raise RuntimeError("not in a game yet (player tag is 0)")
    _alloc = cw_hook("alloc", alloc)
    scope = _alloc(game, 0x18)
    p.write(scope, struct.pack("<QQQ", 0, C.SCOPE_MAGIC, 0))
    act = _alloc(game, 0x88)
    p.write(act, b"\0" * 0x88)
    game.call(
        p.base + C.CTOR_DECLARE_WAR,
        (act, _i32buf(game, from_id), _i32buf(game, to_id), wargoal, 1, scope),
        absolute=True, force=True,
    )
    if force:
        p.write(act + C.DECLARE_WAR_FLAG_OFF, b"\x01")
    cw_hook("fake_vtable", fake_vtable)(game, C.VT_DECLARE_WAR, size=0x280)
    cw_hook("attach_fake_vtable", attach_fake_vtable)(game, act, C.VT_DECLARE_WAR)
    return {"act": act, "cmd": _wrap_diplo_cmd(game, from_id, act), "from": from_id, "to": to_id}


def validate_declare_war(game, cmd):
    """调用引擎外交校验器（msgOut 必须为 NULL）。"""
    return game.call(game.p.base + C.FN_DIPLO_VALIDATE, (cmd, 0), absolute=True, force=True) & 0xFF


def declare_war(game, to_id, from_id=None, wargoal=0, force=True, validate=False):
    """向目标国家宣战并压入命令队列。"""
    objs = cw_hook("make_declare_war", make_declare_war)(game, to_id, from_id=from_id, wargoal=wargoal, force=force)
    valid = cw_hook("validate_declare_war", validate_declare_war)(game, objs["cmd"]) if validate else None
    if validate and not valid:
        return {"ok": False, "valid": False, "posted": 0, **objs}
    posted = cw_hook("enqueue", enqueue)(game, objs["cmd"])
    return {"ok": bool(posted), "valid": valid, "posted": posted, **objs}


def make_justify_wargoal(game, to_id, wargoal_type_ptr=0, from_id=None, force=True):
    """构造 CGenerateWarGoalAction + CDiplomaticActionCommand（不投递）。"""
    p = game.p
    if from_id is None:
        from_id = cw_hook("player_tag_id", player_tag_id)(game)
    if not from_id:
        raise RuntimeError("not in a game yet (player tag is 0)")
    act = cw_hook("alloc", alloc)(game, C.GENERATE_WARGOAL_SIZE)
    p.write(act, b"\0" * C.GENERATE_WARGOAL_SIZE)
    game.call(p.base + C.CTOR_GENERATE_WARGOAL_DEFAULT, (act,), absolute=True, force=True)
    p.write(act + 0x14, struct.pack("<iiii", int(from_id), int(from_id), int(to_id), int(to_id)))
    if wargoal_type_ptr:
        p.write(act + 0x90, struct.pack("<Q", int(wargoal_type_ptr)))
    if force:
        p.write(act + C.DECLARE_WAR_FLAG_OFF, b"\x01")
    cw_hook("fake_vtable", fake_vtable)(game, C.VT_GENERATE_WARGOAL, size=0x280)
    cw_hook("attach_fake_vtable", attach_fake_vtable)(game, act, C.VT_GENERATE_WARGOAL)
    return {"act": act, "cmd": _wrap_diplo_cmd(game, from_id, act), "from": from_id, "to": to_id}


def justify_wargoal(game, to_id, wargoal_type_ptr=0, from_id=None, force=True, seconds=2.0):
    """发起战争借口正当化并短暂推进时钟排空队列。"""
    objs = cw_hook("make_justify_wargoal", make_justify_wargoal)(game, to_id, wargoal_type_ptr, from_id, force)
    drained = cw_hook("post_drained", post_drained)(game, objs["cmd"], seconds=seconds)
    return {"ok": bool(drained["posted"]), "posted": drained["posted"], "drained": drained.get("drained"), **objs}


def diplomatic_actions_catalog():
    """纯只读列出全部支持的 19 项通用多态外交动作规格（0 注入）。"""
    return {
        k: {
            "class": v["class"],
            "desc": v["desc"],
            "vt_rva": hex(v["vt"]),
            "ctor_rva": hex(v["ctor"]),
            "size": v["size"],
        }
        for k, v in sorted(C.DIPLO_ACTION_SPECS.items())
    }


def make_diplomatic_action(game, action_key, to_id, from_id=None, force=True):
    """按通用多态外交壳子构造指定 CDiplomaticAction 子类 + CDiplomaticActionCommand。"""
    key = str(action_key or "").strip().lower()
    spec = C.DIPLO_ACTION_SPECS.get(key)
    if spec is None:
        raise ValueError("unknown diplomatic action %r (supported: %s)" % (action_key, ", ".join(sorted(C.DIPLO_ACTION_SPECS))))
    p = game.p
    if from_id is None:
        from_id = cw_hook("player_tag_id", player_tag_id)(game)
    if not from_id:
        raise RuntimeError("not in a game yet (player tag is 0)")
    size = int(spec["size"])
    act = cw_hook("alloc", alloc)(game, size)
    p.write(act, b"\0" * size)
    game.call(p.base + int(spec["ctor"]), (act,), absolute=True, force=True)
    p.write(act + 0x14, struct.pack("<iiii", int(from_id), int(from_id), int(to_id), int(to_id)))
    if force:
        p.write(act + C.DECLARE_WAR_FLAG_OFF, b"\x01")
    # 部分多态外交动作（如 4 项情报交接为 71 槽 0x238、CLendLease 为 72 槽 0x240）超过 0x230，统一按 0x280 构造
    cw_hook("fake_vtable", fake_vtable)(game, int(spec["vt"]), size=0x280)
    cw_hook("attach_fake_vtable", attach_fake_vtable)(game, act, int(spec["vt"]))
    return {
        "action": key, "class": spec["class"], "act": act,
        "cmd": _wrap_diplo_cmd(game, from_id, act), "from": int(from_id), "to": int(to_id),
    }


def send_diplomatic_action(
    game, action_key, to_id, from_id=None, *,
    dry_run=False, force=True, seconds=2.0, verify_can_execute=False,
):
    """校验并投递通用多态外交动作（dry_run=True 默认 0 注入预检）。"""
    key = str(action_key or "").strip().lower()
    spec = C.DIPLO_ACTION_SPECS.get(key)
    if spec is None:
        return {
            "ok": False, "blocked_by": "unknown_diplomatic_action",
            "error": "未知外交动作 %r" % (action_key,), "supported_actions": sorted(C.DIPLO_ACTION_SPECS),
        }
    if from_id is None:
        from_id = cw_hook("player_tag_id", player_tag_id)(game)
    if not from_id or not to_id or int(from_id) == int(to_id):
        return {
            "ok": False, "blocked_by": "invalid_country_pair",
            "error": "无效的源/目标国家 tag_id: from=%r to=%r" % (from_id, to_id),
        }
    if dry_run and not verify_can_execute:
        return {
            "ok": True, "action": key, "class": spec["class"], "desc": spec["desc"],
            "from": int(from_id), "to": int(to_id), "dry_run": True,
            "note": "dry_run=True（0 注入）：参数与多态动作规格预检通过。",
        }
    return _execute_diplomatic_action(game, key, spec, from_id, to_id, dry_run, force, seconds)


def _execute_diplomatic_action(game, key, spec, from_id, to_id, dry_run, force, seconds):
    """附着进程、调用 CanExecute 并在非 dry_run 时排空投递多态外交动作。"""
    own = game._inj is None
    if own:
        game.attach()
    try:
        objs = cw_hook("make_diplomatic_action", make_diplomatic_action)(game, key, to_id, from_id=from_id, force=force)
        can_ok = bool(cw_hook("can_exec", can_exec)(game, objs["cmd"], C.FN_DIPLO_VALIDATE))
        out = {
            "action": key, "class": spec["class"], "desc": spec["desc"],
            "act": hex(objs["act"]), "cmd": hex(objs["cmd"]),
            "from": objs["from"], "to": objs["to"], "can_execute": can_ok, "dry_run": bool(dry_run),
        }
        if dry_run:
            out["ok"] = can_ok
            out["error"] = "" if can_ok else "CDiplomaticActionCommand::CanExecute refused"
            return out
        if not can_ok:
            out["ok"] = False
            out["error"] = "CDiplomaticActionCommand::CanExecute refused (%s)" % spec["class"]
            return out
        drained = cw_hook("post_drained", post_drained)(game, objs["cmd"], seconds=seconds)
        out["posted"], out["drained"] = drained.get("posted"), drained.get("drained")
        out["ok"] = bool(drained.get("posted"))
        if not out["ok"]:
            out["error"] = "Post refused diplomatic action %s" % key
        return out
    finally:
        if own:
            game.detach()
