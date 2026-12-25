"""2026-11-19 代码审查与优化轮次的离线行为回归测试。

无需活 hoi4.exe 进程即可验证全部 P0/P1 修复的行为正确性，
并确认关键设计降级与安全硬约束持续生效。
"""
import os
import struct
import sys
import types
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (os.path.join(ROOT, "calling"), ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

passed = 0
failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"  PASS  {name}")
        passed += 1
    else:
        print(f"  FAIL  {name}  {detail}")
        failed += 1


class _MemStub:
    """支持字节级读写与写入轨迹记录的离线内存桩。"""

    def __init__(self, base=0x140000000):
        self.base = int(base)
        self._bytes = {}
        self.writes = []

    def write(self, addr, data):
        addr = int(addr)
        raw = bytes(data)
        self.writes.append((addr, raw))
        for i, b in enumerate(raw):
            self._bytes[addr + i] = b

    def read(self, addr, size):
        addr = int(addr)
        return bytes(self._bytes.get(addr + i, 0) for i in range(int(size)))

    def u64(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def i32(self, addr):
        return struct.unpack("<i", self.read(addr, 4))[0]


def test_msvc_stdstring_32byte_layout():
    import cmdwin
    import game as gm
    import mem

    # 1) 真实调用 cmdwin._game_string 验证长字符串写入 32 字节 MSVC 堆布局 (<QQQQ) 与 SSO 短串布局
    p_cw = _MemStub()
    g_cw = types.SimpleNamespace(p=p_cw)
    alloc_addrs = [0x500000, 0x501000, 0x502000]
    alloc_sizes = []

    def _fake_alloc_cw(_g, sz):
        alloc_sizes.append(sz)
        return alloc_addrs.pop(0)

    long_text = "Panzer Division Elite 1939"
    long_bytes = long_text.encode("utf-8")
    short_text = "Infantry"
    with mock.patch.object(cmdwin, "alloc", side_effect=_fake_alloc_cw):
        sp_long = cmdwin._game_string(g_cw, long_text)
        sp_short = cmdwin._game_string(g_cw, short_text)

    hdr_long = struct.unpack("<QQQQ", p_cw.read(sp_long, 32))
    buf_long = p_cw.read(hdr_long[0], len(long_bytes) + 1)

    # 交叉用 mem.Proc.stdstring 回读验证 MSVC 布局完全自洽
    class _ReadBackProc(mem.Proc):
        def __init__(self, stub):
            self._stub = stub
            self._MSVC_STRING = True

        def try_read(self, addr, size):
            return self._stub.read(addr, size)

    rb = _ReadBackProc(p_cw)
    check(
        "cmdwin._game_string writes 32-byte MSVC heap layout (<QQQQ)",
        sp_long == 0x500000
        and alloc_sizes[:2] == [0x20, len(long_bytes) + 1]
        and hdr_long == (0x501000, 0, len(long_bytes), len(long_bytes))
        and buf_long == long_bytes + b"\x00"
        and rb.stdstring(sp_long) == long_text
        and rb.stdstring(sp_short) == short_text,
        f"hdr={hdr_long} buf={buf_long!r} rb_long={rb.stdstring(sp_long)!r}",
    )

    # 2) 真实调用 MacroMixin._pe_duplicate_template 验证长模板名按 32 字节 MSVC 堆布局写入 cmd+0x30
    p_gm = _MemStub()
    g_gm = object.__new__(gm.Game)
    g_gm.p = p_gm
    g_gm._c = lambda tag=None: types.SimpleNamespace(tag="GER", tag_id=1)
    g_gm.division_templates = lambda tag=None: [{"name": "Infanterie", "ptr": "0x7000"}]
    g_gm._pe_alloc_create_template_cmd = lambda cw, c, ref: (0x600000, None)
    g_gm._pe_create_template_cost = lambda cmd: 500000
    g_gm._pe_army_xp = lambda tag: 1000000
    g_gm.call = lambda addr, args, **kw: 1

    new_tpl_name = "Elite Mechanized Corps 1941"
    nb = new_tpl_name.encode("utf-8")
    with mock.patch.object(cmdwin, "alloc", return_value=0x610000) as m_alloc:
        res_dup = g_gm._pe_duplicate_template("Infanterie", tag="GER", new_name=new_tpl_name, dry_run=True)

    na = 0x600000 + 0x28 + 0x08
    hdr_dup = struct.unpack("<QQQQ", p_gm.read(na, 32))
    buf_dup = p_gm.read(0x610000, len(nb) + 1)
    rb_gm = _ReadBackProc(p_gm)
    check(
        "game._pe_duplicate_template writes 32-byte MSVC heap layout (<QQQQ)",
        res_dup.get("ok") is True
        and m_alloc.call_count == 1
        and hdr_dup == (0x610000, 0, len(nb), len(nb))
        and buf_dup == nb + b"\x00"
        and rb_gm.stdstring(na) == new_tpl_name,
        f"res={res_dup!r} hdr={hdr_dup} rb={rb_gm.stdstring(na)!r}",
    )


def test_mem_stdstring_and_scan_overlap():
    import mem

    class FakeProc(mem.Proc):
        def __init__(self, blob):
            self._blob = blob
            self._MSVC_STRING = True
            self.maps = [{"start": 0x10000, "end": 0x10000 + len(blob), "perms": "rw-p", "path": ""}]

        def try_read(self, addr, size):
            off = addr - 0x10000
            if off < 0 or off + size > len(self._blob):
                return None
            return self._blob[off:off + size]

    # Non-SSO empty string (n=0, cap=31) should return "", not None
    raw_empty = struct.pack("<QQQQ", 0x20000, 0, 0, 31)
    fp = FakeProc(raw_empty)
    check("mem.Proc.stdstring non-SSO empty string returns ''", fp.stdstring(0x10000) == "")

    # Corrupt n > cap should return None
    raw_bad = struct.pack("<QQQQ", 0x20000, 0, 40, 31)
    fp2 = FakeProc(raw_bad)
    check("mem.Proc.stdstring rejects n > cap", fp2.stdstring(0x10000) is None)

    # scan_value chunk-boundary overlap
    # Put needle across 8 MiB boundary (0x800000 - 4 .. 0x800000 + 4)
    buf = bytearray(0x800020)
    needle = b"\xDE\xAD\xBE\xEF\xCA\xFE\xBA\xBE"
    buf[0x7FFFFC:0x800004] = needle
    fp3 = FakeProc(bytes(buf))
    hits = fp3.scan_value(needle, align=4)
    check("mem.Proc.scan_value finds needle crossing 8 MiB chunk boundary",
          hits == [0x10000 + 0x7FFFFC], f"got={hits}")


def test_cmdwin_fake_vtable_size_cache():
    import cmdwin

    allocs = []

    class FakeP:
        base = 0x100000

        def read(self, addr, size):
            return b"\x11" * size

        def write(self, addr, data):
            pass

    class FakeG:
        p = FakeP()

    orig_alloc = cmdwin.alloc
    try:
        def fake_alloc(g, sz):
            ptr = 0x500000 + len(allocs) * 0x1000
            allocs.append((ptr, sz))
            return ptr

        cmdwin.alloc = fake_alloc
        g = FakeG()
        vt1 = cmdwin.fake_vtable(g, 0x2000, size=0xB0)
        vt2 = cmdwin.fake_vtable(g, 0x2000, size=0xB0)
        vt3 = cmdwin.fake_vtable(g, 0x2000, size=0x1D8)
        check("cmdwin.fake_vtable reuses cache for same size", vt1 == vt2)
        check("cmdwin.fake_vtable reallocates when larger size requested",
              vt3 != vt1 and len(allocs) == 2 and allocs[1][1] == 0x1D8)
    finally:
        cmdwin.alloc = orig_alloc


def test_events_win_can_execute_mask():
    import events_win

    class FakeP:
        def u64(self, addr):
            return 0x200000

    class FakeG:
        p = FakeP()

        def __init__(self, ret):
            self._ret = ret

        def call(self, slot, args, **kw):
            return self._ret

    check("events_win.can_execute masks high RAX bits (0x100 -> False)",
          events_win.can_execute(FakeG(0x100), 0x1000) is False)
    check("events_win.can_execute masks high RAX bits (0x101 -> True)",
          events_win.can_execute(FakeG(0x101), 0x1000) is True)


def test_peacewin_overflow_and_rbtree_guard():
    import cmdwin
    import peacewin

    # 1) peacewin.execute：what != "endturn" 时分配 0x30 字节，绝不越界写 cmd+0x30；endturn(0x38) 则正常写入 +0x30
    p_done = _MemStub()
    g_done = types.SimpleNamespace(p=p_done, call=lambda addr, args, **kw: 1)
    p_end = _MemStub()
    g_end = types.SimpleNamespace(p=p_end, call=lambda addr, args, **kw: 1)
    cmd_ptr = 0x700000
    alloc_log = []

    def _rec_alloc(_g, sz):
        alloc_log.append(sz)
        return cmd_ptr

    with mock.patch.object(peacewin, "live_conference", return_value=0x20000), \
         mock.patch.object(peacewin, "summary", return_value={"ok": True}), \
         mock.patch.object(cmdwin, "alloc", side_effect=_rec_alloc):
        peacewin.execute(g_done, "done", 7)
        peacewin.execute(g_end, "endturn", 7)

    max_done_end = max(a + len(d) for a, d in p_done.writes)
    done_idx = p_done.i32(cmd_ptr + 0x28)
    end_wrote_0x30 = any(a == cmd_ptr + 0x30 and len(d) == 8 for a, d in p_end.writes)
    check(
        "peacewin.execute guards cmd+0x30 write behind size >= 0x38",
        alloc_log == [0x30, 0x38]
        and max_done_end <= cmd_ptr + 0x30
        and done_idx == 7
        and end_wrote_0x30,
        f"allocs={alloc_log} max_done_end={hex(max_done_end)} end_0x30={end_wrote_0x30}",
    )

    # 2) peacewin.install_turn：当红黑树已有节点 (cur_sz > 0) 时必须抛异常且零写入；空树 (cur_sz == 0) 正常安装
    conf_addr = 0x20000
    head_addr = 0x30000
    p_nonempty = _MemStub()
    p_nonempty.write(conf_addr + peacewin.CONF_BID_MAP, struct.pack("<QQ", head_addr, 2))
    p_nonempty.writes.clear()
    g_nonempty = types.SimpleNamespace(p=p_nonempty)
    refused_err = None
    with mock.patch.object(cmdwin, "alloc", return_value=0x40000) as m_alloc_ne:
        try:
            peacewin.install_turn(g_nonempty, conf_addr, 1, 0x45000)
        except RuntimeError as exc:
            refused_err = str(exc)

    p_empty = _MemStub()
    p_empty.write(conf_addr + peacewin.CONF_BID_MAP, struct.pack("<QQ", head_addr, 0))
    g_empty = types.SimpleNamespace(p=p_empty)
    with mock.patch.object(cmdwin, "alloc", return_value=0x40000):
        installed = peacewin.install_turn(g_empty, conf_addr, 1, 0x45000)

    check(
        "peacewin.install_turn refuses overwriting non-empty RB-tree",
        refused_err is not None
        and "already has 2 entries" in refused_err
        and m_alloc_ne.call_count == 0
        and len(p_nonempty.writes) == 0
        and installed == 0x45000
        and p_empty.u64(conf_addr + peacewin.CONF_BID_MAP + 8) == 1,
        f"err={refused_err!r} installed={hex(installed)}",
    )

    # 3) peacewin.describe：验证从 act+0x20 读取 MSVC std::string 的 (len, cap)，分别覆盖 SSO 短串与堆长串
    p_desc = _MemStub()
    act_sso = 0x80000
    sso_text = b"annex_state"
    p_desc.write(act_sso + 0x08, struct.pack("<i", 3))
    p_desc.write(act_sso + 0x10, sso_text.ljust(16, b"\x00"))
    p_desc.write(act_sso + 0x20, struct.pack("<QQ", len(sso_text), 15))
    p_desc.write(act_sso + 0x30, struct.pack("<iii", 1, 2, 1))
    p_desc.write(act_sso + 0x48, struct.pack("<i", 64))
    p_desc.write(act_sso + 0x50, struct.pack("<i", 9))

    act_heap = 0x81000
    heap_buf = 0x90000
    heap_text = b"take_holland_provinces"
    p_desc.write(heap_buf, heap_text + b"\x00")
    p_desc.write(act_heap + 0x08, struct.pack("<i", 4))
    p_desc.write(act_heap + 0x10, struct.pack("<QQ", heap_buf, 0))
    p_desc.write(act_heap + 0x20, struct.pack("<QQ", len(heap_text), 31))

    g_desc = types.SimpleNamespace(p=p_desc)
    with mock.patch.object(peacewin, "_action_cost", return_value=120):
        d_sso = peacewin.describe(g_desc, act_sso)
        d_heap = peacewin.describe(g_desc, act_heap)

    check(
        "peacewin.describe reads MSVC std::string size/cap at +0x20",
        d_sso["name"] == "annex_state"
        and d_sso["state"] == 64
        and d_sso["cost"] == 120
        and d_heap["name"] == "take_holland_provinces",
        f"sso={d_sso!r} heap={d_heap!r}",
    )


def test_legality_not_unknown_government():
    import legality
    st = {"tag": "GER", "government": None, "focuses": set()}
    unk = []
    # NOT { has_government = communism } when government is unknown must NOT reject
    res = legality._eval("NOT = { has_government = communism }", st, unk)
    check("legality._eval NOT(unknown government) does not falsely reject",
          res is True and len(unk) == 1, f"res={res} unk={unk}")
    # Known matching government inside NOT must still reject
    st2 = {"tag": "SOV", "government": "communism", "focuses": set()}
    unk2 = []
    res2 = legality._eval("NOT = { has_government = communism }", st2, unk2)
    check("legality._eval NOT(known matching government) rejects",
          res2 is False and len(unk2) == 0, f"res={res2}")


def test_ragemicro_removed():
    check("deprecated Linux-era calling/ragemicro.py has been removed",
          not os.path.exists(os.path.join(ROOT, "calling", "ragemicro.py")))


def test_movemicro_halt_tuple_unpack():
    import movemicro
    import unitorders

    # 构造两个正在强攻敌省 200 的残血师：unitorders.halt 分别返回 (True, "") 与 (False, "cannot_halt_now")
    # 若未解包元组，(False, "cannot_halt_now") 为非空真值会被误归入 halted
    st = {
        "ours_by": {
            100: [
                {"ptr": 0x1001, "moving": True, "str_pct": 0.15, "org": 5.0, "path": [200]},
                {"ptr": 0x1002, "moving": True, "str_pct": 0.10, "org": 3.0, "path": [200]},
            ]
        },
        "owners": {100: "GER", 200: "HOL"},
        "own_tags": {"GER"},
    }
    returns = {
        0x1001: (True, ""),
        0x1002: (False, "cannot_halt_now"),
    }
    with mock.patch.object(unitorders, "halt", side_effect=lambda _g, ptr: returns[ptr]):
        halted, failed = movemicro._halt_dying_attacks(object(), st)

    check(
        "movemicro._halt_dying_attacks unpacks (ok, err) from unitorders.halt",
        len(halted) == 1
        and halted[0]["division"] == "0x1001"
        and len(failed) == 1
        and failed[0]["division"] == "0x1002"
        and failed[0].get("error") == "cannot_halt_now",
        f"halted={halted!r} failed={failed!r}",
    )


def test_turnloop_pp_none_and_until_date():
    import api
    from autopilot.turnloop import loop as turnloop

    prev = {"political_power": None}
    cur = {"political_power": 150}
    res = turnloop.wake_reasons(prev, cur, pp_threshold=100)
    check("turnloop.diff handles prev['political_power'] is None",
          any("political power reached 150" in x for x in res), f"res={res}")

    # 1) 真实调用 _prepare_wait_window：start_hours=None 时必须保留 target_hours 作为 deadline_hours
    target_tuple = (1939, 9, 1, 1)
    expected_target_h = api.parts_to_date(*target_tuple)
    fake_g = types.SimpleNamespace(p=None)
    with mock.patch.object(turnloop, "_init_est_dps", return_value=2.0):
        sh, th, dl, _ = turnloop._prepare_wait_window(
            fake_g,
            base={"date_raw": None, "date": None},
            signals=(),
            st=turnloop.WaitState(),
            max_days=7,
            until_date=target_tuple,
            wartime_micro=False,
        )
        # 对照：start_hours 已知时取 min(start + max_days*24, target_hours)
        sh2, _th2, dl2, _ = turnloop._prepare_wait_window(
            fake_g,
            base={"date_raw": expected_target_h - 48, "date": "1939.08.30.01"},
            signals=(),
            st=turnloop.WaitState(),
            max_days=7,
            until_date=target_tuple,
            wartime_micro=False,
        )

    # 2) 真实驱动 TurnLoop.wait：首帧 date_raw=None、下一帧到达目标日期，正确以 target date 唤醒
    snaps = [
        {"date_raw": None, "date": None, "peace_open": False},
        {"date_raw": expected_target_h, "date": "1939.09.01.01", "peace_open": False},
    ]
    tl = turnloop.TurnLoop(fake_g, poll=0.01, pause_on_wake=False)
    with mock.patch.object(turnloop, "run_pre_wait_gates", return_value=None), \
         mock.patch.object(turnloop, "apply_fast_forward"), \
         mock.patch.object(turnloop, "snapshot", side_effect=snaps), \
         mock.patch.object(turnloop, "_init_est_dps", return_value=2.0), \
         mock.patch.object(turnloop, "_sleep_interruptible", return_value=False), \
         mock.patch.object(turnloop, "check_stuck_paused"), \
         mock.patch.object(turnloop, "step_autopilot", side_effect=lambda g, p, c, r, s, st, iv, sn: (c, r, False, False)), \
         mock.patch.object(turnloop, "poll_assault_machines", return_value=(False, None, False, None)), \
         mock.patch.object(turnloop, "step_red_dots_and_obsolete", side_effect=lambda g, p, c, r, *a: (c, [], False, False)), \
         mock.patch.object(turnloop, "step_housekeep_and_wartime"), \
         mock.patch.object(turnloop, "build_wake_payload", side_effect=lambda g, p, c, reasons, st, **kw: {"reasons": list(reasons)}):
        wait_res = tl.wait(max_days=7, until_date=target_tuple, signals=(), poll=0.01, timeout_seconds=5)

    check(
        "turnloop.wait preserves target_hours when start_hours is None",
        sh is None
        and th == expected_target_h
        and dl == expected_target_h
        and sh2 == expected_target_h - 48
        and dl2 == expected_target_h
        and any("target date" in r for r in wait_res.get("reasons", [])),
        f"sh={sh} th={th} dl={dl} wait_res={wait_res!r}",
    )


def test_offsets_win_no_linux_bleed():
    import offsets_win as W
    check("offsets_win.FP_COMPLETED is explicitly None", W.FP_COMPLETED is None)
    check("offsets_win.GS_PLAYER_TAG_ALT is explicitly None", W.GS_PLAYER_TAG_ALT is None)
    check("offsets_win.CO_CAPITAL_STATE is verified PE 0x1018 (not Linux 0xFF0)",
          W.CO_CAPITAL_STATE == 0x1018 and W.CO_CAPITAL_STATE != 0xFF0)


def test_hard_constraints_intact():
    import armyops_win
    check("Hard constraint: armyops_win.RAW_OFFENSIVE_CTOR_ALLOWED remains False",
          armyops_win.RAW_OFFENSIVE_CTOR_ALLOWED is False)
    _mcp_dir = os.path.join(ROOT, "mcp")
    if _mcp_dir not in sys.path:
        sys.path.insert(0, _mcp_dir)
    import server as _mcp_srv
    check("Hard constraint: hoi4_rage_micro has been retired from mcp/server.py",
          "hoi4_rage_micro" not in _mcp_srv.HANDLERS)
    check("Hard constraint: MAX_PAUSE_HOURS = 300 intact in mcp/server.py",
          _mcp_srv.MAX_PAUSE_HOURS == 300)


def main():
    test_msvc_stdstring_32byte_layout()
    test_mem_stdstring_and_scan_overlap()
    test_cmdwin_fake_vtable_size_cache()
    test_events_win_can_execute_mask()
    test_peacewin_overflow_and_rbtree_guard()
    test_legality_not_unknown_government()
    test_ragemicro_removed()
    test_movemicro_halt_tuple_unpack()
    test_turnloop_pp_none_and_until_date()
    test_offsets_win_no_linux_bleed()
    test_hard_constraints_intact()
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
