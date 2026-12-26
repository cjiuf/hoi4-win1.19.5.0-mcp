# -*- coding: utf-8 -*-
"""1939 第三阶段实测第四节 Bug#2 纯离线零注入回归测试。

覆盖：
  #2a  同底盘换自定义变体（Bf 109 D -> Bf 109 F）不再假 [FAIL]：
       回读校验改为**变体身份比对**（指针 > 句柄 > 自定义变体名 > archetype key），
       旧逻辑只比 archetype key，对同底盘换代必然不等 → 每次都谎报失败。
  #2b  `before_name == equipment` 的早退不再吞掉同底盘换代：
       早退改用强身份（指针/句柄），换变体必须真的发命令。
  #2c  真实失败仍被如实判定：引擎没换变体时返回 blocked_by="variant_readback_mismatch"
       且 error 同时带出当前变体名 / 句柄与请求目标。
  #2d  回读短轮询重试能吸收命令队列结算延迟（第 1 次读到旧变体、第 2 次读到新变体 → ok=True）。
  #2e  dry_run=True 只验 CanExecute，不谎报 after；after_variant_* 如实回显当前变体。
  #2f  CanExecute 拒绝时仍返回 can_execute_refused（不回归 2026-11-22 修复）。
  #2g  _line_variant_identity 在读权限不足 / 指针为空时全部降级为 None，不抛异常。
"""
from __future__ import annotations

import os
import struct
import sys
import types
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import offsets as O  # noqa: E402
from domains.economy import EconomyMixin  # noqa: E402

CO_PTR = 0x70000000
PROD_PTR = 0x70010000
LINES_ARR = 0x70020000
LINE_PTR = 0x70030000
VAR_D = 0x70040000      # Bf 109 D（底盘 small_plane_airframe）
VAR_F = 0x70041000      # Bf 109 F（同底盘、自定义变体名）
VAR_X = 0x70042000      # 换装后仍停留的旧变体（用于真实失败用例）
VAR_OTHER = 0x70043000  # 跨底盘目标


class _MemProc:
    """轻量可读写内存模拟器（严格模拟 ReadProcessMemory 不可读异常）。"""

    def __init__(self, base=0x140000000, pid=99301):
        self.base = int(base)
        self.pid = int(pid)
        self.chunks = {}
        self.alive = True

    def put(self, addr, data: bytes):
        self.chunks[int(addr)] = bytearray(data)

    def _locate(self, addr, size):
        addr = int(addr)
        for start, buf in self.chunks.items():
            if start <= addr and addr + size <= start + len(buf):
                return buf, addr - start
        raise OSError("[Errno 299] ReadProcessMemory(0x%x, %d) failed" % (addr, size))

    def read(self, addr, size):
        if not self.alive:
            raise OSError("[Errno 6] ReadProcessMemory failed: process exited")
        buf, off = self._locate(addr, size)
        return bytes(buf[off:off + size])

    def try_read(self, addr, size):
        try:
            return self.read(addr, size)
        except OSError:
            return None

    def write(self, addr, data: bytes):
        addr = int(addr)
        for start, buf in self.chunks.items():
            if start <= addr and addr + len(data) <= start + len(buf):
                buf[addr - start:addr - start + len(data)] = data
                return
        self.chunks[addr] = bytearray(data)

    def u8(self, addr):
        return self.read(addr, 1)[0]

    def i32(self, addr):
        return struct.unpack("<i", self.read(addr, 4))[0]

    def i64(self, addr):
        return struct.unpack("<q", self.read(addr, 8))[0]

    def u64(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def stdstring(self, addr):
        return None


def _cstring(p, addr, s: str):
    """写入一个真实可读的 Clausewitz CString：{char* p; size_t len; size_t cap} + 独立载荷块。"""
    payload = s.encode("utf-8")
    buf_addr = addr + 0x100
    p.put(buf_addr, payload + b"\x00")
    p.put(addr, struct.pack("<QQQ", buf_addr, len(payload), len(payload) + 1))


class _VariantGame(EconomyMixin):
    """只实现换装链路所需最小子集的替身（0 注入，全部只读 p.read）。"""

    def __init__(self, p, eq_by_id, handle_map, variant_map):
        self.p = p
        self._eq_by_id = dict(eq_by_id)
        self._handle_map = dict(handle_map)
        self._variant_map = dict(variant_map)
        self.settle_calls = []
        self.call_log = []

    def _c(self, tag=None):
        return SimpleNamespace(tag="GER", tag_id=1, ptr=CO_PTR)

    def _load_equipment(self):
        pass

    def handle_of(self, ptr):
        return self._handle_map[int(ptr)]

    def _variant_for(self, equipment, tag=None, variant_name=None, variant_handle=None):
        v = self._variant_map.get(equipment)
        if v is None:
            return None, None
        return v, self._handle_map[int(v)]

    def _settle(self, seconds=0.25):
        self.settle_calls.append(seconds)

    def call(self, addr, args, **kw):
        self.call_log.append((addr, args))
        return self.can_exec_ret


def _build_mem(line_variant_ptr=VAR_D):
    p = _MemProc()
    p.put(CO_PTR + O.CO_PRODUCTION_STATUS, struct.pack("<Q", PROD_PTR))
    p.put(PROD_PTR + O.PS_MIL_LINES, struct.pack("<Qii", LINES_ARR, 1, 1))
    p.put(LINES_ARR, struct.pack("<Q", LINE_PTR))
    p.put(LINE_PTR + O.ML_VARIANT, struct.pack("<Q", line_variant_ptr))
    # 变体头部：EV_TYPE_ID / VARIANT_HANDLE / VARIANT_NAME / VARIANT_OBSOLETE
    for ptr, type_id, hid, name in (
        (VAR_D, 101, 1001, "Bf 109 D"),
        (VAR_F, 101, 1002, "Bf 109 F"),
        (VAR_X, 101, 1003, "Bf 109 E"),
        (VAR_OTHER, 202, 2001, None),
    ):
        p.put(ptr + O.EV_TYPE_ID, struct.pack("<i", type_id))
        p.put(ptr + O.VARIANT_HANDLE, struct.pack("<ii", 70, hid))
        if name is not None:
            _cstring(p, ptr + O.VARIANT_NAME, name)
        p.put(ptr + O.VARIANT_OBSOLETE, struct.pack("<B", 0))
    return p


_EQ = {101: "small_plane_airframe", 202: "medium_plane_airframe"}
_HANDLES = {
    LINE_PTR: {"type": 56, "id": 7},
    VAR_D: {"type": 70, "id": 1001},
    VAR_F: {"type": 70, "id": 1002},
    VAR_X: {"type": 70, "id": 1003},
    VAR_OTHER: {"type": 70, "id": 2001},
}


def _make_game(line_variant_ptr=VAR_D, variant_map=None):
    p = _build_mem(line_variant_ptr)
    g = _VariantGame(p, _EQ, _HANDLES,
                     variant_map if variant_map is not None else {"Bf 109 F": VAR_F})
    g.can_exec_ret = 1
    return g


def _fake_cmdwin(posted_variant=None, post_calls=None):
    """构造只含换装所需 4 个入口的 cmdwin 替身。"""

    def _post(gm, cmd, seconds=2.0):
        if post_calls is not None:
            post_calls.append(cmd)
        if posted_variant is not None:
            gm.p.write(LINE_PTR + O.ML_VARIANT, struct.pack("<Q", posted_variant))
        return {"posted": 1, "drained": True}

    return types.SimpleNamespace(
        build_command=mock.MagicMock(return_value=0xDEAD00),
        free=mock.MagicMock(),
        post_drained=_post,
        CANEXEC_SET_PROD_LINE=0x11F2C30,
    )


class TestStage3_1939VariantReadback(unittest.TestCase):

    # ------------------------------------------------------------------ #2a
    def test_2a_same_chassis_custom_variant_swap_no_false_fail(self):
        """Bf 109 D -> Bf 109 F：同底盘换代，旧逻辑必假 [FAIL]，新逻辑必须 ok=True。"""
        g = _make_game()
        cw = _fake_cmdwin(posted_variant=VAR_F)
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.dict(sys.modules, {"cmdwin": cw}):
            r = g.set_production_line_equipment(0, "Bf 109 F")

        self.assertTrue(r["ok"], r)
        self.assertEqual(r["before"], "small_plane_airframe")
        self.assertEqual(r["before_variant_name"], "Bf 109 D")
        self.assertEqual(r["after_variant_name"], "Bf 109 F")
        self.assertIn(r["matched_by"], ("variant_ptr", "variant_handle"))
        self.assertNotIn("line variant remained", str(r.get("error", "")))
        # 断言旧逻辑一定会失败：archetype key 前后完全相同
        self.assertEqual(r["before"], r["after"])

    # ------------------------------------------------------------------ #2b
    def test_2b_no_false_already_producing_for_same_chassis_variant_swap(self):
        """同底盘换变体必须真的发命令，不能被 already producing 早退吞掉。"""
        g = _make_game()
        cw = _fake_cmdwin(posted_variant=VAR_F)
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.dict(sys.modules, {"cmdwin": cw}):
            r = g.set_production_line_equipment(0, "Bf 109 F")

        self.assertNotIn("note", r)
        cw.build_command.assert_called_once()
        self.assertEqual(len(g.call_log), 1)   # 至少跑了 CanExecute

    def test_2b2_true_already_producing_still_short_circuits(self):
        """产线已经挂着目标变体（指针/句柄强身份命中）-> 仍然早退，不发命令。"""
        g = _make_game(line_variant_ptr=VAR_F)
        cw = _fake_cmdwin()
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.dict(sys.modules, {"cmdwin": cw}):
            r = g.set_production_line_equipment(0, "Bf 109 F")

        self.assertTrue(r["ok"])
        self.assertIn("already producing", r["note"])
        self.assertIn(r["matched_by"], ("variant_ptr", "variant_handle"))
        cw.build_command.assert_not_called()
        self.assertEqual(g.call_log, [])

    # ------------------------------------------------------------------ #2c
    def test_2c_real_failure_reported_with_full_identity(self):
        """引擎确实没换（回读仍是别的变体）-> ok=False 且诊断带全身份。"""
        g = _make_game()
        # 换装命令"发出"后内存里跳到 VAR_X（既非请求变体、名字也不匹配）
        cw = _fake_cmdwin(posted_variant=VAR_X)
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.dict(sys.modules, {"cmdwin": cw}):
            r = g.set_production_line_equipment(0, "Bf 109 F")

        self.assertFalse(r["ok"], r)
        self.assertEqual(r["blocked_by"], "variant_readback_mismatch")
        self.assertIn("Bf 109 E", r["error"])
        self.assertIn("Bf 109 F", r["error"])
        self.assertEqual(r["after_variant_handle"], [70, 1003])
        self.assertIsNone(r["matched_by"])

    def test_2c2_cross_chassis_mismatch_is_not_masked_by_name_fallback(self):
        """跨底盘目标没换上时，不能因 archetype key 兜底而误判成功。"""
        g = _make_game(variant_map={"medium_plane_airframe": VAR_OTHER})
        cw = _fake_cmdwin(posted_variant=VAR_X)
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.dict(sys.modules, {"cmdwin": cw}):
            r = g.set_production_line_equipment(0, "medium_plane_airframe")

        self.assertFalse(r["ok"], r)
        self.assertEqual(r["blocked_by"], "variant_readback_mismatch")

    # ------------------------------------------------------------------ #2d
    def test_2d_readback_retry_absorbs_settle_delay(self):
        """命令已入队但内存晚一拍刷新 -> 短轮询重试后必须判成功。"""
        g = _make_game()
        # 引擎在第 2 次 _settle 之后才把新变体落位（模拟命令队列 / UpdateFactories 结算延迟）
        orig_settle = g._settle

        def _late_settle(seconds=0.25):
            orig_settle(seconds)
            if len(g.settle_calls) >= 2:
                g.p.write(LINE_PTR + O.ML_VARIANT, struct.pack("<Q", VAR_F))

        g._settle = _late_settle
        cw = _fake_cmdwin()
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.dict(sys.modules, {"cmdwin": cw}):
            r = g.set_production_line_equipment(0, "Bf 109 F")

        self.assertTrue(r["ok"], r)
        self.assertEqual(r["after_variant_name"], "Bf 109 F")
        self.assertGreaterEqual(len(g.settle_calls), 2)

    # ------------------------------------------------------------------ #2e
    def test_2e_dry_run_reports_current_variant_not_requested(self):
        """dry_run 只验 CanExecute；after_variant_* 必须如实回显当前变体。"""
        g = _make_game()
        cw = _fake_cmdwin()
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.dict(sys.modules, {"cmdwin": cw}):
            r = g.set_production_line_equipment(0, "Bf 109 F", dry_run=True)

        self.assertTrue(r["ok"], r)
        self.assertTrue(r["can_execute"])
        self.assertEqual(r["before_variant_name"], "Bf 109 D")
        self.assertEqual(r["after_variant_name"], "Bf 109 D")
        self.assertEqual(r["after_variant_handle"], [70, 1001])
        # 内存未被改写
        self.assertEqual(g.p.u64(LINE_PTR + O.ML_VARIANT), VAR_D)

    # ------------------------------------------------------------------ #2f
    def test_2f_can_execute_refused_still_reported(self):
        g = _make_game()
        g.can_exec_ret = 0
        cw = _fake_cmdwin()
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.dict(sys.modules, {"cmdwin": cw}):
            r = g.set_production_line_equipment(0, "Bf 109 F")

        self.assertFalse(r["ok"])
        self.assertEqual(r["blocked_by"], "can_execute_refused")
        self.assertFalse(r["can_execute"])
        self.assertEqual(g.p.u64(LINE_PTR + O.ML_VARIANT), VAR_D)

    # ------------------------------------------------------------------ #2g
    def test_2g_identity_probe_degrades_without_raising(self):
        """指针为空 / 内存不可读 -> 身份全 None，绝不抛异常。"""
        p = _MemProc()
        g = _VariantGame(p, _EQ, _HANDLES, {})
        # 空 variant 指针
        p.put(LINE_PTR + O.ML_VARIANT, struct.pack("<Q", 0))
        ident = g._line_variant_identity(LINE_PTR)
        self.assertIsNone(ident["ptr"])
        self.assertIsNone(ident["equipment"])
        self.assertIsNone(ident["variant_name"])
        self.assertIsNone(ident["handle"])

        # 整个 line 块都不可读
        p2 = _MemProc()
        g2 = _VariantGame(p2, _EQ, _HANDLES, {})
        ident2 = g2._line_variant_identity(0x99990000)
        self.assertIsNone(ident2["ptr"])
        self.assertIsNone(ident2["equipment"])

    # ------------------------------------------------------------------ 向后兼容
    def test_legacy_variant_for_signature_still_works(self):
        """不传 variant_name/variant_handle 时必须**不**透传 kwarg——
        鸭子类型替身 / 外部覆写的旧签名 `_variant_for(equipment, tag=None)` 不能被打爆。"""
        p = _build_mem()
        g = _VariantGame(p, _EQ, _HANDLES, {"Bf 109 F": VAR_F})
        g.can_exec_ret = 1
        calls = []
        orig = g._variant_for

        def _legacy_variant_for(equipment, tag=None):        # 旧签名，无 **kwargs
            calls.append((equipment, tag))
            return orig(equipment, tag)

        g._variant_for = _legacy_variant_for
        cw = _fake_cmdwin(posted_variant=VAR_F)
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.dict(sys.modules, {"cmdwin": cw}):
            r = g.set_production_line_equipment(0, "Bf 109 F")

        self.assertTrue(r["ok"], r)
        self.assertEqual(calls, [("Bf 109 F", None)])

    def test_identity_probe_tolerates_proc_without_try_read(self):
        """进程替身缺 try_read / stdstring（离线替身常见）-> 身份降级，不抛异常。"""

        class _MinimalProc:
            pid = 1
            base = 0x140000000

            def u64(self, a):
                return VAR_D if a == LINE_PTR + O.ML_VARIANT else 0

            def i32(self, a):
                return 101

            def u8(self, a):
                raise OSError("no read")

            def read(self, a, n):
                raise OSError("no read")

        g = _VariantGame(_MinimalProc(), _EQ, _HANDLES, {})
        ident = g._line_variant_identity(LINE_PTR)
        self.assertEqual(ident["ptr"], VAR_D)
        self.assertEqual(ident["equipment"], "small_plane_airframe")
        self.assertIsNone(ident["variant_name"])
        self.assertEqual(ident["handle"], [70, 1001])

    # ------------------------------------------------------------------ 纯函数
    def test_match_precedence_and_strong_only(self):
        m = EconomyMixin._variant_request_match
        ident = {"ptr": 0x1111, "handle": [70, 5], "variant_name": "Bf 109 F",
                 "equipment": "small_plane_airframe"}
        self.assertEqual(m(ident, 0x1111, {"type": 70, "id": 9}, "x"), "variant_ptr")
        self.assertEqual(m(ident, 0x2222, {"type": 70, "id": 5}, "x"), "variant_handle")
        self.assertEqual(m(ident, 0x2222, {"type": 70, "id": 9}, "bf 109 f"), "variant_name")
        self.assertEqual(m(ident, 0x2222, {"type": 70, "id": 9}, "small_plane_airframe"),
                         "equipment_key")
        # strong_only：只剩名字命中时必须返回 None（防止同底盘换代被早退吞掉）
        self.assertIsNone(m(ident, 0x2222, {"type": 70, "id": 9}, "small_plane_airframe",
                            strong_only=True))
        # 名字也不匹配
        self.assertIsNone(m(ident, 0x2222, {"type": 70, "id": 9}, "medium_plane_airframe"))
        # 空 ident 不炸
        self.assertIsNone(m({}, 0x1111, {"type": 70, "id": 5}, "x"))

    def test_2c3_explicit_variant_request_rejects_stale_same_archetype_readback(self):
        """显式指定变体（variant_name/handle）时不得用 archetype key 兜底误判成功。"""
        g = _make_game(variant_map={"small_plane_airframe": VAR_F})
        cw = _fake_cmdwin(posted_variant=VAR_X)   # 同底盘，但仍是旧/错误变体
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.dict(sys.modules, {"cmdwin": cw}):
            r = g.set_production_line_equipment(
                0, "small_plane_airframe", variant_name="Bf 109 F"
            )
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["blocked_by"], "variant_readback_mismatch")
        self.assertIsNone(r["matched_by"])

    def test_2h_upgrade_production_same_chassis_custom_variant_stays_in_place(self):
        """高效率老线按自定义变体名升级同底盘变体时，必须原地换装而非误判跨底盘开新线。"""
        import macros as _mc
        g = _make_game(line_variant_ptr=VAR_D, variant_map={"Bf 109 F": VAR_F})
        g.production_lines = lambda tag=None, include_obsolete=False: [{
            "index": 0, "class": "CMilitaryProductionLine",
            "equipment": "small_plane_airframe", "factories": 10, "efficiency": 0.85,
        }]
        g.create_production_line = mock.MagicMock(side_effect=AssertionError("should not open new line"))
        cw = _fake_cmdwin(posted_variant=VAR_F)
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.dict(sys.modules, {"cmdwin": cw}):
            r = _mc.upgrade_production_line(g, 0, "Bf 109 F", tag="GER")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["strategy"], "in_place_upgrade")
        self.assertEqual(r["transition"]["kind"], "same_chassis_variant")
        g.create_production_line.assert_not_called()


if __name__ == "__main__":
    unittest.main()
