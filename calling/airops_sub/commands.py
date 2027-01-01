# -*- coding: utf-8 -*-
"""空军联队选择器与引擎命令构造/校验/投递模块。"""
from __future__ import annotations

import struct

from . import constants as C
from . import wings_read as WR
from session_state import make_facade_hook as _mk_facade_hook
air_hook = _mk_facade_hook(("airops_win", "calling.airops_win"))
_WING_TYPE_ALIASES = {
    "fighters": "fighter",
    "bombers": "tac_bomber",
    "tactical": "tac_bomber",
    "naval_bomber": "nav_bomber",
    "transport": "transport_plane",
    "transports": "transport_plane",
    "close_air_support": "cas",
}


def _hv(row):
    """将联队字典中的十六进制句柄字符串转为整数。"""
    return int(row["handle"], 16)


def _resolve_wing_token(tok, rows, by_ptr, by_handle):
    """解析单个联队选择器词元（指针、句柄、64 位打包句柄或联队整数 ID）。"""
    if tok in by_ptr:
        return by_ptr[tok]["id"], _hv(by_ptr[tok])
    if tok in by_handle:
        return by_handle[tok]["id"], _hv(by_handle[tok])
    v = int(tok, 0) if tok.startswith("0x") else int(tok)
    if v > 0xFFFFFFFF:
        hk = hex(v)
        if hk not in by_handle:
            raise ValueError("wing handle %s is not one of the player's wings" % hk)
        return by_handle[hk]["id"], v
    hit = [r for r in rows if r["id"] == v]
    if not hit:
        raise ValueError(
            "wing id %d is not one of the player's wings (ids %s)"
            % (v, [r["id"] for r in rows])
        )
    return v, _hv(hit[0])


def select_wings(g, spec, tag=None):
    """将联队选择器解析为玩家空军联队的 `[(id, packed_handle)]` 列表。

    支持格式（大小写不敏感）：
      - `"3"` / `3` / `"0x..."`：单支联队 ID、打包句柄或原始指针
      - `"1,2,3"` / `[1, 2, 3]`：多支联队集合
      - `"fighter"` / `"fighters"` / `"transport"` / `"transport_plane"`：按机型筛选
      - `"all"` / `"*"` / `""`：玩家全部联队
    """
    ger = air_hook("german_wings", WR.german_wings)(g, tag=tag)
    if not ger.get("ok"):
        raise ValueError(ger.get("error") or "no player air-wing block")
    rows = ger["wings"]

    if isinstance(spec, (list, tuple)):
        spec = ",".join(str(x) for x in spec)
    s = str(spec).strip().lower()
    if s in ("all", "*", ""):
        return [(r["id"], _hv(r)) for r in rows]
    s = _WING_TYPE_ALIASES.get(s, s)
    if s in {r["type"] for r in rows}:
        return [(r["id"], _hv(r)) for r in rows if r["type"] == s]

    by_ptr = {r["ptr"].lower(): r for r in rows}
    by_handle = {r["handle"].lower(): r for r in rows}
    out = []
    for raw_tok in s.replace(";", ",").split(","):
        tok = raw_tok.strip()
        if tok:
            out.append(_resolve_wing_token(tok, rows, by_ptr, by_handle))
    return out


# ------------------------------------------------------------- 命令构造原语
def _handle_array_block(game, handles, cap_pad=0):
    """在游戏堆分配 8 字节打包 `{type, id}` 句柄数组并返回 `(data_ptr, count)`。"""
    import cmdwin
    p = game.p
    handles = [int(h) & 0xFFFFFFFFFFFFFFFF for h in handles]
    n = len(handles)
    if not n:
        return 0, 0
    data = cmdwin.alloc(game, 8 * (n + cap_pad))
    p.write(data, b"".join(struct.pack("<Q", h) for h in handles))
    return data, n


def _array_fields(game, off, handles):
    """构造描述位于命令偏移 `off` 处的 `CPdxArray` 字段三元组列表。"""
    import offsets_win as W
    data, n = air_hook("_handle_array_block", _handle_array_block)(game, handles)
    return [
        (off, "<Q", data),
        (off + 8, "<i", n),
        (off + 0xC, "<i", n),
        (off + 0x10, "<Q", game.p.base + W.G_DEFAULT_ALLOC),
    ]


def make_attach(game, wing_handles, army_handle):
    """构造 `CAttachAirWingToArmyCommand`（纯按虚表填充，不调用构造器）。"""
    import cmdwin
    fields = _array_fields(game, 0x28, wing_handles)
    fields.append((0x40, "<Q", int(army_handle) & 0xFFFFFFFFFFFFFFFF))
    vt = air_hook("VT_ATTACH", C.VT_ATTACH)
    size = air_hook("SIZE_ATTACH", C.SIZE_ATTACH)
    return cmdwin.build_by_vt(game, vt, size, fields)


def make_set_mission(game, wing_handles, mission_mask, flag1=1, flag2=1):
    """构造 `CStratAirSetMissionCommand`（纯按虚表填充，不调用构造器）。"""
    import cmdwin
    fields = _array_fields(game, 0x28, wing_handles)
    fields += [
        (0x40, "<i", int(mission_mask)),
        (0x44, "<B", int(bool(flag1)) & 0xFF),
        (0x45, "<B", int(bool(flag2)) & 0xFF),
        (0x46, "<B", 0),
    ]
    vt = air_hook("VT_SET_MISSION", C.VT_SET_MISSION)
    size = air_hook("SIZE_SET_MISSION", C.SIZE_SET_MISSION)
    return cmdwin.build_by_vt(game, vt, size, fields)


def make_transfer(game, wing_handle, airbase_handle=0, to_reserve=False,
                  keep_army=False, region_id=0, mission_mask=0):
    """构造 `CStratAirTransferCommand`（72 字节纯标量平铺结构体，经 PE 1.19.5.0 完整反汇编实证）。

    字段映射：
      +0x28 u64  wing_handle (type 69)
      +0x30 u64  target_airbase_handle (type 65; to_reserve=True 时可为 0)
      +0x38 u8   to_reserve (0=转场到目标机场, 1=解散回后备机库)
      +0x39 u8   keep_army_attachment (0=自动脱离集团军挂靠)
      +0x3C i32  target_strategic_region_id (0=不改空域)
      +0x40 i32  target_mission_mask (0=不改任务)
    """
    import cmdwin
    if not to_reserve and not int(airbase_handle or 0):
        raise ValueError(
            "CStratAirTransferCommand requires non-zero airbase_handle when to_reserve=False"
        )
    fields = [
        (0x28, "<Q", int(wing_handle) & 0xFFFFFFFFFFFFFFFF),
        (0x30, "<Q", int(airbase_handle or 0) & 0xFFFFFFFFFFFFFFFF),
        (0x38, "<B", 1 if to_reserve else 0),
        (0x39, "<B", 1 if keep_army else 0),
        (0x3C, "<i", int(region_id or 0)),
        (0x40, "<i", int(mission_mask or 0)),
    ]
    vt = air_hook("VT_TRANSFER", C.VT_TRANSFER)
    size = air_hook("SIZE_TRANSFER", C.SIZE_TRANSFER)
    return cmdwin.build_by_vt(game, vt, size, fields)


def make_enable_mission(game, wing_handles, mission_mask, target_handles=()):
    """`CStratAirEnableMissionCommand` 保持封禁状态（历史崩溃 #4 保护，仅允许使用 SetMission）。"""
    raise RuntimeError(
        "CStratAirEnableMissionCommand is BLOCKED: the +0x40 target array is "
        "optional (leaving it empty is safe), but CanExecute still requires a "
        "region-specialised vtable/context via [cmd->vtable+0x58] (0x19CD546). "
        "A wrong handle crashed hoi4.exe on 2026-11-16 (crash #4); we do not "
        "guess that context. Use set_mission only."
    )


def can_exec(game, cmd, fn_rva):
    """调用引擎自身的 `CanExecute` 对未入队命令执行纯只读合法性预检。"""
    return bool(
        game.call(game.p.base + fn_rva, (cmd, 0), absolute=True, force=True) & 0xFF
    )


def post(game, cmd):
    """经暂停态安全排空管线投递空军命令（暂停态下普通入队不会被消费）。"""
    import cmdwin
    return cmdwin.post_drained(game, cmd)
