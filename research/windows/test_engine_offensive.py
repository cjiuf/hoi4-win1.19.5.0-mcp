# -*- coding: utf-8 -*-
"""离线单测：armyops_win.engine_offensive（2026-11-20 §108.5 后重新启用）。

时间线：
  * §106（c0a9baf）：arg8=1 → 路径B 理论；
  * §107（12fecbc）：实机推翻——空态下恒等表快路径 AV，硬禁用；
  * §108（eb57fb3）：静态闭环——缺的是 front-context 层（UI 每帧刷新
    0xF711E0 维护，命令/Execute 路径里没有）；
  * §108.5 第 1 步实机通过（2026-11-20，UI 手画线后
    COUNTRIES[GER]+0x168 非空、边境省 +0xd0 指入其中）→ 重新启用。

现在的契约（离线行为可测）：
  1. 空省份触发自动按 controller area 选省，会读取进程（NoTouchG 抛 AssertionError）；
  2. front-context 层（COUNTRIES[tag]+0x174）为空时直接拒绝且零注入调用；
  3. 无显式省份时按根订单 controller area 自动选省（无匹配则拒绝，有匹配则自动填入）；
  4. mode-3 路径精确以 `(cmd, og, pa, root, darr, 0, 1, 0, 0)` 调用 ctor、校验
     `cmd+0x6d == 1 && cmd+0x6e == 0` 字节守卫，且绝不写入全局 G-gate 地址；
  5. 常量：G 门 / G_GAMESTATE / GS_COUNTRIES / 0xF711E0。

跑法：
    cd <repo>
    python research/windows/test_engine_offensive.py
"""
import os
import struct
import sys
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
for _p in (_ROOT, os.path.join(_ROOT, "calling")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import armyops_win as A                                    # noqa: E402
import cmdwin                                              # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print("  ok  %s" % name)
    else:
        print("  FAIL %s %s" % (name, detail))
        FAILURES.append(name)


class NoTouchG:
    """碰任何属性即失败：空省份路径不允许读进程。"""
    def __getattr__(self, name):
        raise AssertionError("engine_offensive touched g.%s" % name)


class _FakeProc:
    """可记录写入地址的离线字节内存桩，用于完整运行 engine_offensive。"""

    def __init__(self, base=0x140000000):
        self.base = base
        self.mem = {}
        self.writes = []

    def va(self, rva):
        return self.base + int(rva)

    def read(self, addr, n):
        return bytes(self.mem.get(int(addr) + i, 0) for i in range(int(n)))

    def write(self, addr, data):
        raw = bytes(data)
        self.writes.append((int(addr), raw))
        for i, b in enumerate(raw):
            self.mem[int(addr) + i] = b

    def seed(self, addr, data):
        """初始化测试夹具内存（不计入被测函数的运行期 writes）。"""
        for i, b in enumerate(bytes(data)):
            self.mem[int(addr) + i] = b

    def u64(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def i32(self, addr):
        return struct.unpack("<i", self.read(addr, 4))[0]

    def u8(self, addr):
        return self.mem.get(int(addr), 0)


def _build_offline_fixture(
    *,
    front_ctx_count=1,
    matching_prov_ids=(501, 502),
    ctor_b6d=1,
    ctor_b6e=0,
):
    """构造可供 engine_offensive 完整跑通的离线游戏/内存夹具。"""
    p = _FakeProc()
    og = 0x20000000
    root = 0x21000000
    front_ptr = 0x22000000
    area_ptr = 0x23000000
    div_ptr = 0x24000000
    gs_ptr = 0x25000000
    ctable = 0x26000000
    cc_ptr = 0x27000000
    prov_tbl = 0x28000000
    tag_id = 1

    # COrdersGroup+0x3C = tag_id，G_GAMESTATE -> GS_COUNTRIES[tag] -> +0x174 (front-context 层计数)
    p.seed(og + 0x3C, struct.pack("<i", tag_id))
    p.seed(p.va(A.G_GAMESTATE), struct.pack("<Q", gs_ptr))
    p.seed(gs_ptr + A.GS_COUNTRIES, struct.pack("<Q", ctable))
    p.seed(ctable + 8 * tag_id, struct.pack("<Q", cc_ptr))
    p.seed(cc_ptr + 0x174, struct.pack("<i", int(front_ctx_count)))

    # 根订单 handle（front_context_readonly 读取 root+0x258 -> 匹配 fronts() 中 front+0x70）
    p.seed(root + 0x258, struct.pack("<ii", A.HANDLE_FRONT, 7))
    p.seed(front_ptr + 0x70, struct.pack("<Q", area_ptr))

    # 省表（gs+0x2B0 / +0x2BC）：供 _scan_ctx_matching_provs 按 CProvince+0xD0 == area_ptr 自动推导
    max_pid = max(matching_prov_ids, default=10) + 2
    p.seed(gs_ptr + 0x2B0, struct.pack("<Q", prov_tbl))
    p.seed(gs_ptr + 0x2BC, struct.pack("<i", max_pid))
    prov_ptrs = {}
    for pid in range(1, max_pid):
        pptr = 0x29000000 + pid * 0x200
        prov_ptrs[pid] = pptr
        p.seed(prov_tbl + 8 * pid, struct.pack("<Q", pptr))
        p.seed(pptr + 0xD0, struct.pack("<Q", area_ptr if pid in matching_prov_ids else 0x23999000))

    # 合法 CArmy*（真实通过 validate_division_ptrs）
    p.seed(div_ptr, struct.pack("<Q", p.base + A.CARMY_VT))
    p.seed(div_ptr + A.CARMY_HANDLE, struct.pack("<II", 52, 101))

    # 在 FN_NEW_OFFENSIVE_CMD 写入合法 prologue + lea rax, [rip+rel] -> VT_OFFENSIVE，真实通过 _stores_vtable
    rel = A.VT_OFFENSIVE - (A.FN_NEW_OFFENSIVE_CMD + 5 + 7)
    code_stub = b"\x48\x89\x5c\x24\x08\x48\x8d\x05" + struct.pack("<i", rel) + b"\x90" * 0x180
    p.seed(p.va(A.FN_NEW_OFFENSIVE_CMD), code_stub)

    state = {"children": [], "exec_set": []}

    class _FakeGame:
        def __init__(self):
            self.p = p
            self._inj = object()
            self.calls = []
            self.attached = 0

        def attach(self):
            self.attached += 1

        def detach(self):
            self.attached -= 1

        def province_ptr(self, pid):
            return prov_ptrs.get(int(pid), 0)

        def call(self, addr, args, **kw):
            self.calls.append((int(addr), tuple(args)))
            if addr == p.va(A.FN_NEW_OFFENSIVE_CMD):
                cmd_ptr = int(args[0])
                p.write(cmd_ptr, struct.pack("<Q", p.base + A.VT_OFFENSIVE))
                p.write(cmd_ptr + 0x68, struct.pack("<i", 1))
                p.write(cmd_ptr + 0x6D, struct.pack("<B", int(ctor_b6d)))
                p.write(cmd_ptr + 0x6E, struct.pack("<B", int(ctor_b6e)))
                return cmd_ptr
            if addr == p.va(A.FN_OFFENSIVE_CANEXE):
                return 1
            if addr == p.va(A.FN_OFFENSIVE_EXECUTE):
                state["children"].append({
                    "id": 99, "type": A.ORDER_TYPE_OFFENSIVE, "root": 1,
                    "ptr": hex(0x2A000000), "assigned": 2, "executing": 0,
                })
                return 1
            return 0

    g = _FakeGame()
    return g, p, og, root, front_ptr, div_ptr, state


def _run_engine_offensive_offline(g, og, root, front_ptr, div_ptr, state, *, provinces=None):
    alloc_cursor = [0x30000000]
    alloc_log = []
    fake_vt_log = []

    def _fake_alloc(_g, sz):
        addr = alloc_cursor[0]
        alloc_cursor[0] += max(0x100, ((int(sz) + 0xFF) // 0x100) * 0x100)
        alloc_log.append((addr, int(sz)))
        return addr

    def _fake_attach_vt(_g, cmd_ptr, vt_rva):
        fake_vt_log.append((int(cmd_ptr), int(vt_rva)))
        return g.p.va(vt_rva)

    def _fake_set_exec(_g, ptr, flag):
        state["exec_set"].append((ptr, bool(flag)))
        for c in state["children"]:
            if c["ptr"] == ptr:
                c["executing"] = 1 if flag else 0
        return True, ""

    fake_orders = [{"id": 1, "type": 2, "ptr": hex(root)}]
    fake_fronts = [{"ptr": front_ptr, "handle": [A.HANDLE_FRONT, 7], "provinces": [], "sections": []}]

    with mock.patch.object(A, "orders", return_value=fake_orders), \
         mock.patch.object(A, "fronts", return_value=fake_fronts), \
         mock.patch.object(A, "order_children", side_effect=lambda _g, _og: list(state["children"])), \
         mock.patch.object(A, "set_order_executing", side_effect=_fake_set_exec), \
         mock.patch.object(cmdwin, "alloc", side_effect=_fake_alloc), \
         mock.patch.object(cmdwin, "attach_fake_vtable", side_effect=_fake_attach_vt):
        res = A.engine_offensive(g, og, 1, provinces, divisions=[div_ptr], write_executing=True)
    return res, alloc_log, fake_vt_log


def test_offline_guards_and_mode3_behavior():
    print("== engine_offensive: §108/§109 guards verified via offline execution ==")

    # 1. front-context 层（COUNTRIES[tag]+0x174）为空时立即拒绝且零调用、零写入
    g1, p1, og1, root1, fp1, dp1, st1 = _build_offline_fixture(front_ctx_count=0)
    (ok1, err1, info1), _, _ = _run_engine_offensive_offline(g1, og1, root1, fp1, dp1, st1, provinces=[501])
    check("front-context empty refuses before any call/write",
          (not ok1) and ("front-context layer empty" in err1) and info1 == {}
          and g1.calls == [] and p1.writes == [],
          repr((ok1, err1, g1.calls)))

    # 2. controller-area 自动选省：无匹配敌省时拒绝并报告 controller area
    g2, p2, og2, root2, fp2, dp2, st2 = _build_offline_fixture(matching_prov_ids=())
    (ok2, err2, _), _, _ = _run_engine_offensive_offline(g2, og2, root2, fp2, dp2, st2, provinces=None)
    check("controller-area auto-select refuses when no province matches",
          (not ok2) and ("controller area" in err2) and g2.calls == [],
          repr((ok2, err2)))

    # 3. controller-area 自动选省命中 + mode-3 参数 (cmd, og, pa, root, darr, 0, 1, 0, 0) + 零 G-gate 写入
    g3, p3, og3, root3, fp3, dp3, st3 = _build_offline_fixture(matching_prov_ids=(501, 502))
    (ok3, err3, info3), _, vt3 = _run_engine_offensive_offline(g3, og3, root3, fp3, dp3, st3, provinces=None)
    ctor_calls = [args for fn, args in g3.calls if fn == p3.va(A.FN_NEW_OFFENSIVE_CMD)]
    canexe_calls = [args for fn, args in g3.calls if fn == p3.va(A.FN_OFFENSIVE_CANEXE)]
    exec_calls = [args for fn, args in g3.calls if fn == p3.va(A.FN_OFFENSIVE_EXECUTE)]
    gate_va = p3.va(A.FN_OFFENSIVE_GATE)
    wrote_gate = any(addr <= gate_va < addr + len(raw) for addr, raw in p3.writes)

    check("controller-area auto-select picks matching provinces and succeeds",
          ok3 and err3 == "" and info3.get("target_provinces") == [501, 502]
          and info3.get("children_executing") == [99],
          repr((ok3, err3, info3)))
    check("mode-3 ctor invoked with exact args (cmd, og, pa, root, darr, 0, 1, 0, 0)",
          len(ctor_calls) == 1
          and ctor_calls[0][1] == og3
          and ctor_calls[0][3] == root3
          and ctor_calls[0][5:] == (0, 1, 0, 0)
          and len(canexe_calls) == 1 and len(exec_calls) == 1
          and len(vt3) == 1 and vt3[0][1] == A.VT_OFFENSIVE,
          repr((ctor_calls, canexe_calls, exec_calls, vt3)))
    check("no write ever touches FN_OFFENSIVE_GATE on mode-3 path",
          not wrote_gate,
          "gate_va=%#x" % gate_va)

    # 4. +0x6d/+0x6e 字节守卫：任一字节非 (1, 0) 必须阻断 CanExecute 与 Execute
    g4a, p4a, og4a, root4a, fp4a, dp4a, st4a = _build_offline_fixture(ctor_b6d=0, ctor_b6e=0)
    (ok4a, err4a, _), _, _ = _run_engine_offensive_offline(g4a, og4a, root4a, fp4a, dp4a, st4a, provinces=[501])
    check("+0x6d=0 rejected before CanExecute/Execute",
          (not ok4a) and ("cmd+0x6d=0" in err4a)
          and all(fn == p4a.va(A.FN_NEW_OFFENSIVE_CMD) for fn, _ in g4a.calls),
          repr((ok4a, err4a, g4a.calls)))

    g4b, p4b, og4b, root4b, fp4b, dp4b, st4b = _build_offline_fixture(ctor_b6d=1, ctor_b6e=1)
    (ok4b, err4b, _), _, _ = _run_engine_offensive_offline(g4b, og4b, root4b, fp4b, dp4b, st4b, provinces=[501])
    check("+0x6e=1 rejected before CanExecute/Execute",
          (not ok4b) and ("cmd+0x6e=1" in err4b)
          and all(fn == p4b.va(A.FN_NEW_OFFENSIVE_CMD) for fn, _ in g4b.calls),
          repr((ok4b, err4b, g4b.calls)))


def main():
    print("== engine_offensive: no-province = auto-select (§109) ==")
    # §109: empty provinces no longer refuses -- it auto-selects provinces
    # whose controller area matches the root's (0x10BB5A0).  That path reads
    # g.p first, so NoTouchG raises: not a blanket refusal any more.
    try:
        A.engine_offensive(NoTouchG(), 0xdeadbeef, 1, None)
        check("auto-select reads process (not refusal)", False,
              "returned without touching g")
    except AssertionError:
        check("auto-select reads process (not refusal)", True)

    print("== engine_offensive: live-path now requires a process ==")
    try:
        A.engine_offensive(NoTouchG(), 0xdeadbeef, 1, [104, 9281])
        check("raises on NoTouchG (not a blanket refusal)", False,
              "returned without touching g")
    except AssertionError:
        check("raises on NoTouchG (not a blanket refusal)", True)

    test_offline_guards_and_mode3_behavior()

    print("== engine_offensive: constants ==")
    check("FN_OFFENSIVE_EXECUTE == 0x18D9070", A.FN_OFFENSIVE_EXECUTE == 0x18D9070)
    check("FN_OFFENSIVE_CANEXE == 0x18DF550", A.FN_OFFENSIVE_CANEXE == 0x18DF550)
    check("FN_NEW_OFFENSIVE_CMD == 0x18C9840", A.FN_NEW_OFFENSIVE_CMD == 0x18C9840)
    check("VT_OFFENSIVE == 0x2A853A0", A.VT_OFFENSIVE == 0x2A853A0)
    check("FN_OFFENSIVE_GATE == 0x33DDAB7 (ctor +0x6e = arg8 && G)",
          getattr(A, "FN_OFFENSIVE_GATE", 0) == 0x33DDAB7)
    check("G_GAMESTATE == 0x33DD6B0 (sync offsets_win)",
          getattr(A, "G_GAMESTATE", 0) == 0x33DD6B0)
    check("GS_COUNTRIES == 0x310 (sync offsets_win)",
          getattr(A, "GS_COUNTRIES", 0) == 0x310)
    check("FN_UI_FRONTCTX_REFRESH == 0xF711E0 (§108 UI per-frame refresh)",
          getattr(A, "FN_UI_FRONTCTX_REFRESH", 0) == 0xF711E0)

    print()
    if FAILURES:
        print("FAILED: %d" % len(FAILURES))
        for f in FAILURES:
            print("  - %s" % f)
        sys.exit(1)
    print("all assertions passed")


if __name__ == "__main__":
    main()
