# -*- coding: utf-8 -*-
"""统一 `@operation` 注册表单元测试（验证 Compact/Full 双导出、别名归一化与能力熔断）。"""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from engine_abi.capabilities import CapabilityRegistry
from game_model._registry import OperationRegistry, operation
from tests.fakes import FakeGame, make_minimal_profile


class TestOperationRegistry(unittest.TestCase):
    def test_single_registration_powers_compact_full_and_gate(self):
        reg = OperationRegistry()

        @operation(
            action="mio_unlock",
            topic="mio_status",
            tool="hoi4_mio_unlock",
            capability="intelligence",
            tier=1,
            write=True,
            properties={"mio_id": {"type": "integer"}, "policy": {"type": "string"}},
            required=("mio_id", "policy"),
            aliases={"id": "mio_id"},
            description="解锁 MIO 政策测试动作",
            registry=reg,
        )
        def _handler(g, args):
            return {"ok": True, "got": args, "tag": g.player_tag()}

        g = FakeGame(tag="GER")
        # 1) 别名归一化 + 参数校验
        bad = reg.dispatch_action(g, "mio_unlock", {"id": "not_an_int", "policy": "p1"})
        self.assertFalse(bad["ok"])
        ok = reg.dispatch_action(g, "mio_unlock", {"id": 7, "policy": "p1"})
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["got"]["mio_id"], 7)

        # 2) Inspect topic 复用同一注册项
        insp = reg.dispatch_topic(g, "mio_status", {"mio_id": 7, "policy": "p1"})
        self.assertTrue(insp["ok"])

        # 3) Full 导出 + 能力熔断联动
        cap = CapabilityRegistry()
        cap.evaluate(make_minimal_profile())  # 缺 intelligence 符号 -> 自动熔断
        self.assertEqual(reg.export_full_tools(capabilities=cap), [])
        blocked = reg.dispatch_action(g, "mio_unlock", {"mio_id": 7, "policy": "p1"}, capabilities=cap)
        self.assertFalse(blocked["ok"])
        self.assertIn("熔断", blocked["error"])

        # 无熔断时 Full 工具正常导出
        full_tools = reg.export_full_tools()
        self.assertEqual(len(full_tools), 1)
        self.assertEqual(full_tools[0]["name"], "hoi4_mio_unlock")


if __name__ == "__main__":
    unittest.main()
