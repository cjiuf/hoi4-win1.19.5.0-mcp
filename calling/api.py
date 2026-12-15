# -*- coding: utf-8 -*-
"""《钢铁雄心 IV》活进程内存读写与远程调用核心 API（门面与主类 HOI4）。

国家模型已拆入 ``calling/api_country.py``，日期时钟与扫描逻辑已拆入
``calling/api_clock_scan.py`` 与 ``calling/api_clock.py``；本模块保持全部公开符号
与历史测试完全兼容。
"""
from __future__ import annotations

import contextlib, copy, functools, os, struct, sys, time
from typing import Iterable, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from api_clock import ClockMixin  # noqa: E402
from api_clock_scan import (  # noqa: E402
    DATE_ADDR_CACHE, DATE_AHEAD_FRESH_DAYS, DATE_AHEAD_REJECT_DAYS, DATE_MIDNIGHT_AHEAD_DAYS,
    _malloc_trim, _read_chunk, date_bookmark_shape, date_plausible, date_to_parts, parts_to_date, pick_live_date,
)
from api_country import Country, _sdiv  # noqa: E402
from call import CallError, Injector  # noqa: E402
from mem import Proc  # noqa: E402
import offsets as O  # noqa: E402


def _s64(u: int) -> int:
    return struct.unpack("<q", struct.pack("<Q", u & 0xFFFFFFFFFFFFFFFF))[0]


class ConsoleResult:
    __slots__ = ("ok", "message", "command")

    def __init__(self, ok, message, command):
        self.ok, self.message, self.command = bool(ok), message, command

    def __repr__(self):
        return "ConsoleResult(ok=%s, %r)" % (self.ok, self.message)

    def to_dict(self):
        return {"ok": self.ok, "message": self.message, "command": self.command}


# ---------------------------------------------------------------- 调用守卫
# Windows PE 全量通过 absolute=True, force=True（经 version_gate 与 cmdwin 校验）；
# 过时 Linux 1.19.4.1 ELF 地址表已清空，防止非绝对偏移误放行。
VERIFIED_CALLS: set[int] = set()
MP_SAFE_CALLS: set[int] = set()
SCOPE_CALL_ALLOW: set[int] = set()

_mp_cache = [None, 0.0]
_stats_loaded = False


def multiplayer_detected(game, ttl=30.0):
    if _mp_cache[0] is not None and time.time() - _mp_cache[1] < ttl:
        return _mp_cache[0]
    try:
        import session
        _mp_cache[0] = bool(session.info(game).get("is_multiplayer"))
    except Exception:
        _mp_cache[0] = None
    _mp_cache[1] = time.time()
    return _mp_cache[0]


def _load_stat_calls():
    global _stats_loaded
    _stats_loaded = True


def allow_call(addr):
    """将已核实签名的函数地址加入本地及底层注入器白名单。"""
    VERIFIED_CALLS.add(addr)
    try:
        from process import backend as _be
        _be.allow_call(addr)
    except Exception:
        pass


_IMMUTABLE_SCALARS = (int, float, str, bool, bytes, type(None))


def _clone_cached(val):
    """快速隔离只读缓存返回值，防止调用方原地修改容器污染同帧缓存。"""
    t = type(val)
    if t in _IMMUTABLE_SCALARS:
        return val
    if t is dict:
        return {k: _clone_cached(v) for k, v in val.items()}
    if t is list:
        return [_clone_cached(v) for v in val]
    if t is set:
        return {_clone_cached(v) for v in val}
    if t is tuple:
        return tuple(_clone_cached(v) for v in val)
    try:
        return copy.copy(val)
    except Exception:
        return val


def read_scoped(name, key_fn=None):
    """在 `with g.read_scope():` 作用域内复用只读方法结果；作用域外零开销直接透传。"""
    def deco(fn):
        @functools.wraps(fn)
        def wrapped(self, *args, **kwargs):
            cache = getattr(self, "_rs_cache", None)
            if cache is None:
                return fn(self, *args, **kwargs)
            key = (name,) + (key_fn(self, *args, **kwargs) if key_fn is not None else (args, tuple(sorted(kwargs.items()))))
            if key in cache:
                return _clone_cached(cache[key])
            res = fn(self, *args, **kwargs)
            if getattr(self, "_rs_cache", None) is cache:
                cache[key] = _clone_cached(res)
            return res
        return wrapped
    return deco


def enter_read_scope(g):
    """安全进入 `g.read_scope()`；无该方法的测试替身自动降级为 nullcontext。"""
    fn = getattr(g, "read_scope", None)
    return fn() if callable(fn) else contextlib.nullcontext()


class HOI4(ClockMixin):
    """《钢铁雄心 IV》活进程只读与合规发令底层句柄类。"""

    def __init__(self, pid: Optional[int] = None):
        self.p = Proc(pid)
        self.read_only = False
        self._inj: Optional[Injector] = None
        self._depth = 0
        self._tags = None
        self._tag2idx = None
        self._moddefs = None
        self._date_addr = None
        self._cmds = None
        self._dead_date_addrs = set()
        self._dead_date_pid = None
        self._rs_cache = None
        self._rs_depth = 0

    @contextlib.contextmanager
    def read_scope(self):
        depth = int(getattr(self, "_rs_depth", 0) or 0)
        if depth == 0:
            self._rs_cache = {}
        self._rs_depth = depth + 1
        try:
            yield self
        finally:
            rem = max(0, int(getattr(self, "_rs_depth", 1) or 1) - 1)
            self._rs_depth = rem
            if rem == 0:
                self._rs_cache = None

    def invalidate_read_scope(self):
        if getattr(self, "_rs_cache", None) is not None:
            self._rs_cache = {}

    def _rs_tag_key(self, tag=None):
        if tag is not None:
            return str(tag).upper()
        cache = getattr(self, "_rs_cache", None)
        if cache is not None and ("__player_tag__",) in cache:
            return cache[("__player_tag__",)]
        try:
            pt = self.player_tag()
            norm = str(pt).upper() if pt else None
        except Exception:
            norm = None
        if cache is not None and getattr(self, "_rs_cache", None) is cache and norm is not None:
            cache[("__player_tag__",)] = norm
        return norm

    @property
    def base(self):
        return self.p.base

    def va(self, off):
        return self.p.va(off)

    @property
    def gamestate(self) -> int:
        gs = self.p.u64(self.va(O.G_GAMESTATE))
        if not gs:
            raise RuntimeError("no game loaded (gamestate is NULL), probably at the main menu)")
        return gs

    def __enter__(self):
        self.attach()
        return self

    def __exit__(self, *a):
        self.detach()

    def _release_lock(self, diag_tag: str):
        lk = getattr(self, "_lock", None)
        if lk is None:
            return
        try:
            lk.release()
        except Exception as _le:
            import diag as _diag
            _diag.warn(diag_tag, _le)
        self._lock = None

    def attach(self, force_version: bool = False):
        """加跨进程文件锁并附着注入器（附着前强制执行 PE 精确版本门禁）。"""
        if self._depth == 0:
            self.invalidate_read_scope()
            import win_pipeline as _wp
            _wp.ensure_live_version(self, force=force_version)
            from xlock import FileLock
            self._lock = FileLock()
            self._lock.acquire()
            try:
                self._inj = Injector(self.p)
                self._inj.attach()
            except Exception:
                self._release_lock("api.attach.lock_release")
                raise
        self._depth += 1
        return self

    def detach(self):
        self._depth = max(0, self._depth - 1)
        if self._depth == 0:
            try:
                if self._inj:
                    self._inj.detach()
                    self._inj = None
            finally:
                self._release_lock("api.detach.lock_release")

    def call(self, func_vaddr: int, args: Iterable[int] = (), signed=False, scratch_writer=None, absolute=False, force=False):
        """在游戏进程内安全调用目标函数（受 read_only、联机锁与白名单三重防护）。"""
        if getattr(self, "read_only", False):
            raise CallError("READ-ONLY mode is on: no injected function calls. Set g.read_only=False to lift it.")
        if not force and func_vaddr not in MP_SAFE_CALLS and multiplayer_detected(self):
            raise CallError("MULTIPLAYER session detected: injected calls are disabled. Pause and pass force=True if really needed.")
        if not absolute and func_vaddr not in VERIFIED_CALLS and not force:
            _load_stat_calls()
        if not absolute and func_vaddr not in VERIFIED_CALLS and not force:
            raise CallError("0x%X is not on the verified-call list; add via api.allow_call(0x%X) or pass force=True." % (func_vaddr, func_vaddr))
        self.invalidate_read_scope()
        own = self._inj is None
        if own:
            self.attach()
        try:
            addr = func_vaddr if absolute else self.va(func_vaddr)
            r = self._inj.call(addr, tuple(args), scratch_writer=scratch_writer)
            return _s64(r) if signed else r
        finally:
            if own:
                self.detach()

    def malloc(self, size: int) -> int:
        import cmdwin
        return cmdwin.alloc(self, int(size))

    def free(self, ptr: int):
        import cmdwin
        return cmdwin.free(self, int(ptr))

    def console(self, command: str) -> ConsoleResult:
        argv = command.split()
        if not argv:
            raise ValueError("empty command")
        return self.console_argv(argv)

    def console_argv(self, argv) -> ConsoleResult:
        cmd = " ".join(str(a) for a in argv)
        try:
            import consolecmd
            ok, msg = consolecmd.run(self, cmd)
            return ConsoleResult(ok, msg, cmd)
        except Exception as e:
            return ConsoleResult(False, "direct: %r" % (e,), cmd)

    def command_catalog(self) -> dict:
        if self._cmds is not None:
            return self._cmds
        import consolecmd
        self._cmds = consolecmd.commands(self)
        return self._cmds

    # ---- 国家与标签表 ----
    def _load_tags(self):
        if self._tags is not None and getattr(self, "_tags_pid", None) == self.p.pid:
            return
        gs = self.gamestate
        n = self.p.i32(gs + O.GS_TAG2INDEX + O.PDXARRAY_SIZE)
        tidb = gs + O.GS_TAG_DB
        tarr, n_db = self.p.u64(tidb + O.PDXARRAY_DATA), self.p.i32(tidb + O.PDXARRAY_SIZE)
        self._tags = [self.p.stdstring(tarr + i * O.STDSTRING_SZ) if i < n_db else None for i in range(n)]
        tmap = self.p.u64(gs + O.GS_TAG2INDEX + O.PDXARRAY_DATA)
        self._tag2idx = struct.unpack("<%di" % n, self.p.read(tmap, 4 * n))
        self._tags_pid = self.p.pid

    def _live_country_idx(self, tid: int) -> int:
        gs = self.gamestate
        n = self.p.i32(gs + O.GS_TAG2INDEX + O.PDXARRAY_SIZE)
        if not (0 <= int(tid) < n):
            return -1
        return self.p.i32(self.p.u64(gs + O.GS_TAG2INDEX + O.PDXARRAY_DATA) + 4 * int(tid))

    def country_ptrs(self):
        gs = self.gamestate
        arr = self.p.u64(gs + O.GS_COUNTRIES + O.PDXARRAY_DATA)
        n = self.p.i32(gs + O.GS_COUNTRIES + O.PDXARRAY_SIZE)
        return struct.unpack("<%dQ" % n, self.p.read(arr, 8 * n))

    def tags(self):
        self._load_tags()
        return [t for t in self._tags if t and t != "---"]

    def _country_index_ok(self, ci, tid, ptrs) -> bool:
        try:
            return bool(0 <= ci < len(ptrs) and int(self.p.u32(ptrs[ci] + O.CO_TAG_ID)) == int(tid))
        except Exception:
            return False

    def _identity_country_index(self, tid, ptrs):
        for i, q in enumerate(ptrs):
            try:
                if int(self.p.u32(q + O.CO_TAG_ID)) == int(tid):
                    return i
            except Exception:
                continue
        return None

    def country(self, tag: str) -> Country:
        self._load_tags()
        tag = tag.upper()
        if tag not in self._tags:
            self._tags = None
            self._load_tags()
        if tag not in self._tags:
            raise KeyError("unknown tag: %s" % tag)
        tid, ptrs = self._tags.index(tag), self.country_ptrs()
        ci = self._tag2idx[tid]
        if not (0 <= ci < len(ptrs)):
            self._tags = None
            self._load_tags()
            ci = self._tag2idx[tid]
        if not self._country_index_ok(ci, tid, ptrs):
            alt = self._identity_country_index(tid, ptrs)
            if alt is not None:
                if alt != ci:
                    print("[country] tag2index row %r for %s is wrong; using country %d instead" % (ci, tag, alt), file=sys.stderr, flush=True)
                ci = alt
        return Country(self, tag, tid, ptrs[ci])

    def countries(self):
        self._load_tags()
        ptrs = self.country_ptrs()
        for tid, tag in enumerate(self._tags):
            if not tag or tag == "---":
                continue
            ci = self._tag2idx[tid]
            if not self._country_index_ok(ci, tid, ptrs):
                ci = self._identity_country_index(tid, ptrs)
                if ci is None:
                    continue
            yield Country(self, tag, tid, ptrs[ci])

    def country_by_ptr(self, ptr: int) -> Optional[Country]:
        self._load_tags()
        ptrs = self.country_ptrs()
        for tid, tag in enumerate(self._tags):
            if tid >= len(self._tag2idx):
                break
            ci = self._tag2idx[tid]
            if 0 <= ci < len(ptrs) and ptrs[ci] == ptr:
                return Country(self, tag, tid, ptr)
        return None

    def player_tag_id(self) -> int:
        return self.p.i32(self.gamestate + O.GS_PLAYER_TAG)

    def player_country_ptr(self) -> int:
        self._load_tags()
        tid = self.player_tag_id()
        if not (0 <= tid < len(self._tag2idx)):
            raise RuntimeError("invalid player tag index: %r" % tid)
        ci, ptrs = self._tag2idx[tid], self.country_ptrs()
        if not (0 <= ci < len(ptrs)):
            raise RuntimeError("invalid player country index: %r" % ci)
        if not self._country_index_ok(ci, tid, ptrs):
            alt = self._identity_country_index(tid, ptrs)
            if alt is not None:
                ci = alt
        return ptrs[ci]

    def player_tag(self) -> str:
        self._load_tags()
        tid = self.player_tag_id()
        cur = self._tags[tid] if 0 <= tid < len(self._tags) else None
        if cur and cur != "---":
            return cur
        c = self.country_by_ptr(self.player_country_ptr())
        if c is None or c.tag == "---":
            raise RuntimeError("could not determine the played country (tag index %r, name %r) -- it may have been destroyed" % (tid, cur))
        return c.tag

    def player(self) -> Country:
        return self.country(self.player_tag())

    # ---- 修正定义表 ----
    def _load_moddefs(self):
        if self._moddefs is not None:
            return
        tbl = self.p.u64(self.va(O.G_MODIFIER_DEFS))
        by_id, by_name, raw_key, i, misses = {}, {}, {}, 0, 0
        while i < 8192 and misses < 64:
            a = tbl + i * O.MODDEF_STRIDE
            nm = self.p.stdstring(a + O.MODDEF_NAME)
            got = self.p.try_read(a + O.MODDEF_ID, 4)
            if got is None or len(got) < 4:
                break
            mid = struct.unpack("<i", got)[0]
            if nm and nm.isascii() and len(nm) > 2 and mid == i:
                key = nm.lower()
                for pfx in ("modifier_", "mod_"):
                    if key.startswith(pfx):
                        key = key[len(pfx):]
                        break
                by_id[mid], by_name[key], raw_key[mid], misses = key, mid, nm, 0
            else:
                misses += 1
            i += 1
        self._moddefs = (by_id, by_name, raw_key)

    def modifier_id(self, name: str):
        self._load_moddefs()
        k = name.lower()
        for pfx in ("modifier_", "mod_"):
            if k.startswith(pfx):
                k = k[len(pfx):]
                break
        return self._moddefs[1].get(k)

    def modifier_name(self, mid: int):
        self._load_moddefs()
        return self._moddefs[0].get(mid)

    def modifier_loc_key(self, mid: int):
        self._load_moddefs()
        return self._moddefs[2].get(mid)

    def modifier_list(self):
        self._load_moddefs()
        return sorted(self._moddefs[1])

    def read_modifier(self, container: int, mid: int) -> int:
        data, n = self.p.u64(container + O.PDXARRAY_DATA), self.p.i32(container + O.PDXARRAY_SIZE)
        if not data or n <= 0:
            return 0
        raw, lo, hi = self.p.read(data, 16 * n), 0, n
        while lo < hi:
            m = (lo + hi) // 2
            if struct.unpack_from("<i", raw, m * 16)[0] < mid:
                lo = m + 1
            else:
                hi = m
        return 0 if (lo >= n or struct.unpack_from("<i", raw, lo * 16)[0] != mid) else struct.unpack_from("<q", raw, lo * 16 + 8)[0]

    @read_scoped("date", key_fn=lambda self: ())
    def date(self) -> dict:
        """返回结构化当前游戏日期及来源可信度诊断。"""
        return self._build_date_report()

    def snapshot(self, tag: str = None) -> dict:
        with self:
            c = self.country(tag) if tag else self.player()
            s = c.summary()
            s["date"] = self.date()["text"]
            return s


__all__ = [
    "DATE_ADDR_CACHE", "DATE_AHEAD_FRESH_DAYS", "DATE_AHEAD_REJECT_DAYS",
    "DATE_MIDNIGHT_AHEAD_DAYS", "VERIFIED_CALLS", "MP_SAFE_CALLS", "SCOPE_CALL_ALLOW",
    "ConsoleResult", "Country", "HOI4", "Proc", "Injector", "CallError", "date_to_parts",
    "parts_to_date", "pick_live_date", "date_bookmark_shape", "date_plausible",
    "multiplayer_detected", "allow_call", "read_scoped", "enter_read_scope",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _malloc_trim, _read_chunk, _sdiv,
)
