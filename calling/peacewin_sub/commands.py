# -*- coding: utf-8 -*-
"""和平会议生命周期命令执行、回合对象构造/安装与动作对象构造/描述模块。"""
from __future__ import annotations

import struct

import cmdwin
import offsets_win as _OW

from . import constants as C
from . import reader as R
from session_state import make_facade_hook as _mk_facade_hook
pw_hook = _mk_facade_hook(("peacewin", "calling.peacewin"))
def execute(g, what, country_idx):
    """直接调用三种和会生命周期命令的执行体（不经命令队列）。"""
    p = g.p
    conf = pw_hook("live_conference", R.live_conference)(g)
    if not conf:
        raise RuntimeError("no peace conference is open")
    size = 0x38 if what == "endturn" else 0x30
    cmd = cmdwin.alloc(g, size)
    p.write(cmd, b"\0" * size)
    p.write(cmd + 0x28, struct.pack("<i", int(country_idx)))
    if size >= 0x38:
        p.write(cmd + 0x30, struct.pack("<Q", 0))
    r = g.call(p.base + C.EXEC[what], (cmd,), absolute=True, force=True)
    return {"ran": what, "result": r, "summary": pw_hook("summary", R.summary)(g)}


def _post(g, vt, ctor, size, idx):
    """通过引擎命令队列投递单个和会生命周期命令。"""
    p = g.p
    cmd = cmdwin.alloc(g, size)
    p.write(cmd, b"\0" * size)
    buf = cmdwin.alloc(g, 4)
    p.write(buf, struct.pack("<i", int(idx)))
    try:
        if ctor:
            g.call(p.base + ctor, (cmd, buf), absolute=True, force=True)
            if p.u64(cmd) != p.base + vt:
                return False, "ctor did not install the vtable", cmd
        else:
            p.write(cmd, struct.pack("<Q", p.base + vt))
            p.write(cmd + 0x28, struct.pack("<i", int(idx)))
    finally:
        try:
            cmdwin.free(g, buf)
        except Exception as _fe:
            import diag as _diag
            _diag.warn("peacewin.post.free_buf", _fe)
    cmdwin.attach_fake_vtable(g, cmd, vt)
    if not cmdwin.post(g, cmd):
        return False, "Post refused", cmd
    return True, "", cmd


def done(g, idx=1):
    """提交我方诉求并结束己方和平会议。"""
    return pw_hook("_post", _post)(g, C.DONE_VT, C.DONE_CTOR, C.DONE_SIZE, idx)


def passed(g, idx=1):
    """跳过本轮出价（放弃剩余分数）。"""
    return pw_hook("_post", _post)(g, C.PASS_VT, C.PASS_CTOR, C.PASS_SIZE, idx)


def end_turn(g, idx=1, turn=0):
    """投递 CEndTurnPeaceConferenceCommand 结束本轮并提交指定 CPeaceBiddingTurn*。"""
    p = g.p
    cmd = cmdwin.alloc(g, C.ENDTURN_SIZE)
    p.write(cmd, b"\0" * C.ENDTURN_SIZE)
    p.write(cmd, struct.pack("<Q", p.base + C.ENDTURN_VT))
    p.write(cmd + 0x28, struct.pack("<i", int(idx)))
    p.write(cmd + 0x30, struct.pack("<Q", int(turn)))
    cmdwin.attach_fake_vtable(g, cmd, C.ENDTURN_VT)
    if not cmdwin.post(g, cmd):
        return False, "Post refused", cmd
    return True, "", cmd


def _allocator(g):
    """返回引擎默认全局内存分配器地址。"""
    return g.p.base + _OW.G_DEFAULT_ALLOC


def new_turn(g):
    """分配并初始化一个含两个空 CPdxArray 与有效分配器的 CPeaceBiddingTurn 对象。"""
    p = g.p
    turn = cmdwin.alloc(g, C.TURN_SIZE)
    p.write(turn, b"\0" * C.TURN_SIZE)
    p.write(turn, struct.pack("<Q", p.base + C.VT_TURN))
    empty = struct.pack("<QiiQ", 0, 0, 0, pw_hook("_allocator", _allocator)(g))
    p.write(turn + 0x10, empty)
    p.write(turn + 0x28, empty)
    return turn


def install_turn(g, conf, country_idx, turn, map_off=C.CONF_BID_MAP):
    """将单个 CPeaceBiddingTurn* 手动挂入和会对象指定偏移的空红黑树中并返回该回合指针。

    +0x1C8 为 done 查询表，+0x1E8 为 EndTurn 写入表；禁止覆盖已有多个节点的非空红黑树。
    """
    p = g.p
    head = p.u64(conf + map_off)
    if not (0x10000 < head < 0x7F0000000000):
        raise RuntimeError("conference %#x has no tree head at %#x" % (conf, map_off))
    cur_sz = p.u64(conf + map_off + 8)
    if cur_sz > 0:
        raise RuntimeError(
            "install_turn: map at %#x already has %d entries; refusing to overwrite multi-winner RB-tree"
            % (map_off, cur_sz)
        )
    node = cmdwin.alloc(g, 0x30)
    p.write(node, b"\0" * 0x30)
    # _Left, _Parent, _Right -> head ; _Color = black ; _Isnil = 0
    p.write(node, struct.pack("<QQQ", head, head, head))
    p.write(node + 0x18, struct.pack("<BB", 0, 0))
    p.write(node + 0x20, struct.pack("<i", int(country_idx)))
    p.write(node + 0x28, struct.pack("<Q", turn))
    # 哨兵头节点指向唯一真实节点，树大小置 1
    p.write(head, struct.pack("<QQQ", node, node, node))
    p.write(conf + map_off + 8, struct.pack("<Q", 1))
    return turn


def install_turns(g, conf, country_idx, turns, map_off=C.CONF_SUBMIT_MAP):
    """将回合指针列表 `turns` 写入 conf+map_off 对应的 0x40 字节内联数组红黑树节点。

    若该国家键已存在则原地覆写数组头（多次调用幂等安全），否则在空树中创建新节点。
    """
    p = g.p
    head = p.u64(conf + map_off)
    if not (0x10000 < head < 0x7F0000000000):
        raise RuntimeError("conference %#x has no tree head at %#x" % (conf, map_off))
    data = cmdwin.alloc(g, 8 * max(1, len(turns)))
    p.write(data, b"".join(struct.pack("<Q", t) for t in turns))
    arr = struct.pack("<QiiQ", data, len(turns), len(turns), pw_hook("_allocator", _allocator)(g))

    node = pw_hook("_map_find", R._map_find)(p, conf, map_off, country_idx)
    if node:
        p.write(node + 0x28, arr)
        return node
    cur_sz = p.u64(conf + map_off + 8)
    if cur_sz > 0:
        raise RuntimeError(
            "install_turns: map at %#x already has %d entries; refusing to overwrite multi-winner RB-tree"
            % (map_off, cur_sz)
        )
    node = cmdwin.alloc(g, 0x40)
    p.write(node, b"\0" * 0x40)
    p.write(node, struct.pack("<QQQ", head, head, head))
    p.write(node + 0x18, struct.pack("<BB", 0, 0))
    p.write(node + 0x20, struct.pack("<i", int(country_idx)))
    p.write(node + 0x28, arr)
    p.write(head, struct.pack("<QQQ", node, node, node))
    p.write(conf + map_off + 8, struct.pack("<Q", 1))
    return node


def build_actions(g, loser_idx, kind="state", winner_idx=None):
    """调用引擎按类诉求构造器，为指定战败国生成 CPeaceAction* 列表。

    注入调用时构造器写入的默认战胜国索引为 0（结算分值为 0），需传入 `winner_idx` 修正 +0x30/+0x38。
    """
    kind = C.validate_kinds([kind])[0]
    p = g.p
    arg = cmdwin.alloc(g, 0x100)
    p.write(arg, b"\0" * 0x100)
    p.write(arg + 0x10, struct.pack("<i", int(loser_idx)))
    # 构造器向 arg+0x38 追加，傀儡构造器还会清空 arg+0x68，两处都需真实分配器
    empty = struct.pack("<QiiQ", 0, 0, 0, pw_hook("_allocator", _allocator)(g))
    p.write(arg + 0x38, empty)
    p.write(arg + 0x68, empty)
    g.call(p.base + C.BUILDERS[kind], (arg,), absolute=True, force=True)
    data = p.u64(arg + 0x38)
    size = p.i32(arg + 0x44)
    if not (0x10000 < data < 0x7F0000000000) or not (0 <= size <= 4096):
        return []
    acts = [p.u64(data + 8 * i) for i in range(size)]
    if winner_idx:
        for a in acts:
            if 0x10000 < a < 0x7F0000000000:
                p.write(a + 0x30, struct.pack("<i", int(winner_idx)))
                p.write(a + 0x38, struct.pack("<i", int(winner_idx)))
    return acts


def make_action(g, kind, winner_idx, loser_idx, state=0, share=100000, fleet=0):
    """直接调用构造函数分配傀儡（puppet）或夺取海军（navy）动作对象，规避窗口上下文崩溃。"""
    p = g.p
    size = C.ACTION_SIZE_CTOR[kind]
    obj = cmdwin.alloc(g, size)
    p.write(obj, b"\0" * size)
    a = cmdwin.alloc(g, 4)
    b = cmdwin.alloc(g, 4)
    p.write(a, struct.pack("<i", int(winner_idx)))
    p.write(b, struct.pack("<i", int(loser_idx)))
    if kind == "puppet":
        g.call(p.base + C.PUPPET_CTOR, (obj, a, b, b, int(state)), absolute=True, force=True)
    elif kind == "navy":
        g.call(p.base + C.NAVY_CTOR, (obj, a, b, int(fleet), int(share)), absolute=True, force=True)
    else:
        raise ValueError(kind)
    return obj


def describe(g, act):
    """读取单条 CPeaceAction 的全部核心字段（包含 MSVC std::string 名称与结算分值）。"""
    p = g.p
    # +0x10 处为 MSVC std::string，不同子类总大小不同，需安全容错读取
    name = ""
    try:
        ln, cap = struct.unpack("<QQ", p.read(act + 0x20, 16))
        if 0 < ln <= 0x40 and ln <= cap <= 0x10000:
            if cap >= 16:
                name = p.read(p.u64(act + 0x10), min(ln, 64)).decode("utf-8", "replace")
            else:
                name = p.read(act + 0x10, min(ln, 15)).decode("utf-8", "replace")
    except Exception:
        name = "<unreadable>"
    return {
        "act": act,
        "type": p.i32(act + 8),
        "name": name,
        "a": p.i32(act + 0x30),
        "b": p.i32(act + 0x34),
        "a2": p.i32(act + 0x38),
        "cost": pw_hook("_action_cost", R._action_cost)(p, act),
        "state": p.i32(act + 0x48),
        "extra": p.i32(act + 0x50),
    }


def make_puppet_demands(g, winner_idx, loser_idx, state_ids):
    """为指定州 ID 列表批量构造傀儡动作对象。"""
    mk_fn = pw_hook("make_action", make_action)
    return [mk_fn(g, "puppet", winner_idx, loser_idx, st) for st in state_ids]


def make_navy_demand(g, winner_idx, loser_idx):
    """构造单条夺取海军动作对象。"""
    return pw_hook("make_action", make_action)(g, "navy", winner_idx, loser_idx)
