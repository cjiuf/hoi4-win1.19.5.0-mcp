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

    def test_blank_docstring_and_compact_extension_slot(self):
        """纯空白 docstring 不崩溃，且 Compact actions 可通过 game_model.REGISTRY 正确派发扩展动词。"""
        from game_model import REGISTRY
        import mcp_server.compact.actions as compact_actions
        from mcp_server.compact import specs as compact_specs

        # __all__ 中的全部符号必须真实存在
        for sym in compact_actions.__all__:
            self.assertTrue(hasattr(compact_actions, sym), f"compact.actions.__all__ 含不存在符号: {sym}")

        op_name = "_test_reg_slot_op"
        try:
            @operation(action=op_name, registry=REGISTRY)
            def _blank_doc_op(g, args):
                """   """
                return {"ok": True, "echo": args.get("val"), "tag": g.player_tag()}

            self.assertEqual(REGISTRY.action_spec(op_name).description, "")
            compact_specs.ACTION_SPECS[op_name] = {"required": (), "optional": ("val",), "types": {"val": "str"}}
            g = FakeGame(tag="GER")
            res = compact_actions.dispatch_action(g, op_name, {"val": "ok"}, "GER")
            self.assertEqual(res, {"ok": True, "echo": "ok", "tag": "GER"})
        finally:
            REGISTRY._actions.pop(op_name, None)
            compact_specs.ACTION_SPECS.pop(op_name, None)

    def test_autopilot_proxy_reddots_guard_and_armyops_compat(self):
        """验证 autopilot 子包保留无阴影缓存、reddots 守卫透传 evaluate、armyops 形参 armies 兼容。"""
        import autopilot as AP
        import autopilot.orders
        import autopilot.orders.engine as ap_eng
        import autopilot.reddots.engine as rd_eng
        import calling.armyops_win as AOW

        # 1) autopilot.orders 不丢，且 STATE_PATH 无阴影缓存
        self.assertIs(AP.orders, autopilot.orders)
        orig_path = ap_eng.STATE_PATH
        try:
            AP.STATE_PATH = "path_a.json"
            ap_eng.STATE_PATH = "path_b.json"
            self.assertEqual(AP.STATE_PATH, "path_b.json")
        finally:
            ap_eng.STATE_PATH = orig_path

        # 2) reddots._GUARD 惰性透传 evaluate 与 _is_paused_fast
        orig_eval = rd_eng.evaluate
        orig_paused = rd_eng._is_paused_fast
        hits = []
        try:
            rd_eng._is_paused_fast = lambda _g: False
            rd_eng.evaluate = lambda g, fast=False: (hits.append(True) or {"ok": True, "has_blocking": False, "blocking": []})
            g = FakeGame(tag="GER")
            rd_eng._GUARD.poll_once(g)
            self.assertEqual(hits, [True])
        finally:
            rd_eng.evaluate = orig_eval
            rd_eng._is_paused_fast = orig_paused

        # 3) create_army_group 保持 armies 关键字形参
        ok, err, _ = AOW.create_army_group(FakeGame(), armies=[])
        self.assertFalse(ok)
        self.assertIn("no armies", err)


if __name__ == "__main__":
    unittest.main()
