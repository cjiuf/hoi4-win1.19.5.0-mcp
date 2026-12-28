# -*- coding: utf-8 -*-
"""L0 `engine_abi` 全离线单元测试（RTTI 探测、Serializer、熔断门禁、CommandRunner、Profile v2 对账）。"""
from __future__ import annotations

import json
import os
import struct
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)

from engine_abi.capabilities import CapabilityRegistry, CapabilityUnavailable
from engine_abi.command import CommandSpec, dispatch_command
from engine_abi.fieldmap_win import TokenTable, extract_tokens_from_image, resolve_fieldmap
from engine_abi.resolver import ABIContext
from engine_abi.rtti_probe import LivePtrRule, probe_live_object
from tests.fakes import FakeGame, FakeProcess, make_minimal_profile


class _FakeCmdBackend:
    """供 CommandRunner 离线单测使用的无注入假后端。"""

    def __init__(self, post_ok: bool = True):
        self.post_ok = post_ok
        self.freed = []
        self.fake_vts = []
        self.posted = []

    def alloc(self, game, size):
        return game.p.alloc(size)

    def free(self, game, ptr):
        self.freed.append(ptr)

    def session(self, game):
        return 0x55550000

    def attach_fake_vtable(self, game, cmd_ptr, vt_rva):
        self.fake_vts.append((cmd_ptr, vt_rva))

    def post_drained(self, game, cmd_ptr):
        self.posted.append(cmd_ptr)
        return {
            "posted": 1 if self.post_ok else 0,
            "was_paused": True,
            "drained": bool(self.post_ok),
        }


class TestEngineABI(unittest.TestCase):
    def test_profile_v2_resolves_750_plus_symbols_with_zero_mismatch(self):
        """真实 profile_1.19.5.0.json 与 abi_spec.json 必须零误差解析 750+ 跨版本符号并全绿能力域。"""
        import offsets_win as OW

        prof_path = os.path.join(ROOT, "research", "windows", "profile_1.19.5.0.json")
        if not os.path.isfile(prof_path):
            self.skipTest("profile_1.19.5.0.json 为本地 hoi4_recalc 构建产物（不入库），先运行 recalc scan 生成")
        with open(prof_path, encoding="utf-8") as fh:
            prof = json.load(fh)
        toks = TokenTable.load_gz(os.path.join(CALLING, "tokens.json.gz"))
        ctx = ABIContext(profile=prof, tokens=toks)

        self.assertGreaterEqual(len(ctx.resolved), 750)
        for k, val in ctx.resolved.items():
            if not hasattr(OW, k):
                continue
            actual = getattr(OW, k)
            if isinstance(val, tuple) and val and actual == val[0]:
                continue
            self.assertEqual(actual, val, f"符号 {k} 在 offsets_win 与 ABIContext 不一致")

        summary = ctx.capabilities.summary()
        self.assertEqual(summary["tier0_ready"], summary["tier0_total"])
        self.assertEqual(summary["tier1_ready"], summary["tier1_total"])
        self.assertEqual(summary["degraded"], [])

    def test_anchor_binding_add_image_base_and_command_factory_slot(self):
        """anchor_bindings 支持 add_image_base 绝对 VA 推导，cmd_bindings 支持 factory 槽位推导。"""
        prof = make_minimal_profile(
            anchors={"FN_RESOLVE_HANDLE": {"value": 0x2284870}},
            commands={"CSelectEventOptionCommand": {"vt": 0x29B6CE0, "factory": 0xA590D0, "size": 0xF0}},
        )
        prof["pe"] = {"image_base": 0x140000000}
        spec = {
            "anchor_bindings": {
                "ORDER_FN_RESOLVE": {"anchor": "FN_RESOLVE_HANDLE", "add_image_base": True},
            },
            "cmd_bindings": {
                "EVENT_SEL_CTOR": {"class": "CSelectEventOptionCommand", "slot": "factory"},
            },
        }
        ctx = ABIContext(profile=prof, spec=spec)
        self.assertEqual(ctx.get("ORDER_FN_RESOLVE"), 0x142284870)
        self.assertEqual(ctx.get("EVENT_SEL_CTOR"), 0xA590D0)

    def test_capability_gate_fail_closed_on_missing_tier1_symbols(self):
        """仅缺扩展子系统符号时，Tier-0 保持可用，缺失的 Tier-1 域必须 Fail-Closed 熔断。"""
        prof = make_minimal_profile(
            anchors={
                "G_GAMESTATE": {"value": 0x1000},
                "G_IDLER": {"value": 0x2000},
                "IDLER_PAUSED": {"value": 0x6C1},
                "FN_POST": {"value": 0x3000},
                "OP_NEW": {"value": 0x4000},
            },
            commands={"CSetGameSpeedCommand": {"vt": 0x5000, "size": 0x30}},
        )
        reg = CapabilityRegistry()
        reg.evaluate(prof)
        self.assertTrue(reg.is_available("session"))
        self.assertFalse(reg.is_available("intelligence"))
        with self.assertRaises(CapabilityUnavailable) as cm:
            reg.require("intelligence")
        self.assertIn("rtti:CIntelligenceAgency", cm.exception.missing)

    def test_live_rtti_probe_ptr_array_and_inline(self):
        """活体 RTTI 探测器必须同时准确识别 ptr、CPdxArray<T*> 与 inline 内嵌子对象。"""
        proc = FakeProcess(base=0x140000000)
        vtables = {
            "CCountryManpower": [0x210000],
            "CIntelligenceAgency": [0x220000],
            "CState": [0x230000],
        }
        country = proc.alloc(0x1000)
        agency = proc.alloc(0x100)
        state0 = proc.alloc(0x80)
        proc.put_u64(country + 0x328, proc.base + 0x210000)  # inline
        proc.put_u64(agency + 0x00, proc.base + 0x220000)
        proc.put_u64(country + 0xFC0, agency)  # ptr
        proc.put_u64(state0 + 0x00, proc.base + 0x230000)
        proc.put_ptr_array(country + 0x460, [state0])  # array

        rules = [
            LivePtrRule("CO_MANPOWER_SUB", "CCountry", "CCountryManpower", "inline", 0x1000),
            LivePtrRule("CO_INTELLIGENCE_AGENCY", "CCountry", "CIntelligenceAgency", "ptr", 0x1000),
            LivePtrRule("CO_STATES", "CCountry", "CState", "array", 0x1000),
        ]
        found = probe_live_object(proc, country, rules, vtables)
        self.assertEqual(found["CO_MANPOWER_SUB"], 0x328)
        self.assertEqual(found["CO_INTELLIGENCE_AGENCY"], 0xFC0)
        self.assertEqual(found["CO_STATES"], 0x460)

    def test_token_chain_scanner_and_fieldmap_resolve(self):
        """无硬编码地址的 0x48 哨兵链扫描器与 Serializer fieldmap 解码验证。"""
        ib = 0x140000000
        sentinel = ib + 0x800
        n_nodes = 60
        buf = bytearray(0x2000 + n_nodes * 0x48)
        for i in range(n_nodes):
            off = 0x1000 + i * 0x48
            name = f"field_{i}".encode("ascii")
            struct.pack_into("<Q", buf, off + 0x00, sentinel)
            struct.pack_into("<Q", buf, off + 0x08, 100 + i)
            struct.pack_into("<Q", buf, off + 0x10, ib + off + 0x30)
            struct.pack_into("<I", buf, off + 0x1C, len(name) + 1)
            buf[off + 0x30 : off + 0x30 + len(name) + 1] = name + b"\x00"

        toks = extract_tokens_from_image(bytes(buf), ib)
        self.assertEqual(toks.name_of(100), "field_0")
        self.assertEqual(toks.id_of("field_59"), 159)

        prof = make_minimal_profile(
            fieldmaps={"CTestObj": [{"offset": 0xC0, "token_id": 100, "kind": "u8"}]}
        )
        fm = resolve_fieldmap(prof, toks, "CTestObj")
        self.assertEqual(fm["field_0"]["offset"], 0xC0)

    def test_command_runner_dry_run_reject_and_post(self):
        """CommandRunner 必须完整覆盖 dry_run 零注入、CanExecute 拒绝释放、正常发令回读。"""
        spec = CommandSpec(cls="CTestCommand", vt=0x2A00000, size=0x40, can_execute=0x1100000)

        # 1) dry_run: 零内存分配、零调用
        g_dry = FakeGame()
        r_dry = dispatch_command(g_dry, spec, field_writes=[(0x28, "<i", 7)], dry_run=True)
        self.assertTrue(r_dry["ok"] and r_dry["dry_run"])
        self.assertEqual(g_dry.calls, [])

        # 2) CanExecute 拒绝：必须传 NULL (0) 作为第二参数、释放内存且绝不投递
        seen_canexec_args = []

        def _reject_call(addr, args, **kw):
            seen_canexec_args.append(tuple(args))
            return 0

        g_rej = FakeGame(call_handler=_reject_call)
        be_rej = _FakeCmdBackend()
        r_rej = dispatch_command(g_rej, spec, field_writes=[(0x28, "<i", 7)], backend=be_rej)
        self.assertFalse(r_rej["ok"])
        self.assertEqual(r_rej["rejected"], "can_execute_false")
        self.assertEqual(len(seen_canexec_args), 1)
        self.assertEqual(seen_canexec_args[0][1], 0, "CanExecute 第二参数必须传 NULL(0)，严禁传入 CSession*")
        self.assertEqual(len(be_rej.freed), 1)
        self.assertEqual(be_rej.posted, [])

        # 3) 正常发令：写字段、挂 fake_vtable、post_drained(真实 posted 协议) 并执行 verify
        g_ok = FakeGame(call_handler=lambda addr, args, **kw: 1)
        be_ok = _FakeCmdBackend(post_ok=True)
        r_ok = dispatch_command(
            g_ok,
            spec,
            field_writes=[(0x28, "<i", 42)],
            backend=be_ok,
            verify=lambda: {"confirmed": True},
        )
        self.assertTrue(r_ok["ok"])
        self.assertEqual(r_ok["verified"], {"confirmed": True})
        self.assertEqual(len(be_ok.fake_vts), 1)
        self.assertEqual(g_ok.p.i32(be_ok.posted[0] + 0x28), 42)

    def test_offsets_proxy_sync_and_no_annotations_leak(self):
        """offsets 必须动态透传 offsets_win 更新且严禁泄露 __future__.annotations。"""
        import offsets as O
        import offsets_win as OW

        self.assertFalse(hasattr(O, "annotations"))
        self.assertFalse(hasattr(OW, "annotations"))
        self.assertNotIn("annotations", O.__all__)

        orig = OW.G_GAMESTATE
        try:
            OW.G_GAMESTATE = orig + 0x10
            self.assertEqual(O.G_GAMESTATE, orig + 0x10)
        finally:
            OW.G_GAMESTATE = orig
        self.assertEqual(O.G_GAMESTATE, orig)

    def test_fieldmap_i64_vs_fixed_decoding(self):
        """fieldmap.read_fields 仅对显式 fixed 或已知定点字段除 1e5，普通 i64 返回原整数。"""
        import fieldmap as fm

        g = FakeGame()
        obj = g.p.alloc(0x40)
        g.p.put_i64(obj + 0x08, 123456)
        g.p.put_i64(obj + 0x10, 250000)
        res = fm.read_fields(
            g,
            obj,
            {0x08: ("division_template_id", "i64"), 0x10: ("organisation", "i64")},
        )
        self.assertEqual(res["division_template_id"], 123456)
        self.assertEqual(res["organisation"], 2.5)

    def test_dll_bridge_ai_capability_fail_closed_and_symbols(self):
        """M0 `dll_bridge_ai` 能力域缺锚点须 Fail-Closed，真实 profile 须零误差解析全部 13 个符号。"""
        # 1) 缺失 H3 锚点时必须 Fail-Closed 熔断
        partial_prof = make_minimal_profile(
            anchors={
                "FN_SESSION_UPDATE": {"value": 0x1000},
                "SESSION_EXEC_BUSY_FLAG": {"value": 0x6CC},
                "SESSION_SP_BYPASS": {"value": 0x3C},
                "SESSION_MACHINE_ID": {"value": 0x84},
                "FN_COUNTRY_AI_GET_COUNTRY": {"value": 0x2000},
                "FN_COUNTRY_AI_IS_DISABLED": {"value": 0x3000},
            },
        )
        partial_prof["vtables"] = {
            "CCountryAI": [0x4000],
            "CAICore": [0x4100],
            "CAIMilitaryMinister": [0x4200],
            "CAIInteriorMinister": [0x4300],
            "CAIPoliticalMinister": [0x4400],
            "CAIForeignMinister": [0x4500],
        }
        reg = CapabilityRegistry()
        reg.evaluate(partial_prof)
        self.assertFalse(reg.is_available("dll_bridge_ai"))
        with self.assertRaises(CapabilityUnavailable) as cm:
            reg.require("dll_bridge_ai")
        self.assertIn("anchor:FN_AI_DISPATCH_MODULES", cm.exception.missing)

        # 2) 补齐 H3 后能力域就绪
        partial_prof["anchors"]["FN_AI_DISPATCH_MODULES"] = {"value": 0x3500}
        reg.evaluate(partial_prof)
        self.assertTrue(reg.is_available("dll_bridge_ai"))

        # 3) 真实 profile 下全部 13 个 M0 符号必须与 offsets_win 完全一致
        prof_path = os.path.join(ROOT, "research", "windows", "profile_1.19.5.0.json")
        if os.path.isfile(prof_path):
            import offsets_win as OW

            with open(prof_path, encoding="utf-8") as fh:
                prof = json.load(fh)
            ctx = ABIContext(profile=prof, tokens=TokenTable.load_gz(os.path.join(CALLING, "tokens.json.gz")))
            self.assertTrue(ctx.capabilities.is_available("dll_bridge_ai"))
            for sym in (
                "CMD_FN_SESSION_UPDATE",
                "SESSION_EXEC_BUSY_FLAG",
                "SESSION_SP_BYPASS",
                "SESSION_MACHINE_ID",
                "AI_FN_GET_COUNTRY",
                "AI_FN_IS_DISABLED",
                "AI_FN_DISPATCH_MODULES",
                "AI_VT_COUNTRY_AI",
                "AI_VT_CORE",
                "AI_VT_MILITARY_MINISTER",
                "AI_VT_INTERIOR_MINISTER",
                "AI_VT_POLITICAL_MINISTER",
                "AI_VT_FOREIGN_MINISTER",
            ):
                self.assertIn(sym, ctx.resolved)
                self.assertGreater(ctx.resolved[sym], 0)
                self.assertEqual(getattr(OW, sym), ctx.resolved[sym])


if __name__ == "__main__":
    unittest.main()
