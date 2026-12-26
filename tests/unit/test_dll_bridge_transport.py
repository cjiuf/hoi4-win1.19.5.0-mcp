# -*- coding: utf-8 -*-
"""L0 `engine_abi.transport` 全离线单元测试（单帧微批编译、握手校验、AI 掩码、Pipe 帧编解码）。"""
from __future__ import annotations

import json
import os
import struct
import sys
import unittest
from typing import Any, Callable, Dict, List

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from engine_abi.command import CommandSpec
from engine_abi.transport import (
    MINISTER_ALL,
    MINISTER_MILITARY,
    SESSION_SLOT,
    BridgeClient,
    BridgeError,
    build_command_batch,
    build_ctor_command_batch,
    build_handshake_payload,
    select_transport_mode,
)
from tests.fakes import make_minimal_profile


class _FakePipeIO:
    """纯内存长度前缀 JSON Pipe 模拟端，用于验证 BridgeClient 全部 RPC 行为。"""

    def __init__(self, handler: Callable[[Dict[str, Any]], Dict[str, Any]]) -> None:
        self._handler = handler
        self._rx = bytearray()
        self._tx_buf = bytearray()
        self.requests: List[Dict[str, Any]] = []
        self.closed = False

    def write(self, data: bytes) -> None:
        self._tx_buf.extend(data)
        while len(self._tx_buf) >= 4:
            n = struct.unpack_from("<I", self._tx_buf, 0)[0]
            if len(self._tx_buf) < 4 + n:
                break
            req = json.loads(bytes(self._tx_buf[4 : 4 + n]).decode("utf-8"))
            del self._tx_buf[: 4 + n]
            self.requests.append(req)
            resp_bytes = json.dumps(self._handler(req)).encode("utf-8")
            self._rx.extend(struct.pack("<I", len(resp_bytes)) + resp_bytes)

    def read_exact(self, n: int) -> bytes:
        if len(self._rx) < n:
            raise AssertionError(f"FakePipeIO underflow: need {n}, have {len(self._rx)}")
        out = bytes(self._rx[:n])
        del self._rx[:n]
        return out

    def close(self) -> None:
        self.closed = True


def _sample_profile() -> Dict[str, Any]:
    prof = make_minimal_profile(
        anchors={
            "FN_SESSION_UPDATE": {"value": 0x1000},
            "OP_NEW": {"value": 0x1100},
            "OP_DELETE_SIZED": {"value": 0x1200},
            "SESSION_EXEC_BUSY_FLAG": {"value": 0x6CC},
            "SESSION_BUSY_FLAG": {"value": 0x725},
            "SESSION_SP_BYPASS": {"value": 0x3C},
            "SESSION_MACHINE_ID": {"value": 0x84},
            "FN_AI_DISPATCH_MODULES": {"value": 0x1300},
            "FN_COUNTRY_AI_GET_COUNTRY": {"value": 0x1400},
        },
    )
    prof["vtables"] = {
        "CCountryAI": [0x2000],
        "CAIMilitaryMinister": [0x2100],
        "CAIInteriorMinister": [0x2200],
        "CAIPoliticalMinister": [0x2300],
        "CAIForeignMinister": [0x2400],
    }
    return prof


class TestDllBridgeTransport(unittest.TestCase):
    def test_build_command_batch_safety_invariants(self) -> None:
        """单帧微批必须满足 CanExecute(cmd, NULL)、AbortIfZero 先于 MarkEngineOwned、覆盖全部堆子缓冲。"""
        spec = CommandSpec(cls="CTestCmd", vt=0x3000, size=0x80, can_execute=0x4000)
        base = 0x7FF600000000

        dry = build_command_batch(spec, image_base=base, fn_post_rva=0x5000, dry_run=True)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["ops"], [])

        plan = build_command_batch(
            spec,
            image_base=base,
            fn_post_rva=0x5000,
            field_writes=[(0x28, "<i", 17)],
            string_fields=[(0x30, "short"), (0x50, "a_very_long_string_exceeding_sso_15_bytes")],
            handle_array_fields=[(0x70, [(77, 1), (77, 2)], base + 0x9000)],
        )
        ops = plan["ops"]
        op_names = [o["op"] for o in ops]

        # 必须包含 3 次 alloc（cmd + 长串堆缓冲 + 句柄数组缓冲）
        alloc_slots = [o["slot"] for o in ops if o["op"] == "alloc"]
        self.assertEqual(len(alloc_slots), 3)

        # CanExecute 第二参数必须为 imm 0（NULL）
        calls = [o for o in ops if o["op"] == "call"]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["fn_va"], base + 0x4000)
        self.assertEqual(calls[0]["args"][1], {"kind": "imm", "value": 0})
        # FN_POST 第一参数必须取主线程预置的 SESSION_SLOT (15)
        self.assertEqual(calls[1]["fn_va"], base + 0x5000)
        self.assertEqual(calls[1]["args"][0], {"kind": "slot", "slot": SESSION_SLOT})

        # 所有权与低字节检查顺序：
        # 1) CanExecute 的 abort_if_zero 必须早于 mark_engine_owned（拒执时由 VM 释放全部堆分配）
        # 2) mark_engine_owned 必须严格早于 FN_POST 及其 abort_if_zero（FN_POST 内部拒绝路径会自行 delete cmd，严禁 Double-Free）
        # 3) CanExecute 与 FN_POST 均返回 bool（AL），必须开启 low_byte_only=True
        aborts = [(i, o) for i, o in enumerate(ops) if o["op"] == "abort_if_zero"]
        self.assertEqual(len(aborts), 2)
        self.assertTrue(all(o.get("low_byte_only") is True for _, o in aborts))
        can_abort_idx = aborts[0][0]
        post_abort_idx = aborts[1][0]
        own_indices = [i for i, n in enumerate(op_names) if n == "mark_engine_owned"]
        self.assertLess(can_abort_idx, min(own_indices))
        self.assertLess(max(own_indices), post_abort_idx)
        owned = [o["slot"] for o in ops if o["op"] == "mark_engine_owned"]
        self.assertEqual(owned, alloc_slots)

    def test_build_ctor_command_batch_frees_temp_arg_buffers(self) -> None:
        """ctor 型微批在构造完成后必须立即释放临时实参缓冲，且仅保留 cmd 归属引擎。"""
        spec = CommandSpec(cls="CTestCtorCmd", vt=0x3000, size=0x40, ctor=0x3500, can_execute=0x4000)
        plan = build_ctor_command_batch(
            spec,
            image_base=0x7FF600000000,
            fn_post_rva=0x5000,
            ctor_args=[("i32_ptr", 12), ("imm", 3)],
        )
        ops = plan["ops"]
        freed = [o["slot"] for o in ops if o["op"] == "free_slot"]
        owned = [o["slot"] for o in ops if o["op"] == "mark_engine_owned"]
        self.assertEqual(len(freed), 1)
        self.assertEqual(owned, [plan["cmd_slot"]])
        self.assertNotIn(plan["cmd_slot"], freed)

    def test_bridge_client_handshake_dispatch_ai_mask_and_shutdown(self) -> None:
        """BridgeClient 完整覆盖 handshake、dispatch_command_spec、ai_mask_set 与 shutdown。"""
        prof = _sample_profile()
        payload = build_handshake_payload(prof)
        self.assertEqual(payload["fn_session_update_rva"], 0x1000)
        self.assertEqual(payload["ai_vt_military_rva"], 0x2100)

        def _handler(req: Dict[str, Any]) -> Dict[str, Any]:
            cmd = req["cmd"]
            if cmd == "handshake":
                return {"ok": True, "image_base": 0x7FF700000000, "h1_installed": True, "h3_installed": True}
            if cmd == "exec_frame_batch":
                return {"ok": True, "slots": [0x1111] + [0] * 15, "freed_count": 0, "elapsed_us": 42, "frame_seq": 9}
            if cmd == "ai_mask_set":
                return {"ok": True, "active_count": 0 if req.get("clear_all") else 1, "h3_skip_count": 5}
            if cmd == "shutdown":
                return {"ok": True, "shutdown": True}
            return {"ok": False, "error": "unknown"}

        fake_io = _FakePipeIO(_handler)
        cli = BridgeClient(pid=1234, transport_io=fake_io)
        hs = cli.handshake(prof)
        self.assertTrue(hs["h1_installed"] and hs["h3_installed"])

        spec = CommandSpec(cls="CSetGameSpeedCommand", vt=0x3000, size=0x30, ctor=0x3100)
        res = cli.dispatch_command_spec(spec, fn_post_rva=0x5000, ctor_args=[("imm", 3)])
        self.assertTrue(res["ok"])
        self.assertEqual(res["elapsed_us"], 42)

        mres = cli.set_ai_mask(0x1EC00001000, MINISTER_MILITARY)
        self.assertEqual(mres["active_count"], 1)
        with self.assertRaises(ValueError):
            cli.set_ai_mask(0x1EC00001000, MINISTER_ALL + 1)

        cli.clear_all_ai_masks()
        sh = cli.shutdown()
        self.assertTrue(sh["shutdown"])
        self.assertTrue(fake_io.closed)

    def test_handshake_mismatch_fail_closed_and_transport_selector(self) -> None:
        fake_io = _FakePipeIO(lambda _req: {"ok": False, "error": "pe_fingerprint_mismatch"})
        cli = BridgeClient(pid=1234, transport_io=fake_io)
        with self.assertRaises(BridgeError) as cm:
            cli.handshake(_sample_profile())
        self.assertIn("pe_fingerprint_mismatch", str(cm.exception))

        self.assertEqual(select_transport_mode("dll"), "dll")
        self.assertEqual(select_transport_mode("winject"), "winject")
        self.assertEqual(select_transport_mode(""), "winject")


if __name__ == "__main__":
    unittest.main()
