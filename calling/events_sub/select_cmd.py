# -*- coding: utf-8 -*-
"""事件选选项命令构造与内联作用域管理（CSelectEventOptionCommand / CEventScope）。"""
from __future__ import annotations

import struct

from . import constants as C


def scope_copy_in(g, cmd, src):
    """将活进程中 `src` 处的 `CEventScope` 复制到命令内联作用域（+0x38）并重定位自指针。

    返回原工厂构造的 0xB0 字节，以便命令执行完毕后由 `scope_copy_out` 完整恢复，
    避免命令析构时重复释放源作用域持有的堆内存。
    """
    p = g.p
    orig = p.read(cmd + C.SEL_SCOPE_OFF, C.SEL_SCOPE_SIZE)
    blob = bytearray(p.read(src, C.SEL_SCOPE_SIZE))
    for off in range(0, C.SEL_SCOPE_SIZE - 8 + 1, 8):
        q = struct.unpack_from("<Q", blob, off)[0]
        if q and src <= q < src + C.SEL_SCOPE_SIZE:
            struct.pack_into("<Q", blob, off, cmd + C.SEL_SCOPE_OFF + (q - src))
    p.write(cmd + C.SEL_SCOPE_OFF, bytes(blob))
    return orig


def scope_copy_out(g, cmd, orig):
    """恢复工厂构造的原始内联作用域字节（与 `scope_copy_in` 配对使用）。"""
    try:
        g.p.write(cmd + C.SEL_SCOPE_OFF, orig)
    except Exception as _e:
        import diag as _diag
        _diag.warn("events_win.scope_copy_out", _e, detail="cmd=%#x" % int(cmd))


def make_select_option(g, slot_id, event_ptr, index, option_name=""):
    """通过引擎原生工厂（`SEL_CTOR`）构造 `CSelectEventOptionCommand` 并仅写入 4 个标量字段。

    禁止向 `+0x38` 覆盖写入字符串：该位置为内嵌 `CEventScope`，由工厂正确初始化。
    仅写入引擎真正读取的 4 个字段：
        +0x28 i32  待决事件记录 slot id
        +0x2C u64  CEvent 句柄（= CEvent+0x08）
        +0x34 i32  1-based 选项序号（CanExecute 要求 > 0）
        +0xE8 i32  0-based 选项序号（Execute 索引 CEvent+0x368）

    `option_name` 仅作向后兼容保留，此命令无该字段。
    """
    p = g.p
    SEL_CTOR = C.SEL_CTOR
    SEL_VT = C.SEL_VT
    cmd = int(g.call(p.base + SEL_CTOR, (), absolute=True, force=True) or 0)
    if not cmd:
        raise RuntimeError("CSelectEventOptionCommand factory returned NULL")
    vt = p.u64(cmd)
    if vt != p.base + SEL_VT:
        raise RuntimeError("factory returned %#x with vptr %#x, expected %#x"
                           % (cmd, vt, p.base + SEL_VT))
    p.write(cmd + 0x28, struct.pack("<i", int(slot_id)))
    p.write(cmd + 0x2C, p.read(event_ptr + 0x08, 8))
    p.write(cmd + 0x34, struct.pack("<i", int(index)))
    p.write(cmd + 0xE8, struct.pack("<i", int(index) - 1))
    return cmd


def option_name_for(event_id, info_row, index):
    """返回选项 `index`（1-based）的脚本本地化键，缺省回退 `<event_id>.<letter>`。"""
    if info_row:
        for o in info_row.get("options") or []:
            if o["index"] == index and o.get("name_key"):
                return o["name_key"]
    letters = "abcdefghijklmnopqrstuvwxyz"
    if event_id and 1 <= index <= len(letters):
        return "%s.%s" % (event_id, letters[index - 1])
    return ""


def can_execute(g, cmd):
    """只读调用命令虚表第 9 槽 `CanExecute`，仅取 AL 低 8 位布尔结果。"""
    vt = g.p.u64(cmd)
    slot = g.p.u64(vt + 0x48)
    return bool(g.call(slot, (cmd, 0), absolute=True, force=True) & 0xFF)
