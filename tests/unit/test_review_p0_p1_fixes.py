# -*- coding: utf-8 -*-
"""2026-12-24 main 分支审查发现的 P0 + P1 缺陷全量回归测试。"""
from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
for _p in (ROOT, CALLING):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from engine_abi.command import CommandSpec, dispatch_command
from game_model import army_training as AT
from game_model import mio
from game_model import mio_assign as MA
from game_model import navy_ext as NE
from game_model import navy_hq as NHQ
from game_model import subdoctrines as SD
from mcp_server.compact import inspect_topics, validate_plan
from tests.fakes import FakeGame


class _LeakCheckBackend:
    """记录全部 alloc/free，验证拒绝与失败路径零堆泄漏。"""

    def __init__(self, *, allow_exec: bool = True, post_ok: bool = True) -> None:
        self.allow_exec = allow_exec
        self.post_ok = post_ok
        self.allocated: list[int] = []
        self.freed: list[int] = []
        self.posted: list[int] = []

    def alloc(self, game, size: int) -> int:
        ptr = game.p.alloc(size)
        self.allocated.append(ptr)
        return ptr

    def free(self, game, ptr: int) -> None:
        self.freed.append(ptr)

    def can_exec(self, game, cmd_ptr: int, rva: int) -> bool:
        return self.allow_exec

    def attach_fake_vtable(self, game, cmd_ptr: int, vt: int) -> None:
        return None

    def post_drained(self, game, cmd_ptr: int) -> dict:
        self.posted.append(cmd_ptr)
        return {"ok": self.post_ok, "posted": self.post_ok}


class TestP0Fixes(unittest.TestCase):
    def test_p0_1_full_tools_always_inject_cmd_backend(self) -> None:
        """Full 模式下 hoi4_unlock_subdoctrine 与 hoi4_army_training 必须显式传入 backend。"""
        import mcp.server as srv_pkg
        from mcp.tools import common, doctrines_ext, military

        srv = common._srv() if "server" in sys.modules else srv_pkg
        fake_g = SimpleNamespace()
        fake_bk = object()
        with patch.object(srv, "game", return_value=fake_g), \
             patch.object(doctrines_ext, "ensure_cmd_backend", return_value=fake_bk), \
             patch.object(SD, "unlock_subdoctrine", return_value={"ok": True}) as m_sd:
            out1 = doctrines_ext._unlock_subdoctrine({
                "service": "land", "track_index": 0, "subdoctrine": "SUBDOCTRINE_X",
            })
            self.assertTrue(out1["ok"])
            self.assertIs(m_sd.call_args.kwargs["backend"], fake_bk)

        with patch.object(srv, "game", return_value=fake_g), \
             patch.object(common, "ensure_cmd_backend", return_value=fake_bk), \
             patch.object(AT, "set_army_training", return_value={"ok": True}) as m_at:
            out2 = military._army_training({"orders_group": "0", "enabled": True})
            self.assertTrue(out2["ok"])
            self.assertIs(m_at.call_args.kwargs["backend"], fake_bk)

    def test_p0_2_select_prototype_reward_reads_live_rewards_and_maps_index(self) -> None:
        """special_projects_status 暴露 prototype_rewards，select_prototype_reward 自动把 option_index 映射为 token_id。"""
        from pe_sub import projects_rewards as pr
        import projects_win as pw

        g = FakeGame()
        p = g.p
        co_ptr = p.alloc(0x1100)
        ps_ptr = p.alloc(0x100)
        pool_ptr = p.alloc(0x40)
        item_ptr = p.alloc(pw.ITEM_STRIDE)
        def_ptr = p.alloc(0x400)
        rw_arr = p.alloc(0x20)
        rw_ptr = p.alloc(0x180)
        opt_arr = p.alloc(pr.OPT_ENTRY_STRIDE * 2)

        proj_h = (501 << 32) | 86
        p.put_u64(co_ptr + pw.CO_PROGRAM_STATUS, ps_ptr)
        p.put_u64(ps_ptr + pw.PS_POOL, pool_ptr)
        p.write(pool_ptr + pw.POOL_ITEMS, struct.pack("<Qii", item_ptr, 1, 1))
        p.put_u64(item_ptr + pw.ITEM_HANDLE, proj_h)
        p.put_i32(item_ptr + pw.ITEM_TAG, 68)
        p.put_i32(item_ptr + pw.ITEM_TOKEN, 1234)
        p.put_u64(item_ptr + pr.PROJ_DEF_OFF, def_ptr)
        p.write(item_ptr + pr.PROJ_COMPLETED_BYTE_OFF, b"\x01")
        p.write(def_ptr + pr.DEF_REWARDS_ARR_OFF, struct.pack("<Qii", rw_arr, 1, 1))
        p.put_u64(rw_arr, rw_ptr)
        p.put_i32(rw_ptr + pr.REWARD_ID_OFF, 36179)
        p.write(rw_ptr + pr.REWARD_OPTS_ARR_OFF, struct.pack("<Qii", opt_arr, 2, 2))
        p.put_i32(opt_arr + pr.OPT_TOKEN_ID_OFF, 36180)
        p.put_i32(opt_arr + pr.OPT_ENTRY_STRIDE + pr.OPT_TOKEN_ID_OFF, 36181)

        g._c = lambda tag=None: SimpleNamespace(ptr=co_ptr, tag="USA", tag_id=68)  # type: ignore[method-assign]
        st = pw.special_projects_status(g, tag="USA")
        self.assertTrue(st["ok"])
        self.assertEqual(len(st["projects"]), 1)
        self.assertTrue(st["projects"][0]["completed"])
        self.assertEqual(st["projects"][0]["prototype_rewards"][0]["option_token_ids"], [36180, 36181])

        dry = pw.select_prototype_reward(g, [86, 501], 36179, option_index=1, tag="USA", dry_run=True)
        self.assertTrue(dry["ok"])
        self.assertEqual(dry["option_token_id"], 36181)

    def test_p0_3_all_new_rvas_declared_in_abi_spec(self) -> None:
        """今日新增 7 个关键 PE RVA 符号必须全量进入 abi_spec.json 声明式重算规则。"""
        with open(os.path.join(ROOT, "engine_abi", "spec", "abi_spec.json"), encoding="utf-8") as fh:
            spec = json.load(fh)
        all_keys = set()
        for sec in ("anchor_bindings", "rtti_bindings", "cmd_bindings", "action_bindings"):
            all_keys.update((spec.get(sec) or {}).keys())
        for sym in (
            "DOC_VT_SUB_TEMPLATE",
            "INTEL_VT_MISSION_TARGET",
            "MIO_VT_TRAIT_REF",
            "NHQ_VT_ASSIGN", "NHQ_SIZE_ASSIGN", "NHQ_CANEXEC_ASSIGN", "NHQ_EXEC_ASSIGN",
            "NHQ_VT_REMOVE", "NHQ_SIZE_REMOVE", "NHQ_CANEXEC_REMOVE", "NHQ_EXEC_REMOVE",
        ):
            self.assertIn(sym, all_keys, f"{sym} 缺失于 abi_spec.json")


class TestP1Fixes(unittest.TestCase):
    def test_p1_1_compact_specs_empty_law_handle_lists_and_topics(self) -> None:
        """Compact 计划校验必须放行空串清除占领法、整数海军级别、仅团级支援连与列表强校验，并暴露新深查主题。"""
        ok_cases = [
            ("set_target_occupation_policy", {"target_tag": "POL", "law": ""}),
            ("set_state_occupation_policy", {"state_id": 10, "law": ""}),
            ("set_navy_engagement", {"task_forces": ["55:1"], "level": 2}),
            ("set_navy_repair_mode", {"task_forces": [[55, 1]], "priority": 3}),
            ("mio_queue_trait", {"org": [79, 33], "trait": 34491}),
            ("edit_template", {"template": "Infantry", "regimental_support": {"field_guns": 2}}),
        ]
        for op, args in ok_cases:
            ok, errs = validate_plan({"actions": [{"op": op, "args": args}]})
            self.assertTrue(ok, f"{op} 应合法，实际 errors={errs}")

        # 传字符串给 task_forces 必须被 handle_list 拦截
        ok_bad, _ = validate_plan({"actions": [{"op": "set_navy_engagement", "args": {"task_forces": "55:1", "level": 2}}]})
        self.assertFalse(ok_bad)

        # 新深查主题 subdoctrines + mio/armies 扩展字段
        ok_ins, errs_ins = validate_plan({"inspect": [{"topic": "subdoctrines"}]})
        self.assertTrue(ok_ins, errs_ins)
        with patch.object(SD, "subdoctrine_status", return_value={"ok": True, "services": []}), \
             patch.object(SD, "list_subdoctrines", return_value={"ok": True, "subdoctrines": []}):
            res = inspect_topics(SimpleNamespace(), [{"topic": "subdoctrines"}], tag="USA")
            self.assertTrue(res["results"][0]["ok"])
            self.assertIn("catalog", res["results"][0]["data"])

    def test_p1_2_mio_unlocked_traits_rbtree_and_country_policy_mapping(self) -> None:
        """MIO 必须从 +0x140 红黑树中序读取 unlocked_traits，并为 NOR 匹配含本国政策的脚本列表。"""
        from game_model._abi_offsets import load_scalars
        from game_model._mio_meta import match_trait, select_script_policy_keys

        g = FakeGame()
        p = g.p
        sc = load_scalars()
        org_ptr = p.alloc(0x200)
        head = p.alloc(0x40)
        n_root = p.alloc(0x40)
        n_left = p.alloc(0x40)
        n_right = p.alloc(0x40)

        # 构造哨兵 head (_Isnil=1) 与 3 节点红黑树：left(34491) < root(34494) < right(34499)
        p.write(head + 0x00, struct.pack("<QQQ", n_left, n_root, n_right))
        p.write(head + 0x18, b"\x01\x01")
        for node, left, parent, right, tok in (
            (n_root, n_left, head, n_right, 34494),
            (n_left, head, n_root, head, 34491),
            (n_right, head, n_root, head, 34499),
        ):
            p.write(node + 0x00, struct.pack("<QQQ", left, parent, right))
            p.write(node + 0x18, b"\x00\x00")
            p.put_i32(node + 0x28, tok)
        p.write(org_ptr + sc["MIO_ORG_UNLOCKED"], struct.pack("<QQ", head, 3))

        got = mio._read_unlocked_trait_tokens(p, org_ptr, sc)
        self.assertEqual(got, [34491, 34494, 34499])

        with tempfile.TemporaryDirectory() as td:
            pdir = os.path.join(td, "common", "military_industrial_organization", "policies")
            os.makedirs(pdir)
            with open(os.path.join(pdir, "p.txt"), "w", encoding="utf-8") as fh:
                fh.write("mio_policy_general_a = {}\nmio_policy_NOR_special = {}\nmio_policy_RAJ_special = {}\n")
            self.assertEqual(select_script_policy_keys(td, 2, "NOR"), ["mio_policy_general_a", "mio_policy_NOR_special"])
            self.assertEqual(select_script_policy_keys(td, 1, "ENG"), ["mio_policy_general_a"])

        with self.assertRaises(ValueError):
            match_trait({"key": "k", "traits": [{"token_id": 1, "key": "a"}]}, True)

    def test_p1_3_mio_assign_colon_handles_substring_and_single_scan(self) -> None:
        """mio_assign 支持 '79:761'/'56:1091' 句柄、子串匹配，非法 0x 不抛异常，且不重复扫 MIO。"""
        g = FakeGame()
        p = g.p
        co_ptr = p.alloc(0x200)
        ps = p.alloc(0x100)
        lp = p.alloc(0x100)
        line_h = (1091 << 32) | 56
        sc = {
            "CO_PRODUCTION_STATUS": 0x100, "MIO_PS_MIL_LINES": 0x58,
            "MIO_LINE_HANDLE": 0x08, "MIO_LINE_ORG_HANDLE": 0x90,
            "VT_MIL_LINE": 0x29F8520, "VT_NAV_LINE": 0x29F86A0,
            "MIO_VT_SET_MANUFACTURER": 0x2A9C430, "MIO_SIZE_SET_MANUFACTURER": 0x40,
            "MIO_CANEXEC_SET_MANUFACTURER": 0x1A32C00, "MIO_EXEC_SET_MANUFACTURER": 0x1A31F80,
        }
        p.put_u64(co_ptr + 0x100, ps)
        arr = p.alloc(0x10)
        p.put_u64(arr, lp)
        p.write(ps + 0x58, struct.pack("<Qii", arr, 1, 1))
        p.put_u64(lp, p.base + sc["VT_MIL_LINE"])
        p.put_u64(lp + 0x08, line_h)
        p.put_u64(lp + 0x90, 0)

        g._c = lambda tag=None: SimpleNamespace(ptr=co_ptr, tag="USA", tag_id=68)  # type: ignore[method-assign]
        g.player_tag = lambda: "USA"  # type: ignore[method-assign]
        g.production_lines = lambda tag=None: [{"index": 0, "equipment": "medium_tank_chassis_1", "factories": 8}]  # type: ignore[method-assign]

        fake_mios = {"ok": True, "mios": [{"key": "chrysler_corp", "name": "Chrysler", "handle": [79, 761]}]}
        with patch.object(MA, "load_scalars", return_value=sc), \
             patch.object(MA, "list_mios", return_value=fake_mios) as m_lm:
            listing = MA.list_production_manufacturers(g, "USA")
            self.assertEqual(listing["lines"][0]["class"], "CMilitaryProductionLine")
            self.assertEqual(listing["lines"][0]["handle_str"], "56:1091")

            dry_colon = MA.set_production_manufacturer(g, "56:1091", "79:761", tag="USA", dry_run=True)
            self.assertTrue(dry_colon["ok"])
            self.assertEqual(dry_colon["requested_mio_handle"], [79, 761])

            m_lm.reset_mock()
            dry_sub = MA.set_production_manufacturer(g, "medium_tank_chassis_1", "chrys", tag="USA", dry_run=True)
            self.assertTrue(dry_sub["ok"])
            self.assertEqual(dry_sub["requested_mio_key"], "chrysler_corp")
            self.assertEqual(m_lm.call_count, 1)

            bad = MA.set_production_manufacturer(g, "56:1091", "0xZZZ", tag="USA", dry_run=True)
            self.assertFalse(bad["ok"])

    def test_p1_4_intel_mission_tag_map_preserves_empty_slots_and_rejects_bool(self) -> None:
        """annotate_operative_missions 必须使用原始 0-based _tags 避免空槽导致 tag_id 错位。"""
        import _intel_mission as im

        g = FakeGame()
        p = g.p
        gs = p.alloc(0x700)
        op_mgr = p.alloc(0x40)
        arr = p.alloc(0x40)
        e_usa = p.alloc(0x60)
        ci_buf = p.alloc(0x10)
        h_ci = (99 << 32) | 4713

        p.put_u64(p.base + 0x100, gs)
        p.put_u64(gs + 0x6A0, op_mgr)
        p.write(op_mgr + 0x08, struct.pack("<Qii", arr, 4, 4))
        p.write(arr, struct.pack("<QQQQ", 0, 0, 0, e_usa))
        p.write(e_usa + 0x28, struct.pack("<Qii", ci_buf, 1, 1))
        p.put_u64(ci_buf, h_ci)

        # 关键：索引 2 为 None 空槽，若误用压缩后的 tags() 会把 tid=3 映射错位
        g._tags = ["---", "ENG", None, "USA"]
        g._load_tags = lambda: None
        g.tags = lambda: ["ENG", "USA"]
        ops = [{"key": "Agent", "packed_handle": h_ci}]
        im.annotate_operative_missions(
            g, 3, ops,
            gs_rva=0x100, opmgr_off=0x6A0, countries_off=0x08,
            net_off=0x10, ci_off=0x28, foreign_off=0x40,
            is_heap_ptr=lambda a: a >= 0x10000,
        )
        self.assertEqual(ops[0]["mission_target_tag"], "USA")

        _, _, err_bool = im.parse_mission_type(True, {"build_network": 1})
        self.assertIsNotNone(err_bool)

    def test_p1_5_templedit_grid_overflow_and_zero_null_ptr_guards(self) -> None:
        """编制网格满员必须报错而非静默吞营；null_ptr=0 时允许满列连续追加、禁止跨组混列。"""
        from land_sub.templedit_grid import SUBUNIT_GROUP_TOKEN_OFF, place_line_battalions, resolve_support_group_token

        class _P:
            def __init__(self, m):
                self._m = m

            def i32(self, a):
                return self._m[a - SUBUNIT_GROUP_TOKEN_OFF]

        inf_p, art_p, null_p = 0x100000, 0x200000, 0x900000
        p = _P({inf_p: 10113, art_p: 29161})
        # 1) 25 格满员再加 1 个营必须抛 ValueError
        with self.assertRaises(ValueError):
            place_line_battalions(p, [inf_p] * 25, ["infantry"] * 25, inf_p, "infantry", 1, null_p, (5, 5))

        # 2) null_ptr=0 且第 0 列已满 5 营时，炮兵可连续追加至第 1 列 (idx=5..6)
        s_ok, n_ok = place_line_battalions(p, [inf_p] * 5, ["infantry"] * 5, art_p, "artillery_brigade", 2, 0, (5, 5))
        self.assertEqual(len(s_ok), 7)
        self.assertEqual(n_ok[5:7], ["artillery_brigade", "artillery_brigade"])

        # 3) null_ptr=0 且第 0 列仅 3 营（未满）时，跨组加炮兵必须拒绝防止混列
        with self.assertRaises(ValueError):
            place_line_battalions(p, [inf_p] * 3, ["infantry"] * 3, art_p, "artillery_brigade", 1, 0, (5, 5))

        self.assertEqual(resolve_support_group_token(), 12188)

    def test_p1_6_dispatch_command_frees_string_and_array_on_reject_and_post_fail(self) -> None:
        """CanExecute 拒绝与投递失败必须释放 cmd_ptr 及全部长串/句柄数组辅助堆块。"""
        spec = CommandSpec(cls="CTestAllocCommand", vt=0x2A00000, size=0x60, can_execute=0x1100000)

        g1 = FakeGame()
        bk_rej = _LeakCheckBackend(allow_exec=False)
        res1 = dispatch_command(
            g1, spec,
            string_fields=[(0x28, "local_police_force_garrison_long")],
            handle_array_fields=[(0x48, [(51, 100), (51, 101)], g1.p.base + 0x100)],
            backend=bk_rej,
        )
        self.assertFalse(res1["ok"])
        self.assertEqual(len(bk_rej.allocated), 3)
        self.assertEqual(set(bk_rej.freed), set(bk_rej.allocated))

        g2 = FakeGame()
        bk_fail = _LeakCheckBackend(allow_exec=True, post_ok=False)
        res2 = dispatch_command(
            g2, spec,
            string_fields=[(0x28, "local_police_force_garrison_long")],
            backend=bk_fail,
        )
        self.assertFalse(res2["ok"])
        self.assertEqual(set(bk_fail.freed), set(bk_fail.allocated))

        # 已入队但未 drain（ok=False, posted=1, drained=False）严禁释放，防止悬垂 UAF
        class _EnqueuedNotDrainedBackend(_LeakCheckBackend):
            def post_drained(self, game, cmd_ptr: int) -> dict:
                self.posted.append(cmd_ptr)
                return {"ok": False, "posted": 1, "drained": False}

        g3 = FakeGame()
        bk_drain = _EnqueuedNotDrainedBackend(allow_exec=True)
        res3 = dispatch_command(
            g3, spec,
            string_fields=[(0x28, "local_police_force_garrison_long")],
            handle_array_fields=[(0x48, [(51, 100)], g3.p.base + 0x100)],
            backend=bk_drain,
        )
        self.assertFalse(res3["ok"])
        self.assertEqual(bk_drain.freed, [])

    def test_p1_7_8_9_navy_handle_army_wild_ptr_and_subdoc_guards(self) -> None:
        """校验 navy 句柄防御、army_training 野指针/ABI 感知、subdoctrines 零虚表短路与缓存登记。"""
        # P1-7: 小整数与 bool 不得被误解析为句柄
        self.assertIsNone(NHQ.parse_handle(True))
        self.assertIsNone(NHQ.parse_handle(1))
        self.assertIsNone(NHQ.parse_handle("1"))
        self.assertEqual(NHQ.parse_handle("51:2278"), (51, 2278))
        self.assertTrue(hasattr(NE, "list_naval_headquarters"))

        # P1-8: army_training 支持 '53:480'、拒绝未登记野指针、尊重 game.abi.resolved
        g = FakeGame()
        og_ptr = g.p.alloc(0x200)
        handle = (480 << 32) | 53
        g.p.put_u64(og_ptr + AT.OG_HANDLE_OFF, handle)
        g.abi = SimpleNamespace(resolved={"ARMY_OG_TRAINING_ENABLED": 0x1A4, "ARMY_OG_TRAINING_SHIFT": 0x1A8})
        g.order_groups = lambda tag=None: {"groups": [{"ptr": hex(og_ptr)}]}  # type: ignore[method-assign]
        self.assertEqual(AT._training_offsets(g), (0x1A4, 0x1A8))
        ptr_ok, h_ok, err_ok = AT._resolve_og(g, "53:480")
        self.assertIsNone(err_ok)
        self.assertEqual((ptr_ok, h_ok), (og_ptr, handle))
        _, _, err_wild = AT._resolve_og(g, "0xDEADBEEF")
        self.assertIsNotNone(err_wild)

        # P1-9: subdoctrines 零虚表短路 + SessionState 缓存登记
        SD.clear_subdoctrine_cache()
        registered = {}
        g_sd = FakeGame()
        g_sd.session = SimpleNamespace(register_cache=lambda k, c: registered.__setitem__(k, c))
        with patch.object(SD, "load_scalars", return_value={"DOC_VT_SUB_TEMPLATE": 0}):
            self.assertEqual(SD.scan_subdoctrine_templates(g_sd, force_refresh=True), {})
        self.assertIn("subdoctrine_templates", registered)


if __name__ == "__main__":
    unittest.main()
