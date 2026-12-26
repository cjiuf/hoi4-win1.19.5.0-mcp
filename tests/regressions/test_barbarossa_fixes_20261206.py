# -*- coding: utf-8 -*-
"""2026-12-06 苏德开战实战测试 10 项问题（#1-#10）回归测试。"""
from __future__ import annotations

import os
import struct
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)


class TestBarbarossaFixes20261206(unittest.TestCase):
    # ------------------------------------------------------------------ #1
    def test_01_combat_accepts_4713_handles_and_reads_front_reserves_all(self):
        import combat as CB
        from domains import _shared as SHARED

        # 构造模拟 CLandCombatant：+0xE8 (front)=[d1(51), d2(4713), bad(61)], +0x100 (res)=[d3(4713)], +0x20 (all)=front+res
        arr_map = {
            (0x5000, CB.CB_FRONT): [0x10000, 0x20000, 0x99999],
            (0x5000, CB.CB_RESERVES): [0x30000],
            (0x5000, CB.CB_ALL): [0x10000, 0x20000, 0x30000, 0x99999],
        }
        handles = {0x10000: 51, 0x20000: 4713, 0x30000: 4713, 0x99999: 61}

        class _FakeP:
            def i32(self, addr):
                for base, ht in handles.items():
                    if addr == base + CB.A_HANDLE:
                        return ht
                    if addr == base + CB.A_TAG:
                        return 3
                    if addr == base + CB.A_KILLED:
                        return 100
                return 0

            def i64(self, addr):
                return int(40.0 * 1e5)

        fake_g = mock.MagicMock(p=_FakeP())
        with mock.patch.object(SHARED, "_arr", side_effect=lambda _p, obj, off: arr_map.get((obj, off), [])):
            side = CB._side(fake_g, 0x5000, {3: "SOV"})
        self.assertEqual(side["front"], 2)
        if CB.CB_RESERVES is not None:
            self.assertEqual(side["reserves"], 1)
        if CB.CB_ALL is not None:
            self.assertEqual(side["in_combat"], 3)
        self.assertEqual(side["tags"], ["SOV"])
        self.assertEqual(len(side["_all"]), 3)
        self.assertNotIn(0x99999, side["_all"])

    # ------------------------------------------------------------------ #2
    def test_02_compact_frontd_and_tactical_tick_auto_run_spearhead_only(self):
        import frontd
        import divreserve as DR
        from micro import directives as DIR
        from micro import front_state as FS
        from micro import tactics as TAC

        with tempfile.TemporaryDirectory() as td:
            sp_path = os.path.join(td, "army_roles.json")
            fake_g = mock.MagicMock()
            fake_g.p = mock.MagicMock(pid=7771)
            fake_g.player_tag.return_value = "GER"
            fake_g.date.return_value = {"text": "1941.05.01", "raw": 24 * 6000}
            fake_g.date_raw.return_value = 24 * 6000
            fake_g.order_groups.return_value = {
                "groups": [{"ptr": "0x300000", "handle": [53, 300], "name": "第3集团军", "divisions": 12, "is_army_group": False}]
            }
            fake_g.__enter__ = lambda s: s
            fake_g.__exit__ = lambda s, *a: False

            r = DR.set_spearhead_task(fake_g, "第3集团军", "SOV", mode="encircle", state_path=sp_path)
            self.assertTrue(r["ok"])

            # frontd 应感知到激活的 spearhead_tasks（即便 front_directives.json 为空）
            with mock.patch.object(DR, "_load_roles_state", side_effect=lambda p=None: DR._load_roles_state(sp_path) if p is None else {}):
                pass
            with mock.patch.object(DR, "ARMY_ROLES_PATH", sp_path):
                self.assertEqual(frontd.active_spearhead_enemies(), ["SOV"])
                with mock.patch.object(DIR, "_load_front_state", return_value={"directives": {}}), \
                     mock.patch.object(FS, "_front_state", return_value={"border": [1], "para_count": 2, "spearhead_rows": [{"ptr": 1}], "manual_rows": [], "target_tag": "SOV"}), \
                     mock.patch.object(TAC, "spearhead_tactical_step", return_value={"ok": True, "orders": 2}) as m_sp, \
                     mock.patch.object(TAC, "_plug_state", side_effect=AssertionError("must not touch line fillers")):
                    tick_res = DIR.tactical_front_tick(fake_g, dry_run=True)
                self.assertTrue(tick_res["ok"])
                self.assertEqual(len(tick_res["ticks"]), 1)
                self.assertEqual(tick_res["ticks"][0]["mode"], "spearhead_only")
                self.assertEqual(tick_res["ticks"][0]["spearhead_orders"], 2)
                m_sp.assert_called_once()

    # ------------------------------------------------------------------ #3 & #4
    def test_03_04_battleplan_name_resolution_and_slice_reallocation_no_overlap(self):
        from domains.battleplan import BattleplanMixin
        import armyops as AO
        import armyops_win as AW

        og5, og6, og2 = 0x500000, 0x600000, 0x200000
        name_map = {"第5集团军": og5, "第6集团军": og6, "第2集团军": og2}
        deleted = []
        created_slices = []

        class _FakeP:
            base = 0x10000000

            def u8(self, _a):
                return 0

            def u64(self, _a):
                return 0

            def write(self, _a, _b):
                pass

        class _FakeBP(BattleplanMixin):
            p = _FakeP()

            def _c(self, tag=None):
                return mock.MagicMock(tag="GER")

            def wars(self, tag=None):
                return {"enemies": ["SOV"]}

            def _resolve_orders_group(self, og, tag=None):
                if og in name_map:
                    return name_map[og], "", []
                return 0, "not found", []

            def _best_front_segment(self, segs, _divs):
                return segs[0]

            def delete_order(self, og, oid):
                deleted.append((og, oid))
                return {"ok": True}

            def _settle(self, _s=0.5):
                pass

        # 旧订单：第5军 [0, 48571]，第6军 [51428, 100000]，第2军无订单；现在 3 军重切为 [0,33333],[33333,66666],[66666,100000]
        old_orders = {
            og5: [{"id": 97, "type": 2, "root_section": 1, "from": 0, "to": 48571}],
            og6: [{"id": 101, "type": 2, "root_section": 1, "from": 51428, "to": 100000}],
            og2: [],
        }
        cur_orders = {k: list(v) for k, v in old_orders.items()}

        def _fake_complete_plan(_g, og, front, targets, section=None, frm=0, to=100000, divisions=None):
            created_slices.append((og, frm, to))
            oid = 200 + len(created_slices)
            cur_orders[og] = [{"id": oid, "type": 2, "root_section": 1, "from": frm, "to": to}]
            return True, "", {"order_id": oid}

        def _fake_children(_g, og):
            return [
                {"id": o["id"] + 1000, "root": o["id"], "type": AW.ORDER_TYPE_OFFENSIVE, "assigned": 2, "executing": True}
                for o in cur_orders.get(og, [])
            ]

        g = _FakeBP()
        with mock.patch.object(AW, "fronts_towards", return_value=[{"front": 0xF00, "front_handle": [66, 1], "section": 1, "border_provinces": [1, 2, 3], "slice_from": 0, "slice_to": 100000}]), \
             mock.patch.object(AW, "target_provinces", return_value=[10, 11]), \
             mock.patch.object(AO, "orders_groups", return_value=[og5, og6, og2]), \
             mock.patch.object(AW, "divisions_of", return_value=[0x11, 0x22]), \
             mock.patch.object(AW, "orders", side_effect=lambda _g, og: cur_orders.get(og, [])), \
             mock.patch.object(AW, "order_children", side_effect=_fake_children), \
             mock.patch.object(AW, "complete_plan", side_effect=_fake_complete_plan), \
             mock.patch.object(AW, "assigned_breakdown", return_value={"army_assigned": 2, "front_total_assigned": 2}), \
             mock.patch.object(AW, "start_offensives", return_value=[]):
            res = g.plan_front("SOV", tag="GER", armies=["第5集团军", "第6集团军", "第2集团军"], split=True)

        self.assertTrue(res["ok"])
        # #3: 中文集团军名成功解析；#4: 旧半区 97/101 因与新 1/3 切片重合度 < 75% 被删除重切，不再重叠！
        self.assertIn((og5, 97), deleted)
        self.assertIn((og6, 101), deleted)
        self.assertEqual(len(created_slices), 3)
        # 校验三条新切片互不重叠
        slices_sorted = sorted((f, t) for _, f, t in created_slices)
        self.assertLessEqual(slices_sorted[0][1], slices_sorted[1][0])
        self.assertLessEqual(slices_sorted[1][1], slices_sorted[2][0])

    # ------------------------------------------------------------------ #5
    def test_05_spearhead_staging_continues_past_used_div(self):
        from micro import tactics as TAC
        import divreserve as DR

        # d1 已被前一个目标省占用，d2 空闲；必须 continue 检查到 d2 而不能在 d1 处 break！
        st = {
            "target_tag": "SOV",
            "enemy_provs": {10, 20},
            "owners": {1: "GER", 2: "GER", 3: "GER", 10: "SOV", 20: "SOV"},
            "own_tags": {"GER"},
            "ptype": {1: "land", 2: "land", 3: "land", 10: "land", 20: "land"},
            "adj": {1: [2, 10], 2: [1, 3], 3: [2, 20], 10: [1], 20: [3]},
            "terrain": {},
            "ours_by": {},
            "theirs_by": {10: [], 20: []},
            "spearhead_rows": [
                {"ptr": 0xA1, "prov": 1, "moving": False, "org_pct": 0.9, "str_pct": 0.9, "str": 100.0, "oos": 0, "army_key": "h:53:3", "army_ptr": 0x300},
                {"ptr": 0xA2, "prov": 2, "moving": False, "org_pct": 0.9, "str_pct": 0.9, "str": 100.0, "oos": 0, "army_key": "h:53:3", "army_ptr": 0x300},
            ],
        }
        task = {"key": "h:53:3", "ptr": "0x300", "mode": "encircle", "max_tiles": 2, "target_provinces": [10, 20], "active": True}
        with mock.patch.object(DR, "get_spearhead_tasks", return_value=[task]), \
             mock.patch.object(TAC, "_land_path", return_value=[2, 3]):
            res = TAC.spearhead_tactical_step(mock.MagicMock(), st, dry_run=True)
        moves = res["tasks"][0]["moves"]
        kinds_by_div = {m["division"]: m["kind"] for m in moves}
        self.assertEqual(kinds_by_div.get("0xa1"), "spearhead_attack")
        self.assertEqual(kinds_by_div.get("0xa2"), "spearhead_stage")

    # ------------------------------------------------------------------ #6
    def test_06_forward_rear_skips_garrison_order_type3(self):
        from micro import tactics as TAC

        st = {
            "border": [1],
            "second_line": {2},
            "other_front": set(),
            "reserve_hubs": [],
            "reserve_req": {},
            "ptype": {1: "land", 2: "land", 3: "land"},
            "owners": {1: "GER", 2: "GER", 3: "GER"},
            "own_tags": {"GER"},
            "adj": {1: [2], 2: [1, 3], 3: [2]},
            "enemy_neighbors": {},
            "staying": {3: 2},
            "incoming": {},
            "ours_by": {
                3: [
                    {"ptr": 0xD1, "prov": 3, "moving": False, "org_pct": 0.9, "str_pct": 0.9, "order_type": 3, "on_garrison_order": True, "army_role": "line_holder"},
                    {"ptr": 0xD2, "prov": 3, "moving": False, "org_pct": 0.9, "str_pct": 0.9, "order_type": None, "on_garrison_order": False, "army_role": "line_holder"},
                ]
            },
        }
        with mock.patch.object(TAC, "_land_path", return_value=[3, 2, 1]):
            res = TAC._forward_rear_divisions(mock.MagicMock(), st, {}, max_moves=4, dry_run=True)
        moved_divs = [m["division"] for m in res["moves"]]
        self.assertNotIn("0xd1", moved_divs)
        self.assertIn("0xd2", moved_divs)

    # ------------------------------------------------------------------ #7
    def test_07_plan_front_allocation_excludes_already_war_overseas_from_suicidal(self):
        import macros as MC
        import diplomacy as DIP
        import staff_supply as SS
        import divreserve as DR

        class _FakeG:
            def player_tag(self):
                return "GER"

            def date(self):
                return {"text": "1941.04.22"}

            def divisions(self, tag=None, limit=1):
                return {"count": 140} if tag == "GER" else {"count": 200}

        # 未对 SOV 开战，但已对跨海 ENG(239 师)+其他流亡盟国(335 师)开战；有效敌军仅 SOV 200 师 -> 比值 0.70 (risky, 非 suicidal!)
        fake_diplo = {
            "total_enemy_divisions_est": 774,
            "already_at_war_overseas_divisions": 574,
            "effective_enemy_divisions_est": 200,
            "co_belligerents": ["ENG", "FRA"],
            "co_belligerent_borders": [],
            "guaranteed_by": [],
            "diplomatic_blockers": [],
            "diplomatic_warnings": [],
        }
        with mock.patch.object(DIP, "war_escalation_forecast", return_value=fake_diplo), \
             mock.patch.object(DIP, "divisions_on_border", return_value={"border_provinces": 30, "divisions_on_border": 20}), \
             mock.patch.object(SS, "front_budget", return_value={"capacity": 90.0}), \
             mock.patch.object(DR, "protected_division_ptrs", return_value={}):
            res = MC.plan_front_allocation(_FakeG(), "SOV", execute=False)
        self.assertEqual(res["verdict"], "risky")
        self.assertEqual(res["effective_enemy_divisions_est"], 200)
        self.assertEqual(res["effective_force_ratio"], 0.7)
        self.assertEqual(res["force_ratio"], 0.18)

    # ------------------------------------------------------------------ #8
    def test_08_divreserve_prunes_stale_cross_save_entries(self):
        import divreserve as DR

        with tempfile.TemporaryDirectory() as td:
            sp = os.path.join(td, "army_roles.json")
            old_g = mock.MagicMock()
            old_g.p = mock.MagicMock(pid=1001)
            old_g.player_tag.return_value = "GER"
            old_g.date_raw.return_value = 24 * 6000
            old_g.order_groups.return_value = {
                "groups": [{"ptr": "0xAAA", "handle": [53, 4467], "name": "旧档装甲军", "divisions": 12, "is_army_group": False}]
            }
            DR.set_spearhead_task(old_g, "旧档装甲军", "SOV", state_path=sp)

            # 切换到另一存档（只有 [53, 1]，原 [53, 4467] 不存在）
            new_g = mock.MagicMock()
            new_g.p = mock.MagicMock(pid=2002)
            new_g.player_tag.return_value = "GER"
            new_g.date_raw.return_value = 24 * 5000
            new_g.order_groups.return_value = {
                "groups": [{"ptr": "0xBBB", "handle": [53, 1], "name": "第1集团军", "divisions": 24, "is_army_group": False}]
            }
            tasks = DR.get_spearhead_tasks(new_g, state_path=sp)
            self.assertEqual(tasks, [])
            roles = DR.get_army_roles(new_g, state_path=sp)
            self.assertEqual(roles["roles"], {})

    # ------------------------------------------------------------------ #9 & #10
    def test_09_10_derived_chassis_conditional_event_title_xp_advice_and_cli_status(self):
        import designmeta as DM
        import events_win as EW
        from autopilot.reddots import engine as RD
        import clausewitz as CW
        import session as SESS

        # #9e: 派生角色子底盘映射
        fake_db = {
            "chassis": {
                "small_plane_airframe_1": {"base_stats": {"build_cost_ic": 12.0, "air_agility": 35.0}},
                "medium_tank_chassis_1": {"base_stats": {"build_cost_ic": 8.0, "armor_value": 45.0, "soft_attack": 10.0}},
            },
            "modules": {},
            "upgrades": {},
        }
        self.assertEqual(DM.resolve_base_chassis_key("small_plane_cas_airframe_1", db=fake_db), "small_plane_airframe_1")
        self.assertEqual(DM.resolve_base_chassis_key("small_plane_naval_bomber_airframe_1", db=fake_db), "small_plane_airframe_1")
        self.assertEqual(DM.resolve_base_chassis_key("medium_tank_artillery_chassis_1", db=fake_db), "medium_tank_chassis_1")
        self.assertEqual(DM.resolve_base_chassis_key("medium_tank_destroyer_chassis_1", db=fake_db), "medium_tank_chassis_1")
        st_td, _ = DM.estimate_design_stats("medium_tank_destroyer_chassis_1", {}, db=fake_db)
        self.assertEqual(st_td.get("build_cost_ic"), 8.0)

        # #9d: 条件化事件标题解析与兜底
        fake_evdb = {
            "aat_news.100": {
                "kind": "news_event", "file": "events/AAT_NewsEvents.txt",
                "title": [("text", "aat_news.100.t"), ("trigger", [("has_global_flag", "SOV_winter_war_flag")])],
                "desc": [("text", "aat_news.100.desc")],
                "title_zh": "", "title_en": "", "desc_zh": "", "desc_en": "",
                "picture": "", "major": "yes", "hidden": None, "fire_only_once": None, "options": [],
            }
        }
        with mock.patch.object(EW, "load_db", return_value=fake_evdb), \
             mock.patch.object(EW, "_lookup_event_loc_fallback", side_effect=lambda k, lg: "继续战争爆发" if k == "aat_news.100.t" else ""):
            ev_info = EW.info("aat_news.100", lang="zh")
        self.assertEqual(ev_info["title"], "继续战争爆发")

        # #9a/#9b: 已 9/3 步兵不误推 inf_9_3，空军学说已锁优先推 design_equipment_preset
        fake_g = mock.MagicMock()
        fake_g.p = mock.MagicMock(pid=8888)
        fake_g.player_tag.return_value = "GER"
        fake_g._doctrine_service_locked = {(8888, "GER", "air")}
        fake_c = mock.MagicMock(tag="GER", political_power=100.0)
        fake_c.experience = {"army": 200.0, "navy": 10.0, "air": 220.0}
        fake_c.summary.return_value = {"experience": {"army": 200.0, "navy": 10.0, "air": 220.0}, "political_power": 100.0}
        fake_g._c.return_value = fake_c
        fake_g.player.return_value = fake_c
        fake_g.country.return_value = fake_c
        fake_g.date.return_value = {"text": "1941.05.01", "raw": 24 * 6000}
        fake_g.current_focus.return_value = {"current": "some_focus"}
        fake_g.research_slots.return_value = [{"slot_busy": True}]
        fake_g.construction_queue.return_value = [{"building": "arms_factory", "factories": 15}]
        fake_g.production_lines.return_value = []
        fake_g.unassigned_divisions.return_value = []
        fake_g.wars.return_value = {"enemies": []}
        fake_g.conveyors.return_value = []
        fake_g.decisions.return_value = []
        import macros as MC
        with mock.patch.object(MC, "_pick_template_for_role", return_value=("Infanterie-Division", [])), \
             mock.patch.object(MC, "_read_template_comp", return_value={"line": {"infantry": 9, "artillery_brigade": 3}, "support": {"engineer": 1, "anti_air": 1}}):
            RD.reset_state(fake_g, persist=False)
            raw = RD._scan_raw(fake_g, fast=True)
        by_code = {it["code"]: it for it in raw["items"]}
        self.assertIn("ARMY_XP_CAP", by_code)
        self.assertNotIn("inf_9_3", " ".join(by_code["ARMY_XP_CAP"]["suggested_actions"]))
        self.assertIn("design_equipment_preset", " ".join(by_code["ARMY_XP_CAP"]["suggested_actions"]))
        self.assertIn("AIR_XP_CAP", by_code)
        self.assertNotIn("unlock_doctrine", " ".join(by_code["AIR_XP_CAP"]["suggested_actions"]))
        self.assertIn("design_equipment_preset", " ".join(by_code["AIR_XP_CAP"]["suggested_actions"]))

        # #10: clausewitz.cmd_status 在 player_count=None 时不抛 TypeError
        fake_game_cls = mock.MagicMock()
        fake_inst = fake_game_cls.return_value
        fake_inst.player.return_value = mock.MagicMock(
            civilian_factories=100, military_factories=120, naval_dockyards=20,
            political_power=150, stability_base=0.8, war_support_base=0.9,
        )
        fake_info = {
            "date": "1941.05.25", "my_country": "Germany", "my_tag": "GER",
            "is_multiplayer": False, "player_count": None,
            "at_war": True, "active_land_combats": 22,
        }
        import game as GMOD
        with mock.patch.object(GMOD, "Game", fake_game_cls), \
             mock.patch.object(SESS, "info", return_value=fake_info):
            rc = CW.cmd_status(mock.MagicMock())
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
