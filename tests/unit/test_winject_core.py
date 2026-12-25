# -*- coding: utf-8 -*-
"""calling/process/winject 纯逻辑层（_winject_asm / _winject_state）与注入调度离线单元测试。"""
from __future__ import annotations

import ctypes
import os
import struct
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
for _p in (ROOT, CALLING):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from process import _winject_asm as _asm  # noqa: E402
from process import _winject_state as _state  # noqa: E402

W = None
if sys.platform == "win32":
    from process import winject as W  # noqa: E402


class TestWinjectAsm(unittest.TestCase):
    """覆盖 x64 Windows ABI 汇编编码、栈帧对齐、双页布局与控制台载荷打包。"""

    def test_scratch_layout_and_frame_alignment(self):
        lay = _asm.scratch_layout(0x20000000)
        self.assertEqual(lay["stub"], 0x20000000)
        self.assertEqual(lay["data"], 0x20001000)
        self.assertGreaterEqual(lay["res"], lay["data"])
        self.assertGreaterEqual(lay["flag"], lay["data"])
        self.assertEqual(lay["rsp"] % 16, 8)
        self.assertEqual(lay["payload"], 0x20000000 + _asm.PAYLOAD_OFF)

        # 非 16 字节对齐基址导致 rsp % 16 != 8 时拒绝
        with self.assertRaises(ValueError):
            _asm.scratch_layout(0x20000004)

        # 0..10 参数栈帧均需满足 frame % 16 == 8 且预留 >= 0x20 shadow + extra*8
        for n in range(11):
            frame = _asm.compute_frame_size(n)
            self.assertEqual(frame % 16, 8)
            self.assertGreaterEqual(frame, 0x28 + max(0, n - 4) * 8)
            self.assertEqual((lay["rsp"] - frame) % 16, 0)

    def test_build_call_stub_zero_four_and_many_args(self):
        fn = 0x7FF601234567
        res = 0x20001000
        flag = 0x20001010

        # 0 参数：全部寄存器清零，末尾 jmp $ (0xEB 0xFE)
        stub0 = _asm.build_call_stub(fn, (), res, flag)
        self.assertTrue(stub0.endswith(b"\xeb\xfe"))
        self.assertIn(b"\x48\xb8" + struct.pack("<Q", fn) + b"\xff\xd0", stub0)
        self.assertIn(b"\x48\xa3" + struct.pack("<Q", res), stub0)
        self.assertIn(b"\x48\xb8" + struct.pack("<Q", flag) + b"\xc7\x00\x01\x00\x00\x00", stub0)

        # 6 参数（4 寄存器 + 2 栈槽 [rsp+0x20], [rsp+0x28]）
        args6 = (0x11, 0x22, 0x33, 0x44, 0x1122334455667788, -1)
        stub6 = _asm.build_call_stub(fn, args6, res, flag)
        self.assertIn(b"\x48\xb9" + struct.pack("<Q", 0x11), stub6)
        self.assertIn(b"\x48\xba" + struct.pack("<Q", 0x22), stub6)
        self.assertIn(b"\x49\xb8" + struct.pack("<Q", 0x33), stub6)
        self.assertIn(b"\x49\xb9" + struct.pack("<Q", 0x44), stub6)
        self.assertIn(b"\x48\xb8" + struct.pack("<Q", 0x1122334455667788) + b"\x48\x89\x44\x24\x20", stub6)
        self.assertIn(b"\x48\xb8" + struct.pack("<Q", (1 << 64) - 1) + b"\x48\x89\x44\x24\x28", stub6)

        # 18+ 参数时 disp >= 0x80 使用 32 位偏移编码 48 89 84 24 <u32>
        args20 = tuple(range(1, 21))
        stub20 = _asm.build_call_stub(fn, args20, res, flag)
        self.assertIn(b"\x48\x89\x84\x24" + struct.pack("<I", 0x80), stub20)

        # 页封装与 RIP 区间/停泊点判定
        page = _asm.build_code_page(stub6)
        self.assertEqual(len(page), _asm.CODE_PAGE_SIZE)
        self.assertEqual(bytes(page[:len(stub6)]), stub6)
        self.assertTrue(_asm.is_rip_in_stub(0x20000000, 0x20000000, len(stub6)))
        self.assertFalse(_asm.is_rip_in_stub(0x20000000 + len(stub6), 0x20000000, len(stub6)))
        self.assertTrue(_asm.is_rip_at_park(0x20000000 + len(stub6) - 2, 0x20000000, len(stub6)))
        self.assertFalse(_asm.is_rip_at_park(0x20000000 + len(stub6) - 4, 0x20000000, len(stub6)))

    def test_console_args_packing_and_i64_conversion(self):
        base = 0x30000000
        long_str = "a_very_long_console_argument_exceeding_sso"
        sres, arr, buf = _asm.pack_console_args_buffer(base, ["pp", long_str], alloc=0x7FF611223344)
        self.assertEqual(sres, base + _asm.PAYLOAD_OFF)
        self.assertEqual(arr, sres + 0x40)
        # SResult+0x18 初始空串 cap=15
        self.assertEqual(struct.unpack_from("<QQ", buf, 0x18), (0, 15))
        # CPdxArray<CString> 头部
        data_p, cap, size, alloc_p = struct.unpack_from("<QIIQ", buf, 0x40)
        self.assertEqual((data_p, cap, size, alloc_p), (sres + 0x80, 2, 2, 0x7FF611223344))
        # 短串 SSO
        n0, c0, _ = _asm.parse_msvc_string_header(buf[0x80:0xA0])
        self.assertEqual((n0, c0), (2, 15))
        self.assertEqual(bytes(buf[0x80:0x82]), b"pp")
        # 长串堆外偏移
        n1, c1, hp1 = _asm.parse_msvc_string_header(buf[0xA0:0xC0])
        self.assertEqual((n1, c1), (len(long_str), len(long_str)))
        rel1 = hp1 - sres
        self.assertEqual(bytes(buf[rel1:rel1 + n1 + 1]), long_str.encode("utf-8") + b"\x00")
        with self.assertRaises(ValueError):
            _asm.parse_msvc_string_header(b"\x00" * 16)
        self.assertEqual(_asm.u64_to_i64((1 << 64) - 5), -5)
        self.assertEqual(_asm.u64_to_i64(42), 42)


class TestWinjectStateAndDispatch(unittest.TestCase):
    """覆盖 W^X 权限校验、脏 PID 锁、孤儿日志持久化、调用统计与注入门面错误处理。"""

    def setUp(self):
        self._orig_dirty = set(_state._DIRTY_PIDS)
        self._orig_reasons = dict(_state._DIRTY_REASONS)
        self._orig_counts = dict(_state._CALL_COUNTS)
        self._orig_break = {k: dict(v) for k, v in _state._CALL_BREAKDOWN.items()}
        _state.clear_dirty()
        _state.reset_call_count()

    def tearDown(self):
        _state._DIRTY_PIDS.clear()
        _state._DIRTY_PIDS.update(self._orig_dirty)
        _state._DIRTY_REASONS.clear()
        _state._DIRTY_REASONS.update(self._orig_reasons)
        _state._CALL_COUNTS.clear()
        _state._CALL_COUNTS.update(self._orig_counts)
        _state._CALL_BREAKDOWN.clear()
        _state._CALL_BREAKDOWN.update(self._orig_break)

    def test_wx_prot_validation_and_steps(self):
        self.assertEqual(_state.validate_wx_prot(_state.PAGE_READWRITE), 0x04)
        self.assertEqual(_state.validate_wx_prot(_state.PAGE_EXECUTE_READ), 0x20)
        for bad in (0x40, 0x80, 0x01):
            with self.assertRaises(ValueError):
                _state.validate_wx_prot(bad)
        self.assertEqual(_state.wx_code_write_steps(_state.PAGE_READWRITE), ((), _state.PAGE_EXECUTE_READ))
        self.assertEqual(
            _state.wx_code_write_steps(_state.PAGE_EXECUTE_READ),
            ((_state.PAGE_READWRITE,), _state.PAGE_EXECUTE_READ),
        )
        self.assertEqual(
            _state.wx_code_write_steps(None),
            ((_state.PAGE_READWRITE,), _state.PAGE_EXECUTE_READ),
        )

    @unittest.skipUnless(W is not None, "仅 Windows 平台加载 winject 门面")
    def test_dirty_pid_lock_and_shared_container_identity(self):
        # 门面与状态模块共享完全同一容器对象
        self.assertIs(W._DIRTY_PIDS, _state._DIRTY_PIDS)
        self.assertIs(W._CALL_COUNTS, _state._CALL_COUNTS)

        self.assertFalse(W.is_dirty(1001))
        self.assertIsNone(W.dirty_reason(1001))
        W.mark_dirty(1001, "timeout inside func")
        W.mark_dirty(2002, "")
        self.assertTrue(W.is_dirty(1001))
        self.assertTrue(W.is_dirty())
        self.assertEqual(W.dirty_reason(1001), "timeout inside func")
        self.assertEqual(W.dirty_reason(2002), "timed out inside target code")
        self.assertEqual(W.dirty_status(1001), {"dirty_pids": [1001, 2002], "is_dirty": True})
        self.assertEqual(W.clear_dirty(1001), [1001])
        self.assertFalse(W.is_dirty(1001))
        self.assertEqual(W.clear_dirty(1001), [])
        self.assertEqual(W.clear_dirty(), [2002])
        self.assertFalse(W.is_dirty())

    @unittest.skipUnless(W is not None, "仅 Windows 平台加载 winject 门面")
    def test_frozen_log_persistence_and_orphan_evaluation(self):
        with tempfile.TemporaryDirectory() as td:
            flog = os.path.join(td, "nested", "winject_frozen.json")
            with mock.patch.object(W, "FROZEN_FILE", flog):
                self.assertEqual(_state.resolve_frozen_file(), flog)
                self.assertTrue(_state.write_frozen(7001, [12, 5, 12], start_time=1000.5))
                rec = W.read_frozen()
                self.assertEqual(rec["pid"], 7001)
                self.assertEqual(rec["tids"], [5, 12])

                # PID 不匹配 -> skip
                rep_diff, tids_diff = _state.evaluate_orphan_record(rec, 7002, current_start_time=1000.5)
                self.assertIsNone(tids_diff)
                self.assertEqual(rep_diff["skipped"], "different pid")

                # PID 复用（创建时间差 > 2s）-> skip
                rep_reuse, tids_reuse = _state.evaluate_orphan_record(rec, 7001, current_start_time=1025.0)
                self.assertIsNone(tids_reuse)
                self.assertIn("reused", rep_reuse["skipped"])

                # 匹配 -> 返回有序 tids
                rep_ok, tids_ok = _state.evaluate_orphan_record(rec, 7001, current_start_time=1001.0)
                self.assertTrue(rep_ok["found"])
                self.assertEqual(tids_ok, [5, 12])

                self.assertTrue(W.clear_frozen())
                self.assertIsNone(W.read_frozen())

    @unittest.skipUnless(W is not None, "仅 Windows 平台加载 winject 门面")
    def test_call_count_and_breakdown_stats(self):
        _state.record_call(500, caller="cmdwin.post")
        _state.record_call(500, caller="cmdwin.post")
        _state.record_call(500, caller="armyops.front")
        _state.record_call(600, caller="cmdwin.post")

        self.assertEqual(W.call_count(500), 3)
        self.assertEqual(W.call_count(600), 1)
        self.assertEqual(W.call_count(), 4)
        self.assertEqual(W.call_breakdown(500, top=1), {"cmdwin.post": 2})
        self.assertEqual(W.call_breakdown(None, top=10), {"cmdwin.post": 3, "armyops.front": 1})
        W.reset_call_count(500)
        self.assertEqual(W.call_count(500), 0)
        self.assertEqual(W.call_count(), 1)

    @unittest.skipUnless(W is not None, "仅 Windows 平台加载 winject 门面")
    def test_injector_blocks_dirty_pid_and_marks_dirty_on_timeout_in_game_code(self):
        # 1) 已标脏 PID 必须直接拦截，不碰线程
        W.mark_dirty(8888, "stuck")
        inj_dirty = W.WinInjector(8888, tid=11)
        inj_dirty.h = 0x100
        inj_dirty.scratch = 0x20000000
        with self.assertRaises(W.CallError) as cm:
            inj_dirty.call(0x7FF600001000)
        self.assertIn("injector is dirty", str(cm.exception))
        W.clear_dirty(8888)

        # 2) 超时且 RIP 仍在目标游戏代码（不在 stub）时，标脏并禁止恢复上下文
        inj = W.WinInjector(8889, tid=22)
        inj.h = 0x100
        inj.scratch = 0x20000000
        lay = _asm.scratch_layout(inj.scratch)
        fake_ctx = W._Ctx()
        fake_ctx.set(W.OFF_RIP, 0x7FF600999999)
        with mock.patch.object(inj, "_poll_flag", return_value=False), \
             mock.patch.object(inj, "_get_ctx", return_value=fake_ctx):
            with self.assertRaises(W.CallError) as cm2:
                inj._wait_stub_completion(22, 0x200, 0x7FF600999000, lay, 64, timeout=0.5)
        self.assertIn("no context was restored", str(cm2.exception))
        self.assertTrue(inj.dirty)
        self.assertTrue(W.is_dirty(8889))

        # 3) 标脏 detach 必须故意保留远程 scratch（不调用 VirtualFreeEx）
        freed = []
        closed = []
        fake_k32 = types.SimpleNamespace(
            VirtualFreeEx=lambda *a: freed.append(a) or 1,
            CloseHandle=lambda h: closed.append(h) or 1,
        )
        with mock.patch.object(W, "k32", fake_k32):
            inj.detach()
        self.assertEqual(freed, [])
        self.assertEqual(closed, [0x100])
        self.assertIsNone(inj.scratch)

        # 4) _set_code_protect 拒绝 RWX 0x40
        inj_wx = W.WinInjector(8890)
        inj_wx.h = 0x100
        inj_wx.scratch = 0x20000000
        with self.assertRaises(W.CallError):
            inj_wx._set_code_protect(0x40)
        self.assertIsInstance(ctypes.c_size_t(0), ctypes.c_size_t)

    @unittest.skipUnless(W is not None, "仅 Windows 平台加载 winject 门面")
    def test_call_thaws_and_restores_context_on_stage2_or_stage3_failure(self):
        # 1) 阶段 2（写入代码页/数据区）抛异常时必须自动 _thaw 防止目标线程永久挂起
        inj1 = W.WinInjector(8891, tid=31)
        inj1.h = 0x100
        inj1.scratch = 0x20000000
        old_ctx = W._Ctx()
        old_ctx.set(W.OFF_RIP, 0x7FF600112233)
        saved = ctypes.string_at(old_ctx.addr, W.CTX_SIZE)
        thawed1 = []
        with mock.patch.object(inj1, "attach"), \
             mock.patch.object(inj1, "_prepare_hijack_thread", return_value=(31, 0x200, old_ctx, saved, True)), \
             mock.patch.object(inj1, "_stage_stub_and_data", side_effect=W.CallError("vp failed")), \
             mock.patch.object(inj1, "_thaw", side_effect=lambda: thawed1.append(True)):
            with self.assertRaises(W.CallError):
                inj1.call(0x7FF600001000)
        self.assertEqual(thawed1, [True])

        # 2) 阶段 3（ResumeThread 失败）必须先恢复原始上下文再 _thaw
        inj2 = W.WinInjector(8892, tid=32)
        inj2.h = 0x100
        inj2.scratch = 0x20000000
        lay = _asm.scratch_layout(inj2.scratch)
        chk_ctx = W._Ctx()
        chk_ctx.set(W.OFF_RIP, lay["stub"])
        chk_ctx.set(W.OFF_RSP, lay["rsp"])
        set_calls = []
        thawed2 = []
        fake_k32 = types.SimpleNamespace(
            SetThreadContext=lambda h, ptr: set_calls.append((h, ptr)) or 1,
            ResumeThread=lambda _h: W._SUSPEND_FAILED,
        )
        with mock.patch.object(W, "k32", fake_k32), \
             mock.patch.object(inj2, "attach"), \
             mock.patch.object(inj2, "_prepare_hijack_thread", return_value=(32, 0x201, old_ctx, saved, True)), \
             mock.patch.object(inj2, "_stage_stub_and_data", return_value=64), \
             mock.patch.object(inj2, "_get_ctx", return_value=chk_ctx), \
             mock.patch.object(inj2, "_thaw", side_effect=lambda: thawed2.append(True)):
            with self.assertRaises(W.CallError):
                inj2.call(0x7FF600001000)
        self.assertEqual(len(set_calls), 2, "ResumeThread 失败时须二次调用 SetThreadContext 恢复原上下文")
        self.assertEqual(thawed2, [True])


if __name__ == "__main__":
    unittest.main()
