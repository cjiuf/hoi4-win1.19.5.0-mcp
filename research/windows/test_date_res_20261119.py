"""2026-11-19 日期扫描与战略资源偏移修复的离线回归测试。

运行方式：python research/windows/test_date_res_20261119.py

覆盖回归：
  * hoi4_date 曾误报 1936.02.17.17（HUD 为 1936.07.16）—— Windows 路径未走精确 CDate 扫描，
    且兜底排序误按过期 5 个月的 game.log 距离排序；
  * hoi4_resources 曾对全部 7 种资源返回 0.0 —— CO_RESOURCES 仍指向 Linux 偏移 0x11C0 而非 0x11F8。

无需运行游戏进程；实机验证记录见 research/WINDOWS_1.19.5.md §103/§104。
"""
import os
import struct
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
CALLING = os.path.join(ROOT, "calling")
for _p in (ROOT, CALLING, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

FAILS = []


def check(name, cond, detail=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("   " + detail if detail else ""))
    if not cond:
        FAILS.append(name)


# ------------------------------------------------------------------ 辅助构造
def api_class():
    import api
    cls = getattr(api, "HOI4", None)
    if cls is not None and hasattr(cls, "_date_sig_ok") and hasattr(cls, "_find_date_exact"):
        return api, cls
    raise RuntimeError("no class in api.py owns _date_sig_ok")


class _Stub:
    """供 _date_sig_ok 使用的最小只读内存替身。"""

    def __init__(self, blob):
        self.blob = blob
        outer = self

        class _P:
            def read(self, addr, n):
                return outer.blob[:n]

        self.p = _P()


def triple(raw, hour, frac=None):
    """构造 _date_sig_ok 读取的 16 字节窗口（从计数器前 8 字节起始）。"""
    if frac is None:
        frac = hour / 24.0
    return struct.pack("<fiii", frac, hour, raw, 0)


# -------------------------------------------------------------------- 测试用例
def test_date_signature():
    print("\n[date]  CDate signature test")
    api, cls = api_class()

    raw = api.parts_to_date(1936, 7, 16, 9)
    check("parts round-trip", api.date_to_parts(raw) == (1936, 7, 16, 9),
          str(api.date_to_parts(raw)))
    check("counter is (year*365+doy)*24+hour",
          raw == (1936 * 365 + 196) * 24 + 9, str(raw))

    ok = cls._date_sig_ok(_Stub(triple(raw, 9)), 0x1000)
    check("accepts a real CDate triple (float hour/24, hour, counter, 0)", ok)

    bad = cls._date_sig_ok(_Stub(struct.pack("<fiii", 0.0, 535, raw, 0)), 0x1000)
    check("rejects the {value, 535} ladder entry", not bad)

    bad2 = cls._date_sig_ok(_Stub(triple(raw + 1, 9)), 0x1000)
    check("rejects counter/hour mismatch", not bad2)

    bad3 = cls._date_sig_ok(_Stub(struct.pack("<fiii", 0.375, 9, raw, 7)), 0x1000)
    check("rejects a non-zero +4 dword", not bad3)

    bad4 = cls._date_sig_ok(_Stub(triple(api.parts_to_date(1901, 1, 1, 0), 0)), 0x1000)
    check("rejects a date outside 1930..1948", not bad4)


def test_date_selection_order():
    print("\n[date]  Windows 精确扫描与兜底排序行为验证")
    import api_clock_scan as acs
    api, cls = api_class()

    class _MemProc:
        """按地址映射 int32 的离线进程替身。"""

        def __init__(self, vals, pid=20261119):
            self.pid = pid
            self.vals = dict(vals)

        def i32(self, addr):
            return self.vals[addr]

        def try_read(self, addr, n):
            if addr not in self.vals:
                return None
            return struct.pack("<i", self.vals[addr])[:n]

    lo = api.parts_to_date(1935, 1, 1)
    hi = api.parts_to_date(1965, 1, 1)

    # 1) _win_date_addr 在无 GS 单候选与无磁盘缓存时必须走 _find_date_exact 并打上 _date_verified 标记
    raw_live = api.parts_to_date(1936, 7, 16, 9)
    exact_addr = 0x2000
    inst = object.__new__(cls)
    inst.p = _MemProc({exact_addr: raw_live})
    inst._win_date_gs = lambda: []
    inst._read_disk_date_cache = lambda _lo, _hi, check_plausible=False: None
    exact_calls = []

    def _spy_exact(force=False):
        exact_calls.append(force)
        return exact_addr

    inst._find_date_exact = _spy_exact

    picked_force = inst._win_date_addr(force=True)
    check("_win_date_addr(force=True) 调用 _find_date_exact(force=True) 并返回精确地址",
          picked_force == exact_addr and exact_calls == [True],
          f"picked={hex(picked_force or 0)} calls={exact_calls}")
    check("_win_date_addr 绑定精确地址后设置 _date_verified=True 与状态字段",
          getattr(inst, "_date_verified", False) is True
          and inst._win_date == exact_addr
          and inst._win_date_pid == inst.p.pid
          and inst._win_date_last == raw_live)

    # 非强制模式下无快速缓存同样进入 _find_date_exact(force=False)
    inst._date_verified = False
    inst._win_date = inst._win_date_pid = None
    picked_norm = inst._win_date_addr(force=False)
    check("_win_date_addr(force=False) 同样走 _find_date_exact(force=False) 并标记 verified",
          picked_norm == exact_addr and exact_calls == [True, False]
          and inst._date_verified is True,
          f"calls={exact_calls}")

    # 2) _rank_fallback_date_hits 行为：无日志时先滤午夜再降序；有日志时按 log-24h 下界升序取最小
    orig_sleep = acs.time.sleep
    try:
        acs.time.sleep = lambda _s: None

        # 2a) 无日志日期：存在更大数值的午夜日期（如未来焦点/事件日），必须先过滤掉午夜，再在非午夜中降序选最大
        a_mid_future = 0x3000  # 1937.01.01 00:00（午夜，raw 更大）
        a_day_early = 0x3010   # 1936.07.15 09:00（非午夜，较早）
        a_day_late = 0x3020    # 1936.07.16 14:00（非午夜，较晚）
        a_mid_early = 0x3030   # 1936.05.01 00:00（午夜，较早）

        inst_nolog = object.__new__(cls)
        inst_nolog.p = _MemProc({
            a_mid_future: api.parts_to_date(1937, 1, 1, 0),
            a_day_early: api.parts_to_date(1936, 7, 15, 9),
            a_day_late: api.parts_to_date(1936, 7, 16, 14),
            a_mid_early: api.parts_to_date(1936, 5, 1, 0),
        })
        inst_nolog._log_date = lambda: None

        pick_midday = inst_nolog._rank_fallback_date_hits(
            [a_mid_future, a_day_early, a_day_late], None, lo, hi
        )
        check("兜底无日志时先做非午夜过滤再降序排序（不被更大午夜日期抢占）",
              pick_midday == a_day_late,
              f"picked={hex(pick_midday)} expected={hex(a_day_late)}")

        pick_all_mid = inst_nolog._rank_fallback_date_hits(
            [a_mid_early, a_mid_future], None, lo, hi
        )
        check("兜底无日志且全为午夜候选时回退降序选最大",
              pick_all_mid == a_mid_future,
              f"picked={hex(pick_all_mid)}")

        # 2b) 有日志日期下界规则：保留 >= log - 24h，并在合格候选中按升序选最小
        log_raw = api.parts_to_date(1936, 7, 16, 0)
        a_older = 0x4000       # log - 96h（低于下界）
        a_too_old = 0x4010     # log - 48h（低于 log - 24h，必须剔除）
        a_floor_ok = 0x4020    # log - 12h（满足 >= log - 24h，保留且最小）
        a_above_1 = 0x4030     # log + 24h
        a_above_2 = 0x4040     # log + 60d（偏大副本）

        inst_log = object.__new__(cls)
        inst_log.p = _MemProc({
            a_older: log_raw - 96,
            a_too_old: log_raw - 48,
            a_floor_ok: log_raw - 12,
            a_above_1: log_raw + 24,
            a_above_2: log_raw + 24 * 60,
        })
        inst_log._log_date = lambda: log_raw

        pick_floor = inst_log._rank_fallback_date_hits(
            [a_above_2, a_too_old, a_above_1, a_floor_ok], None, lo, hi
        )
        check("兜底有日志时保留 >= log - 1 天副本（保留 log-12h、剔除 log-48h）",
              pick_floor == a_floor_ok,
              f"picked={hex(pick_floor)} expected={hex(a_floor_ok)}")

        pick_asc = inst_log._rank_fallback_date_hits(
            [a_above_2, a_too_old, a_above_1], None, lo, hi
        )
        check("兜底有日志时按升序选取下界之上的最小候选（选 log+24h 而非 log+60d）",
              pick_asc == a_above_1,
              f"picked={hex(pick_asc)} expected={hex(a_above_1)}")

        pick_below_all = inst_log._rank_fallback_date_hits(
            [a_older, a_too_old], None, lo, hi
        )
        check("兜底全部候选均低于 log-1天时降级按降序取最接近日志者",
              pick_below_all == a_too_old,
              f"picked={hex(pick_below_all)}")
    finally:
        acs.time.sleep = orig_sleep


def test_resources_offsets():
    print("\n[resources]  CCountry+0x11F8 与 7x16 字节资源数组实测行为")
    import game as G
    import offsets as O

    check("CO_RESOURCES is 0x11F8", G.CO_RESOURCES == 0x11F8, hex(G.CO_RESOURCES))
    check("RES_ARRAY is 0x60", G.RES_ARRAY == 0x60, hex(G.RES_ARRAY))
    check("RES_STRIDE is 0x10", G.RES_STRIDE == 0x10, hex(G.RES_STRIDE))
    check("seven resources", len(G.RESOURCE_NAMES) == 7)
    check("order is oil..coal", G.RESOURCE_NAMES ==
          ["oil", "aluminium", "rubber", "tungsten", "steel", "chromium", "coal"])

    # 构造离线假内存：在正确偏移 +0x11F8 放真实资源表，在旧 Linux 偏移 +0x11C0 放毒药诱饵
    co_ptr = 0x100000
    res_ptr = 0x200000
    poison_ptr = 0x300000
    expected_vals = [10.5, 21.0, 3.25, 44.0, 55.75, 6.0, 77.5]

    mem = {}

    def _put(addr, data):
        for i, b in enumerate(data):
            mem[addr + i] = b

    _put(co_ptr + G.CO_RESOURCES, struct.pack("<Q", res_ptr))
    _put(co_ptr + 0x11C0, struct.pack("<Q", poison_ptr))
    for idx, val in enumerate(expected_vals):
        _put(res_ptr + G.RES_ARRAY + idx * G.RES_STRIDE, struct.pack("<q", int(round(val * O.FIXED))))
        _put(poison_ptr + G.RES_ARRAY + idx * G.RES_STRIDE, struct.pack("<q", int(round(999.0 * O.FIXED))))

    class _ResProc:
        def __init__(self):
            self.u64_reads = []

        def read(self, addr, n):
            return bytes(mem.get(addr + i, 0) for i in range(n))

        def try_read(self, addr, n):
            return b""

        def u64(self, addr):
            self.u64_reads.append(addr)
            return struct.unpack("<Q", self.read(addr, 8))[0]

        def i64(self, addr):
            return struct.unpack("<q", self.read(addr, 8))[0]

    proc = _ResProc()
    g = object.__new__(G.Game)
    g.p = proc
    g._c = lambda tag=None: types.SimpleNamespace(ptr=co_ptr, tag="GER")
    g._oi = types.SimpleNamespace(
        class_of=lambda ptr: "CResourceManager" if ptr == res_ptr else None
    )
    g._oi_pid = None
    g._oi_world = None

    # 真实调用 Game.resources()：验证从 CO_RESOURCES (0x11F8) 读取 7 种资源且绝不访问旧偏移 0x11C0
    res = g.resources(include_trade=False, include_ledger=False)
    expected_map = dict(zip(G.RESOURCE_NAMES, expected_vals))
    got_map = {nm: res.get(nm) for nm in G.RESOURCE_NAMES}
    check("resources() 经由 CO_RESOURCES (0x11F8) 读出全部 7 种资源（非 0.0 且非 0x11C0 毒药）",
          got_map == expected_map
          and res.get("production") == expected_map
          and (co_ptr + G.CO_RESOURCES) in proc.u64_reads
          and (co_ptr + 0x11C0) not in proc.u64_reads,
          f"got={got_map} reads={[hex(a - co_ptr) for a in proc.u64_reads]}")

    # 真实调用 Game.country_subsystems()：验证 resources 子系统按 0x11F8 解析且从未硬编码读取 0x11C0
    proc.u64_reads.clear()
    subs = g.country_subsystems()
    res_sub = subs.get("resources") or {}
    any_11c0_offset = any(
        isinstance(v, dict) and str(v.get("offset") or "").lower() == "0x11c0"
        for v in subs.values()
    )
    check("country_subsystems() 使用 0x11F8 读取 resources 且绝不访问/硬编码 0x11C0",
          res_sub.get("offset") == hex(G.CO_RESOURCES)
          and res_sub.get("ptr") == hex(res_ptr)
          and res_sub.get("class") == "CResourceManager"
          and (co_ptr + 0x11C0) not in proc.u64_reads
          and not any_11c0_offset,
          f"resources_sub={res_sub}")

    # 7 条 16 字节记录恰好落在 +0x60 .. +0xD0（与实机分配器字界对齐）
    check("7 records end exactly at 0xD0",
          G.RES_ARRAY + 7 * G.RES_STRIDE == 0xD0, hex(G.RES_ARRAY + 7 * G.RES_STRIDE))


if __name__ == "__main__":
    test_date_signature()
    test_date_selection_order()
    test_resources_offsets()
    print("\n%s" % ("ALL PASS" if not FAILS else "FAILURES: %s" % FAILS))
    sys.exit(1 if FAILS else 0)
