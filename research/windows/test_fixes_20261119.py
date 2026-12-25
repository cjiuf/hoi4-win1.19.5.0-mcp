"""Offline regressions for the 2026-11-19 bug-fix round.

Runs with no game attached.  Each check is a plain assertion so it can be wired
into the usual pytest-less runner:

    python research/windows/test_fixes_20261119.py

Covers:
  * techdata parses the script `XOR = { ... }` block (the reason
    fill_research could start concentrated_industry AND dispersed_industry);
  * events_win.scope_copy_in rebases every pointer that aliases the source
    CEventScope onto the destination, and scope_copy_out restores the bytes;
  * the event success criterion is per-event-id, not "pending count dropped".
"""
import os
import struct
import sys
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
for _p in (ROOT, os.path.join(ROOT, "calling")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

FAILED = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (("  " + detail) if detail else ""))
    if not cond:
        FAILED.append(name)


# --------------------------------------------------------------- techdata XOR
def test_tech_xor():
    import techdata
    t = techdata.load(force=True)
    check("techdata: 552+ technologies parsed", len(t) > 500, "n=%d" % len(t))
    ci = (t.get("concentrated_industry") or {}).get("xor") or []
    di = (t.get("dispersed_industry") or {}).get("xor") or []
    check("concentrated_industry XOR dispersed_industry",
          "dispersed_industry" in ci, str(ci))
    check("dispersed_industry XOR concentrated_industry",
          "concentrated_industry" in di, str(di))
    mt = (t.get("improved_machine_tools") or {}).get("xor") or []
    check("improved_machine_tools has no XOR", mt == [], str(mt))


# ------------------------------------------------------------- scope copy in
class FakeP(object):
    def __init__(self):
        self.mem = {}
        self.base = 0x140000000
        self.u64v = None

    def _read(self, addr, n):
        return bytes(self.mem.get(addr + i, 0) for i in range(n))

    def read(self, addr, n):
        return self._read(addr, n)

    def write(self, addr, data):
        for i, b in enumerate(data):
            self.mem[addr + i] = b

    def u64(self, addr):
        return struct.unpack("<Q", self._read(addr, 8))[0]


class FakeG(object):
    def __init__(self, p):
        self.p = p


def test_scope_copy():
    import events_win as ew
    p = FakeP()
    src = 0x200000
    dst = 0x300000                      # command base
    sc = dst + ew.SEL_SCOPE_OFF         # the inline scope lives at cmd+0x38

    # default-ctor shape: vt, 0, 1, seed, three self pointers, then payload
    p.write(src, struct.pack("<Q", p.base + ew.SCOPE_VT))
    p.write(src + 8, struct.pack("<i", 0))
    p.write(src + 0xC, struct.pack("<i", 1))
    p.write(src + 0x10, struct.pack("<i", 0x5EA6BA9E))
    for off in (0x18, 0x20, 0x28):
        p.write(src + off, struct.pack("<Q", src))        # self pointers
    p.write(src + 0x30, struct.pack("<Q", src + 0x40))    # aliases own buffer
    p.write(src + 0x40, struct.pack("<Q", 0xDEADBEEF00))  # external heap ptr

    # destination starts as the factory's empty scope
    p.write(sc, struct.pack("<Q", p.base + ew.SCOPE_VT))
    p.write(sc + 0x18, struct.pack("<Q", sc))
    orig = p.read(sc, ew.SEL_SCOPE_SIZE)

    saved = ew.scope_copy_in(FakeG(p), dst, src)
    check("scope_copy_in returns the original bytes",
          isinstance(saved, (bytes, bytearray)) and len(saved) == ew.SEL_SCOPE_SIZE)

    got = [struct.unpack("<Q", p.read(sc + o, 8))[0] for o in (0x18, 0x20, 0x28)]
    check("scope copy: self pointers rebased onto dst",
          got == [sc, sc, sc], str([hex(x) for x in got]))
    alias = struct.unpack("<Q", p.read(sc + 0x30, 8))[0]
    check("scope copy: pointer into source body rebased",
          alias == sc + 0x40, hex(alias))
    heap = struct.unpack("<Q", p.read(sc + 0x40, 8))[0]
    check("scope copy: external heap pointer copied verbatim",
          heap == 0xDEADBEEF00, hex(heap))
    vt = struct.unpack("<Q", p.read(sc, 8))[0]
    check("scope copy: vtable preserved", vt == p.base + ew.SCOPE_VT, hex(vt))

    ew.scope_copy_out(FakeG(p), dst, saved)
    check("scope_copy_out restores the factory bytes",
          p.read(sc, ew.SEL_SCOPE_SIZE) == orig)


# ---------------------------------------------------------- event ok criterion
def test_event_ok_semantics():
    """离线行为验证：按 event_id 判定事件消除（不靠 pending 总数），且投递前复制作用域、事后还原。"""
    import cmdwin
    import events_win as ew

    def _run_case(before_ids, after_ids):
        p = FakeP()
        src = 0x200000
        cmd = 0x300000
        sc = cmd + ew.SEL_SCOPE_OFF

        # 构造待决记录里的合法 CEventScope（带自指针与外部堆指针）
        p.write(src, struct.pack("<Q", p.base + ew.SCOPE_VT))
        for off in (0x18, 0x20, 0x28):
            p.write(src + off, struct.pack("<Q", src))
        p.write(src + 0x40, struct.pack("<Q", 0xCAFEBABE00))

        # 构造命令工厂初始内联作用域字节
        p.write(sc, struct.pack("<Q", p.base + ew.SCOPE_VT))
        p.write(sc + 0x18, struct.pack("<Q", sc))
        p.write(sc + 0x40, struct.pack("<Q", 0x1111111111))
        orig_scope = p.read(sc, ew.SEL_SCOPE_SIZE)

        def _rows(ids):
            return [
                {
                    "slot": i + 1,
                    "event_id": eid,
                    "event_ptr": hex(0x400000 + i * 0x100),
                    "scope": hex(src),
                    "owner_tag": "GER",
                }
                for i, eid in enumerate(ids)
            ]

        state = {"posted": False, "scope_at_post": None}

        def _fake_pending(_g):
            return _rows(after_ids if state["posted"] else before_ids)

        def _fake_post_drained(_g, c, seconds=2.0):
            # 在投递瞬间抓拍命令内联作用域，验证 scope_copy_in 确已于 post 前生效
            state["scope_at_post"] = p.read(int(c) + ew.SEL_SCOPE_OFF, ew.SEL_SCOPE_SIZE)
            state["posted"] = True
            return {"posted": 1, "drained": True}

        g = FakeG(p)
        g._inj = object()
        opts = [{"index": 1, "applicable": True, "trigger": "", "name_key": "germany.1.a"}]
        with mock.patch.object(ew, "pending", side_effect=_fake_pending), \
             mock.patch.object(ew, "applicable_options", return_value=opts), \
             mock.patch.object(ew, "info", return_value=None), \
             mock.patch.object(ew, "make_select_option", return_value=cmd), \
             mock.patch.object(ew, "can_execute", return_value=True), \
             mock.patch.object(cmdwin, "fake_vtable", return_value=p.base + ew.SEL_VT), \
             mock.patch.object(cmdwin, "post_drained", side_effect=_fake_post_drained):
            res = ew.select_option(g, index=1, event_id="germany.1", tag="GER", write=True)
        return res, state["scope_at_post"], p.read(sc, ew.SEL_SCOPE_SIZE), orig_scope, sc

    # 场景 A：链式后续事件立即入队导致总数 1->1 不变，但目标 event_id 已消失 -> 应判成功
    res_chain, scope_at_post, scope_after, orig_scope, sc = _run_case(["germany.1"], ["germany.2"])
    check("event success judged by event id even when pending count stays equal (1->1)",
          res_chain.get("ok") is True
          and res_chain.get("event_still_pending") is False
          and res_chain.get("pending_before") == 1
          and res_chain.get("pending_after") == 1,
          repr(res_chain))

    rebased_ptrs = (
        [struct.unpack_from("<Q", scope_at_post, off)[0] for off in (0x18, 0x20, 0x28)]
        if scope_at_post else []
    )
    copied_payload = struct.unpack_from("<Q", scope_at_post, 0x40)[0] if scope_at_post else 0
    check("event command copies & rebases record scope before post",
          res_chain.get("scope_copied") is True
          and rebased_ptrs == [sc, sc, sc]
          and copied_payload == 0xCAFEBABE00,
          "rebased=%r payload=%#x" % ([hex(x) for x in rebased_ptrs], copied_payload))
    check("event command restores factory scope bytes after post",
          scope_after == orig_scope)

    # 场景 B：其他事件消失导致总数 2->1 减少，但目标 event_id 仍在队列中 -> 必须判失败
    res_still, _, _, _, _ = _run_case(["germany.1", "news.1"], ["germany.1"])
    check("event failure detected when same event id remains despite pending count drop (2->1)",
          res_still.get("ok") is False
          and res_still.get("event_still_pending") is True
          and res_still.get("pending_before") == 2
          and res_still.get("pending_after") == 1,
          repr(res_still))


def main():
    test_tech_xor()
    test_scope_copy()
    test_event_ok_semantics()
    print()
    if FAILED:
        print("FAILED: %d -> %s" % (len(FAILED), FAILED))
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
