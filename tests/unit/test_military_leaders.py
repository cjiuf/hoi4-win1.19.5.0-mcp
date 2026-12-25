# -*- coding: utf-8 -*-
"""calling/domains/military_leaders 离线单元测试（复用 tests/fakes.py）。"""
from __future__ import annotations

import os
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
for _p in (ROOT, CALLING):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import legality  # noqa: E402
import offsets as O  # noqa: E402
from domains import _ml_leaders_ops as ops  # noqa: E402
from domains import _ml_leaders_read as read_mod  # noqa: E402
from domains.military_leaders import MilitaryLeadersMixin  # noqa: E402
from tests.fakes import FakeProcess  # noqa: E402


class _LeadersGame(MilitaryLeadersMixin):
    """基于 FakeProcess 的最小离线 MilitaryLeadersMixin 宿主。"""

    def __init__(self, proc=None, tag="GER", cp=40.0, pp=120.0):
        self.p = proc or FakeProcess(default_zero=True, pid=61234)
        self.p._alloc_cursor = 0x10000000000 + 0x10000  # 落在 _is_heap_ptr 合法范围
        self._tag = tag
        self._cp = cp
        self._pp = pp
        self._country_ptr = self.p.alloc(0x1200)
        self.sent_commands = []
        self.oi = types.SimpleNamespace(
            singleton=lambda _name: 0,
            class_of=lambda _ptr: "CArmyLeader",
        )

    def va(self, rva):
        return self.p.base + int(rva)

    def _c(self, tag=None):
        host = self
        t_up = (tag or self._tag).upper()

        class _DynCountry:
            tag = t_up
            tag_id = 1
            ptr = host._country_ptr

            @property
            def command_power(self):
                return host._cp

            @property
            def political_power(self):
                return host._pp

        return _DynCountry()

    def win_scan_class(self, _cls):
        return []

    def handle_of(self, ptr):
        return {
            "type": self.p.i32(ptr + 0x08),
            "id": self.p.i32(ptr + 0x0C),
        }

    def send_command(self, name, payload, tag=None):
        self.sent_commands.append((name, dict(payload), tag))
        return {"ok": True, "posted": 1}

    def _settle(self, _s=0.0):
        return None


class TestMilitaryLeadersRead(unittest.TestCase):
    """覆盖角色/顾问池/将领静态与动态槽读取、可用性过滤与排序。"""

    def test_extract_char_key_and_name_primary_and_fallback_scan(self):
        g = _LeadersGame()
        ch1 = g.p.alloc(0x100)
        g.p.put_msvc_string(ch1 + read_mod.CH_KEY, "GER_heinz_guderian")
        g.p.put_msvc_string(ch1 + read_mod.CH_NAME, "Heinz Guderian")
        self.assertEqual(g._extract_char_key_and_name(ch1), ("GER_heinz_guderian", "Heinz Guderian"))

        # 偏移漂移兜底扫描（将 key 放在 +0x50，名字放在 +0x18）
        ch2 = g.p.alloc(0x100)
        g.p.put_msvc_string(ch2 + 0x18, "Erwin Rommel")
        g.p.put_msvc_string(ch2 + 0x50, "GER_erwin_rommel")
        self.assertEqual(g._extract_char_key_and_name(ch2), ("GER_erwin_rommel", "Erwin Rommel"))

    def test_advisor_pool_and_province_ptr(self):
        g = _LeadersGame()
        adv1 = g.p.alloc(0x80)
        g.p.put_msvc_string(adv1 + read_mod._ADVISOR_KEY_OFF, "GER_martin_bormann")
        g.win_scan_class = lambda cls: [adv1] if cls == "CAdvisor" else []
        self.assertEqual(g.find_advisor("GER_martin_bormann"), adv1)
        self.assertEqual(g.find_advisor("martin_bormann"), adv1)
        self.assertEqual(g.find_advisor("nonexistent"), 0)

        # province_ptr 纯内存查表
        gs = g.p.alloc(0x400)
        g.p.put_u64(g.va(O.G_GAMESTATE), gs)
        g.p.put_ptr_array(gs + getattr(O, "GS_PROVINCES", 0x2B0), [0x0, 0xABC01, 0xABC02])
        self.assertEqual(g.province_ptr(1), 0xABC01)
        self.assertEqual(g.province_ptr(99), 0)

    def test_generals_win_direct_static_dynamic_and_available_sort(self):
        g = _LeadersGame()
        cc = g.p.alloc(0x200)
        g.p.put_u64(g._country_ptr + read_mod._CO_COUNTRY_CHARACTERS, cc)

        # 陆军静态将领（军长 rank=1）+ 动态将领（元帅 rank=0）+ 海军将领
        al_static = g.p.alloc(0x1000)
        g.p.put_msvc_string(al_static + read_mod._LEADER_KEY_OFF, "GER_erich_von_manstein")
        g.p.put_msvc_string(al_static + read_mod._LEADER_NAME_OFF, "Erich von Manstein")
        g.p.put_i32(al_static + legality.AL_RANK, 1)
        g.p.put_i32(al_static + g.AL_ATTACK, 4)
        g.p.put_i32(al_static + g.AL_DEFENSE, 4)
        g.p.put_i32(al_static + g.AL_PLANNING, 5)
        g.p.put_i32(al_static + g.AL_LOGISTICS, 3)

        al_dyn = g.p.alloc(0x1000)
        g.p.put_msvc_string(al_dyn + read_mod._LEADER_KEY_OFF, "emil_pickelhaubt")
        g.p.put_msvc_string(al_dyn + read_mod._LEADER_NAME_OFF, "Emil Pickelhaubt")
        g.p.put_i32(al_dyn + legality.AL_RANK, 0)
        g.p.put_i32(al_dyn + g.AL_ATTACK, 1)
        g.p.put_i32(al_dyn + g.AL_DEFENSE, 2)
        g.p.put_i32(al_dyn + g.AL_PLANNING, 1)
        g.p.put_i32(al_dyn + g.AL_LOGISTICS, 1)

        nl = g.p.alloc(0x100)
        g.p.put_msvc_string(nl + read_mod._LEADER_KEY_OFF, "GER_karl_donitz")
        g.p.put_msvc_string(nl + read_mod._LEADER_NAME_OFF, "Karl Donitz")

        g.p.put_ptr_array(cc + read_mod._CC_CHAR_ARRAY, [])
        g.p.put_ptr_array(cc + read_mod._CC_ARMY_ARRAY, [al_static, al_dyn])
        g.p.put_ptr_array(cc + read_mod._CC_NAVY_ARRAY, [nl])

        with mock.patch.object(sys, "platform", "win32"), \
             mock.patch.object(legality, "character_defs", return_value={"GER_erich_von_manstein": {}}), \
             mock.patch.object(legality, "leader_available", side_effect=lambda _g, k, _t: (
                 (False, "focus locked") if k == "GER_karl_donitz" else (True, None)
             )):
            res = g.generals("GER")
            self.assertEqual(res["count"], 3)
            self.assertEqual(res["available_count"], 2)
            by_key = {r["key"]: r for r in res["generals"]}
            self.assertFalse(by_key["GER_erich_von_manstein"]["dynamic"])
            self.assertTrue(by_key["emil_pickelhaubt"]["dynamic"])
            self.assertEqual(by_key["emil_pickelhaubt"]["rank"], "field_marshal")
            self.assertFalse(by_key["GER_karl_donitz"]["available"])
            self.assertEqual(by_key["GER_karl_donitz"]["unavailable_reason"], "focus locked")

            # available_generals 按四维总和降序排列且支持军衔筛选
            avail_all = g.available_generals("GER")
            self.assertEqual([r["key"] for r in avail_all["generals"]],
                             ["GER_erich_von_manstein", "emil_pickelhaubt"])
            avail_fm = g.available_generals("GER", rank="field_marshal")
            self.assertEqual([r["key"] for r in avail_fm["generals"]], ["emil_pickelhaubt"])


class TestMilitaryLeadersOps(unittest.TestCase):
    """覆盖 promote_general 与 recruit_unit_leader 的校验、干跑、发令与验真路径。"""

    def test_promote_general_validation_and_success(self):
        g = _LeadersGame()
        ch = g.p.alloc(0x200)
        lp = g.p.alloc(0x1000)
        g.p.put_msvc_string(ch + read_mod.CH_KEY, "GER_rommel")
        g.p.put_u64(ch + ops._PROMOTE_CH_LEADER_OFF, lp)
        g.p.put_i32(lp + 0x08, 4713)
        g.p.put_i32(lp + 0x0C, 77)
        g.p.put_i32(lp + ops._PROMOTE_RANK_OFF, 1)  # corps commander
        g.all_characters = lambda _tag=None: [ch]

        # 未知角色抛 KeyError
        with self.assertRaises(KeyError):
            g.promote_general("GER_unknown")

        # 已是元帅直接拒绝
        g.p.put_i32(lp + ops._PROMOTE_RANK_OFF, 0)
        r_already = g.promote_general("GER_rommel")
        self.assertFalse(r_already["ok"])
        self.assertIn("already a field marshal", r_already["error"])

        # 合法军长提拔：发令后模拟军衔升为 0
        g.p.put_i32(lp + ops._PROMOTE_RANK_OFF, 1)
        orig_send = g.send_command

        def _promote_send(name, payload, tag=None):
            g.p.put_i32(lp + ops._PROMOTE_RANK_OFF, 0)
            return orig_send(name, payload, tag)

        g.send_command = _promote_send
        r_ok = g.promote_general("GER_rommel")
        self.assertTrue(r_ok["ok"])
        self.assertTrue(r_ok["promoted"])
        self.assertEqual((r_ok["rank_before"], r_ok["rank_after"]), (1, 0))
        self.assertEqual(g.sent_commands[0][0], "CPromoteUnitLeaderCommand")
        self.assertEqual(g.sent_commands[0][1]["arg0"], (77 << 32) | 4713)

    def test_recruit_unit_leader_invalid_type_dry_run_and_verified(self):
        g = _LeadersGame(cp=30.0, pp=100.0)
        bad = g.recruit_unit_leader("space_marine")
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["blocked_by"], "invalid_leader_type")

        # 干跑路径（Windows）：CanExecute=True 时零投递预览，且必须释放临时 cmd 堆对象
        can_exec_rc = {"val": 1}
        freed_cmds = []
        g.call = lambda *_a, **_kw: can_exec_rc["val"]
        fake_cw = types.SimpleNamespace(
            spec_of=lambda _name: {"can_execute": 0x5678, "vt": 0x1234, "size": 0x40},
            build_command=lambda _g, _name, _fields: 0x5555,
            post_drained=lambda *_a, **_kw: {"ok": True, "posted": 1},
            free=lambda _g, ptr: freed_cmds.append(ptr),
        )
        g._country_leader_ptrs = lambda _tag=None: {"army": [], "navy": []}
        g.all_characters = lambda _tag=None: []
        with mock.patch.object(sys, "platform", "win32"), \
             mock.patch.dict(sys.modules, {"cmdwin": fake_cw}):
            dry = g.recruit_unit_leader("general", dry_run=True)
            self.assertTrue(dry["ok"])
            self.assertTrue(dry["dry_run"])
            self.assertTrue(dry["can_execute"])
            self.assertEqual(dry["role"], "corps_commander")
            self.assertEqual(dry["engine_type_code"], 1)
            self.assertEqual(freed_cmds, [0x5555], "dry_run 未入队必须释放 cmd 防止堆泄漏")

            # CanExecute 拒绝路径：同样必须释放 cmd
            freed_cmds.clear()
            can_exec_rc["val"] = 0
            rej = g.recruit_unit_leader("admiral", dry_run=False)
            self.assertFalse(rej["ok"])
            self.assertEqual(rej["blocked_by"], "can_execute_refused")
            self.assertEqual(freed_cmds, [0x5555], "CanExecute 拒绝时必须释放 cmd")

            # 真实发令但无状态变化 -> no_effect_observed（已入队 posted=1 绝不可释放防 UAF）
            freed_cmds.clear()
            can_exec_rc["val"] = 1
            noop = g.recruit_unit_leader("general", dry_run=False)
            self.assertFalse(noop["ok"])
            self.assertEqual(noop["blocked_by"], "no_effect_observed")
            self.assertEqual(freed_cmds, [], "已入队命令绝不可释放以防 UAF")

            # 真实发令 + 新将领出现在 +0x70 + 消耗 15 CP -> verified=True
            new_al = g.p.alloc(0x1000)
            g.p.put_msvc_string(new_al + ops._LEADER_KEY_OFF, "new_gen_1")
            g.p.put_msvc_string(new_al + ops._LEADER_NAME_OFF, "Hans New")
            g.p.put_i32(new_al + legality.AL_RANK, 1)
            g.p.put_i32(new_al + g.AL_ATTACK, 2)
            g.p.put_i32(new_al + g.AL_DEFENSE, 3)
            g.p.put_i32(new_al + g.AL_PLANNING, 2)
            g.p.put_i32(new_al + g.AL_LOGISTICS, 1)

            state = {"posted": False}

            def _post_ok(*_a, **_kw):
                state["posted"] = True
                g._cp = 15.0
                return {"ok": True, "posted": 1}

            fake_cw.post_drained = _post_ok
            g._country_leader_ptrs = lambda _tag=None: {
                "army": [new_al] if state["posted"] else [],
                "navy": [],
            }
            rec = g.recruit_unit_leader("general", dry_run=False)
            self.assertTrue(rec["ok"])
            self.assertTrue(rec["verified"])
            self.assertEqual(rec["leader_key"], "new_gen_1")
            self.assertEqual(rec["command_power_spent"], 15.0)
            self.assertEqual(rec["stats"]["defense"], 3)


if __name__ == "__main__":
    unittest.main()
