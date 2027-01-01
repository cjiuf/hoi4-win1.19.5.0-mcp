# -*- coding: utf-8 -*-
"""Windows 命令底层原语：堆分配、假虚表、会话/队列投递、通用命令构造与安全排空。"""
from __future__ import annotations

import struct
import time as _t

import offsets as O
from engine_abi.command import BASE_INIT
from engine_abi.transport import (
    TRANSPORT_WINJECT,
    resolve_transport_backend as _resolve_transport_backend,
    select_transport_mode as _select_transport_mode,
)
from engine_abi.version_gate import ensure_live_version as _ensure_live_version

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
cw_hook = _mk_facade_hook(("cmdwin", "calling.cmdwin"))
_AUTO_DLL_FAIL_PIDS: dict[int, float] = {}
_AUTO_DLL_COOLDOWN_S = 30.0


def _guard_dll_call(game, *, invalidate_scope: bool = False):
    """DLL 快通道写/调前置门禁：保留 read_only 拦截与 read_scope 缓存失效语义。"""
    if getattr(game, "read_only", False):
        from call import CallError
        raise CallError("read_only mode forbids engine calls via DLL transport")
    if invalidate_scope:
        inv = getattr(game, "invalidate_read_scope", None)
        if callable(inv):
            inv()


def _dll_backend(game):
    """在 `HOI4_TRANSPORT=dll|auto` 下为活体进程返回就绪的 `DllBridgeCommandBackend`，否则返回 None。"""
    explicit = getattr(game, "_cmdwin_dll_backend", None)
    if explicit is not None:
        return explicit
    mode = _select_transport_mode()
    if mode == TRANSPORT_WINJECT:
        return None
    proc = getattr(game, "p", None)
    if proc is None or not getattr(type(proc), "_is_live_proc_type", False):
        return None
    pid = int(getattr(proc, "pid", 0) or 0)
    if pid <= 0:
        return None
    if mode == "auto":
        fail_ts = _AUTO_DLL_FAIL_PIDS.get(pid)
        if fail_ts is not None and (_t.monotonic() - fail_ts) < _AUTO_DLL_COOLDOWN_S:
            return None
    be = _resolve_transport_backend(None, mode=mode, game=game)
    if getattr(be, "transport_name", None) == "dll":
        _AUTO_DLL_FAIL_PIDS.pop(pid, None)
        return be
    if mode == "auto":
        _AUTO_DLL_FAIL_PIDS[pid] = _t.monotonic()
    return None


def uses_dll_transport(game) -> bool:
    """返回当前游戏会话的 `cmdwin` 原语是否正通过 `hoi4_bridge.dll` 免挂起快通道投递。"""
    return _dll_backend(game) is not None


def call_engine(game, fn_va, args=()):
    """调用引擎绝对地址函数（DLL 模式下走主线程安全点，否则回落 game.call）。"""
    dll = _dll_backend(game)
    if dll is not None:
        _guard_dll_call(game, invalidate_scope=True)
        return int(dll.call(game, int(fn_va), tuple(int(a) for a in args)))
    return game.call(int(fn_va), tuple(args), absolute=True, force=True)


def _alloc_obj(p):
    return p.base + O.ALLOC_OFF


def alloc(game, size):
    """从游戏原生 CPdxNewDeleteAllocator 堆分配内存（DLL 模式下免挂起主线程分配）。"""
    dll = _dll_backend(game)
    if dll is not None:
        _guard_dll_call(game, invalidate_scope=False)
        return int(dll.alloc(game, int(size)))
    p = game.p
    obj = _alloc_obj(p)
    allocate = p.u64(p.u64(obj) + 0x08)
    return game.call(allocate, (obj, size), absolute=True, force=True)


def free(game, ptr):
    """通过游戏原生分配器释放内存（DLL 模式下免挂起主线程释放）。"""
    dll = _dll_backend(game)
    if dll is not None:
        _guard_dll_call(game, invalidate_scope=False)
        return int(dll.free(game, int(ptr)))
    p = game.p
    obj = _alloc_obj(p)
    deallocate = p.u64(p.u64(obj) + 0x10)
    return game.call(deallocate, (obj, ptr), absolute=True, force=True)


def _i32buf(game, value):
    """写入临时 int32 缓冲区供接收 int* 的引擎 ctor 读取。"""
    a = cw_hook("alloc", alloc)(game, 8)
    game.p.write(a, struct.pack("<i", int(value)))
    return a


def new_cmd(game, size):
    """通过游戏 CRT operator new 分配命令对象（仅用于探测）。"""
    return game.call(game.p.base + C.OP_NEW, (size,), absolute=True, force=True)


def delete_cmd(game, ptr):
    """释放尚未投递的命令对象。"""
    return game.call(game.p.base + C.OP_DELETE, (ptr,), absolute=True, force=True)


def fake_vtable(game, vt_rva, size=0xC0):
    """复制命令虚表并将 slot 0 析构槽改为空操作，防止队列释放时 CRT 崩溃。"""
    cache = getattr(game, "_fake_vts", None)
    if cache is None:
        cache = {}
        game._fake_vts = cache
    key = int(vt_rva)
    entry = cache.get(key)
    if entry is not None:
        cached_ptr, cached_size = entry if isinstance(entry, tuple) else (entry, 0xC0)
        if cached_size >= size:
            return cached_ptr
    p = game.p
    blob = bytearray(p.read(p.base + vt_rva, size))
    struct.pack_into("<Q", blob, 0, p.base + C.FN_NOOP_DTOR)
    fake = cw_hook("alloc", alloc)(game, size)
    p.write(fake, bytes(blob))
    cache[key] = (fake, size)
    return fake


def attach_fake_vtable(game, cmd, vt_rva, size=None):
    """将命令对象首 qword 重定向到无释放假虚表（在 ctor 运行后调用）。"""
    fv = cw_hook("fake_vtable", fake_vtable)
    fake = fv(game, vt_rva, size=size) if size is not None else fv(game, vt_rva)
    game.p.write(cmd, struct.pack("<Q", fake))
    return fake


def idler(game):
    """获取当前 CInGameIdler* 单例。"""
    p = game.p
    v = p.u64(p.base + O.G_IDLER)
    if not v:
        raise RuntimeError("no CInGameIdler (not inside a game)")
    return v


def session(game):
    """获取当前 CSession*。"""
    p = game.p
    i = cw_hook("idler", idler)(game)
    return cw_hook("call_engine", call_engine)(game, p.u64(p.u64(i) + C.IDLER_VT_SESSION), (i,))


def session_flags(game):
    """读取 Post 校验依赖的 CSession 标志位。"""
    p = game.p
    s = cw_hook("session", session)(game)
    return {
        "session": s,
        "busy_0x725": p.u8(s + 0x725),
        "b_0x3c": p.u8(s + 0x3C),
        "b_0x6cc": p.u8(s + 0x6CC),
        "b_0x726": p.u8(s + 0x726),
        "tick_0x84": p.i32(s + 0x84),
        "seq_0x60": p.i32(s + 0x60),
    }


def player_tag_ptr(game):
    """读取玩家国家 CCountryTag*。"""
    p = game.p
    i = cw_hook("idler", idler)(game)
    return cw_hook("call_engine", call_engine)(game, p.u64(p.u64(i) + C.IDLER_VT_TAG), (i,))


def player_tag_id(game):
    """读取玩家国家 tag_id。"""
    return game.p.i32(cw_hook("player_tag_ptr", player_tag_ptr)(game))


def post(game, cmd, force=0):
    """直接调用引擎 CSession::Post（DLL 模式下直走主线程安全点）。"""
    dll = _dll_backend(game)
    if dll is not None:
        _guard_dll_call(game, invalidate_scope=True)
        return int(dll.post(game, int(cmd), force=int(force)))
    s = cw_hook("session", session)(game)
    return game.call(game.p.base + C.FN_POST, (s, cmd, force), absolute=True, force=True)


def command_queue(game):
    """读取 CSession+0x40 处的 CCommandQueue*。"""
    p = game.p
    q = p.u64(cw_hook("session", session)(game) + 0x40)
    if not q:
        raise RuntimeError("no command queue at session+0x40")
    return q


def enqueue(game, cmd, tick=None, seq=None):
    """写入会话 tick/seq 后直接压入 CCommandQueue（DLL 模式下主线程单帧投递）。"""
    cw_hook("_ensure_live_version", _ensure_live_version)(game, only_if_live=True)
    dll = _dll_backend(game)
    if dll is not None:
        _guard_dll_call(game, invalidate_scope=True)
        return int(dll.enqueue(game, int(cmd), tick=tick, seq=seq))
    p = game.p
    s = cw_hook("session", session)(game)
    if tick is None:
        tick = p.i32(s + 0x84)
    if seq is None:
        seq = p.i32(s + 0x60)
    p.write(cmd + 0xC, struct.pack("<i", int(tick) & 0xFFFFFFFF))
    p.write(cmd + 0x18, struct.pack("<H", min(int(seq) & 0xFFFF, 0x7FFF)))
    q = cw_hook("command_queue", command_queue)(game)
    fn = p.u64(p.u64(q) + 0x28)
    return game.call(fn, (q, cmd), absolute=True, force=True)


def can_exec(game, cmd, fn_rva):
    """调用命令原生 CanExecute(cmd, NULL) 进行无副作用前置校验（DLL 模式下免挂起）。"""
    dll = _dll_backend(game)
    if dll is not None:
        _guard_dll_call(game, invalidate_scope=False)
        return bool(dll.can_exec(game, int(cmd), int(fn_rva)))
    return bool(game.call(game.p.base + fn_rva, (cmd, 0), absolute=True, force=True) & 0xFF)


def _read_date_safe(game, tag):
    """读取当前 date_raw，异常记入诊断日志但不中断主流程。"""
    try:
        return game.date_raw()
    except Exception as _de:
        import diag as _diag
        _diag.warn(tag, _de)
        return None


def _poll_drain_until_done(game, d0, seconds, done_fn):
    """短暂轮询时钟推进或 done_fn 就绪，返回 (done_hit, d1)。"""
    wait_max = max(0.15, float(seconds or 2.0))
    deadline = _t.monotonic() + wait_max
    d1 = None
    while _t.monotonic() < deadline:
        _t.sleep(0.03)
        if _call_done_fn(done_fn):
            return True, d1
        if d0 is not None:
            try:
                cur_d = game.date_raw()
            except Exception:
                cur_d = None
            if cur_d is not None and cur_d != d0:
                d1 = cur_d
                if done_fn is None:
                    _t.sleep(0.04)
                    return False, d1
                if _call_done_fn(done_fn):
                    return True, d1
    return False, d1


def _call_done_fn(done_fn):
    if done_fn is None:
        return False
    try:
        return bool(done_fn())
    except Exception:
        return False


def post_drained(game, cmd, seconds=2.0, done_fn=None):
    """暂停态先安全入队再消费命令；DLL 模式下直接当帧原子落令（0 挂起、0 偷跑时间）。"""
    cw_hook("_ensure_live_version", _ensure_live_version)(game, only_if_live=True)
    dll = _dll_backend(game)
    if dll is not None:
        _guard_dll_call(game, invalidate_scope=True)
        return dll.post_drained(game, int(cmd), seconds=seconds, done_fn=done_fn)
    p = game.p
    idl = p.u64(p.base + O.G_IDLER)
    if not idl:
        raise RuntimeError("G_IDLER is null; game session not active")
    was = bool(p.u8(idl + O.SESSION_IDLER_PAUSED))
    d0 = _read_date_safe(game, "cmdwin.post_drained.date_before")
    posted = cw_hook("enqueue", enqueue)(game, cmd)
    if not posted:
        return {"posted": posted, "was_paused": was, "drained": False, "date_before": d0, "date_after": d0}

    unpaused = False
    if was:
        p.write(idl + O.SESSION_IDLER_PAUSED, b"\x00")
        unpaused = True
    done_hit = False
    try:
        done_hit, _ = _poll_drain_until_done(game, d0, seconds, done_fn)
    finally:
        if was and unpaused:
            try:
                p.write(idl + O.SESSION_IDLER_PAUSED, b"\x01")
                _t.sleep(0.03)
            except Exception as _pe:
                import diag as _diag
                _diag.warn("cmdwin.post_drained.restore_pause", _pe)
    d1 = _read_date_safe(game, "cmdwin.post_drained.date_after")
    drained = True if done_hit else ((d1 != d0) if (d0 is not None and d1 is not None) else None)
    return {"posted": posted, "was_paused": was, "drained": drained, "date_before": d0, "date_after": d1}


def _tag_block(game, tag_id):
    """写入 16 字节 CCountryTag 缓冲区。"""
    b = cw_hook("alloc", alloc)(game, 0x10)
    game.p.write(b, struct.pack("<i", tag_id))
    return b


def _handle_block(game, packed):
    """写入 16 字节句柄块（+0x08 为 8 字节 {type, id} 句柄）。"""
    b = cw_hook("alloc", alloc)(game, 0x10)
    game.p.write(b, struct.pack("<QQ", 0, int(packed) & 0xFFFFFFFFFFFFFFFF))
    return b


def _game_string(game, text):
    """在游戏堆上构造 32 字节 MSVC std::string（含 SSO 与堆串路径）。"""
    b = text.encode("utf-8") if isinstance(text, str) else bytes(text)
    n = len(b)
    _alloc = cw_hook("alloc", alloc)
    sp = _alloc(game, 0x20)
    if n <= 15:
        game.p.write(sp, b.ljust(16, b"\0") + struct.pack("<QQ", n, 15))
    else:
        data = _alloc(game, n + 1)
        game.p.write(data, b + b"\0")
        game.p.write(sp, struct.pack("<QQQQ", data, 0, n, n))
    return sp


def build_by_vt(game, vt_rva, size, fields=()):
    """按字段布局直接装配 CCommand（跳过 ctor），并挂载无释放假虚表。"""
    p = game.p
    size = int(size)
    blob = bytearray(size)
    struct.pack_into("<Q", blob, 0x00, p.base + int(vt_rva))
    for off, fmt, val in BASE_INIT:
        if off + struct.calcsize(fmt) <= size:
            struct.pack_into(fmt, blob, off, val)
    for off, fmt, val in fields:
        struct.pack_into(fmt, blob, int(off), val)
    cmd = cw_hook("alloc", alloc)(game, size)
    p.write(cmd, bytes(blob))
    cw_hook("attach_fake_vtable", attach_fake_vtable)(game, cmd, int(vt_rva))
    return cmd


def spec_of(cls):
    """查询 PE 命令目录并合并 SPEC_PATCH 修正。"""
    import pecmd
    s = dict(pecmd.get(cls))
    patch = C.SPEC_PATCH.get(s.get("class") or "")
    if patch:
        for k, v in patch.items():
            if k != "fields":
                s[k] = v
        s["fields"] = [dict(f) for f in patch["fields"]]
    return s


def win_safe(cls):
    """判断命令类是否位于 Windows PE 已实证白名单内。"""
    try:
        name = spec_of(cls)["class"]
    except Exception:
        name = str(cls)
    return name in C.WIN_SAFE


def _marshal_ctor_args(game, name, amap, kinds, spec, fields):
    """按 ARGSPEC/ARG_KIND 将字典参数封送为引擎 ctor 实参列表。"""
    n = max(list(amap.values()) + [spec["args"]])
    vals = [None] * (n + 1)
    for kw, idx in amap.items():
        if kw in fields:
            vals[idx] = fields[kw]
    args = []
    for i in range(1, n + 1):
        v = vals[i]
        kind = kinds.get(i, C.ARG_INT)
        if kind == C.ARG_TAGPTR:
            v = cw_hook("player_tag_id", player_tag_id)(game) if v is None else v
            args.append(_i32buf(game, int(v)))
        elif kind in (C.ARG_HANDLEPTR, C.ARG_STRING):
            if v is None:
                need = [k for k, j in amap.items() if j == i]
                raise ValueError("%s needs %s" % (name, need))
            args.append(_handle_block(game, v) if kind == C.ARG_HANDLEPTR else _game_string(game, v))
        else:
            args.append(int(v or 0))
    return args


def build_command(game, cls, fields):
    """按类名分配、构造并挂载假虚表（有 ARGSPEC 走真 ctor，否则按字段表写）。"""
    p = game.p
    spec = spec_of(cls)
    name = spec["class"]
    amap = C.ARGSPEC.get(name)
    if amap:
        args = _marshal_ctor_args(game, name, amap, C.ARG_KIND.get(name, {}), spec, fields)
        cmd = cw_hook("alloc", alloc)(game, spec["size"])
        cw_hook("call_engine", call_engine)(game, p.base + spec["ctor"], tuple([cmd] + args))
        got = p.u64(cmd)
        if got != p.base + spec["vt"]:
            raise RuntimeError("%s ctor produced vptr %#x, expected %#x" % (name, got, p.base + spec["vt"]))
        cw_hook("attach_fake_vtable", attach_fake_vtable)(game, cmd, spec["vt"])
        return cmd
    out = [
        (f["offset"], {8: "<Q", 4: "<i", 2: "<h", 1: "<B"}[f["size"]], int(fields.get("arg%d" % f["arg"], 0)))
        for f in spec["fields"] if f["arg"] is not None
    ]
    return cw_hook("build_by_vt", build_by_vt)(game, spec["vt"], spec["size"], out)


def dispatch(game, cls, fields):
    """构造指定命令并压入游戏命令队列。"""
    cmd = cw_hook("build_command", build_command)(game, cls, fields)
    return {"ok": bool(cw_hook("enqueue", enqueue)(game, cmd)), "cmd": cmd}
