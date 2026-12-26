# -*- coding: utf-8 -*-
"""1939 第三阶段实测第四节 Bug#1（MOD 侧）纯离线零注入回归测试。

Bug#1 MOD 侧 —— `decisions_meta` 只解析 vanilla `common/decisions`：
  MOD 决议在 `decision_meta()` 里一律落 `meta_source="not in script files"`，既拿不到
  cost / visible / available，也无法参与 `decisions(which="visible")` 的合并视图求值。
  实机证据（GER 1939.09.14，8 个 MOD 启用，scratch/proto_eval.py 实测）：
    * mod 3252560242「决议化更多铁路和补给中心」-> `main_dec_001`
      （无 visible/available 块 => 恒可点，脚本侧判定 vis+avail）
    * mod 3668472774「Force AI to leave faction」-> `NR_zhenyin_open` / `NR_zhenyin_close`
      / `NR_zy1` / `NR_zy2` / `NR_zy3`，以及带 `target_trigger` + `state_target = yes`
      的**定向**决议 `NR_zy_choose`

覆盖：
  #M1  `_read_mod_descriptor` 解析 .mod 的 path= / name=（含引号与无引号）
  #M2  `enabled_mods()` 从 dlc_load.json 解析出 (root, name)，且跳过无 common/decisions 的 MOD
  #M3  `build()` 按 VFS 顺序合并 vanilla < MOD，同名 key 后者覆盖前者
  #M4  MOD 决议被正确解析：cost / visible / available / category / fire_only_once
  #M5  `targeted` 标记正确（NR_zy_choose 带 target_trigger + state_target => True）
  #M6  `source` / `mod_name` 透出，`decision_meta()` 的 meta_source 变成 "mod:<name>"
  #M7  include_mods=False 严格退回纯 vanilla
  #M8  dlc_load.json 缺失 / assets 不可导入 / 描述符不可读 -> 全部降级为只解析 vanilla，不抛异常
  #M9  SCHEMA bump：旧 schema=1 缓存必须失效重建（否则 MOD 决议永远读不到）
  #M10 `mods_summary()` 汇总正确
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import decisions_meta as DM  # noqa: E402

# ---------------------------------------------------------------- 夹具
VANILLA_DEC = """
economy_decisions = {
\tinfrastructure_building_slot = {
\t\tcost = 25
\t\tdays_remove = 30
\t\tavailable = { has_political_power > 25 }
\t\tvisible = { has_tech = construction_tech }
\t\tfire_only_once = no
\t}
\tGER_price_controls_cat = {
\t\tcost = 50
\t\tavailable = { has_completed_focus = GER_price_controls }
\t}
}
"""

# mod 3252560242「决议化更多铁路和补给中心」原样结构：无 visible/available => 恒可点
MOD_RAIL_DEC = """
main_decision_categories_001 = {
\tmain_dec_001 = {
\t\tcomplete_effect = {
\t\t\tcustom_effect_tooltip = main_dec_001_effect
\t\t\thidden_effect = {
\t\t\t\tevery_state = { set_building_level = { type = supply_node level = 1 } }
\t\t\t}
\t\t}
\t}
}
"""

# mod 3668472774「Force AI to leave faction」原样结构（含一个定向决议）
MOD_ZY_DEC = """
NR_ZY {
\tNR_zhenyin_open = {
\t\tai_will_do = { factor = 0 }
\t\tavailable = { }
\t\tvisible = { NOT = { has_country_flag = NR_zhenyin_open } }
\t\tfire_only_once = no
\t\tcomplete_effect = { set_country_flag = NR_zhenyin_open }
\t}
\tNR_zhenyin_close = {
\t\tavailable = { }
\t\tvisible = { has_country_flag = NR_zhenyin_open }
\t\tfire_only_once = no
\t\tcomplete_effect = { clr_country_flag = NR_zhenyin_open }
\t}
\tNR_zy_choose = {
\t\tvisible = { has_country_flag = NR_zhenyin_open }
\t\ttarget_trigger = { FROM { is_capital = yes } }
\t\tstate_target = yes
\t\ton_map_mode = map_only
\t\tcomplete_effect = { every_state = { clr_state_flag = zhenyin_flag } }
\t}
\tNR_zy1 = {
\t\tavailable = { any_state = { has_state_flag = zhenyin_flag } }
\t\tcomplete_effect = { every_state = { owner = { leave_faction = yes } } }
\t}
}
"""


class _Fixture:
    """搭一套 game_dir + user_dir + 两个 MOD 的临时目录树。"""

    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="hoi4_dm_")
        self.cache = os.path.join(self.tmp, "decisions_meta.pkl")
        self.game = os.path.join(self.tmp, "game")
        self.user = os.path.join(self.tmp, "user")
        self.mod_dir = os.path.join(self.user, "mod")
        self.workshop = os.path.join(self.tmp, "workshop")
        for d in (os.path.join(self.game, "common", "decisions"),
                  self.mod_dir, self.workshop):
            os.makedirs(d, exist_ok=True)
        with open(os.path.join(self.game, "common", "decisions", "economy.txt"),
                  "w", encoding="utf-8") as f:
            f.write(VANILLA_DEC)

        self.rail_root = os.path.join(self.workshop, "3252560242")
        self.zy_root = os.path.join(self.workshop, "3668472774")
        for root, body, fname in (
            (self.rail_root, MOD_RAIL_DEC, "main_dec_001.txt"),
            (self.zy_root, MOD_ZY_DEC, "zy_decision.txt"),
        ):
            d = os.path.join(root, "common", "decisions")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, fname), "w", encoding="utf-8") as f:
                f.write(body)

        self._write_descriptor("ugc_3252560242.mod", self.rail_root,
                               "决议化更多铁路和补给中心")
        self._write_descriptor("ugc_3668472774.mod", self.zy_root,
                               "Force AI to leave faction")
        # 一个没有 common/decisions 的 MOD（必须被跳过）
        self.empty_root = os.path.join(self.workshop, "3461785410")
        os.makedirs(self.empty_root, exist_ok=True)
        self._write_descriptor("ugc_3461785410.mod", self.empty_root, "成就mod")
        self._write_dlc_load(["mod/ugc_3252560242.mod",
                              "mod/ugc_3668472774.mod",
                              "mod/ugc_3461785410.mod"])

    def _write_descriptor(self, fname, path, name):
        with open(os.path.join(self.mod_dir, fname), "w", encoding="utf-8") as f:
            f.write('version="1.0.0"\nname="%s"\npath="%s"\nremote_file_id="1"\n'
                    % (name, path.replace("\\", "/")))

    def _write_dlc_load(self, enabled):
        import json
        with open(os.path.join(self.user, "dlc_load.json"), "w", encoding="utf-8") as f:
            json.dump({"enabled_mods": enabled, "disabled_dlcs": []}, f)

    def patch(self):
        import contextlib
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.multiple(
            DM.config,
            game_dir=mock.Mock(return_value=self.game),
            user_dir=mock.Mock(return_value=self.user),
        ))
        stack.enter_context(mock.patch.object(DM, "CACHE", self.cache))
        return stack


class TestBug1ModDecisions(unittest.TestCase):

    def setUp(self):
        self.fx = _Fixture()
        DM._MEM = None

    def tearDown(self):
        DM._MEM = None

    # ------------------------------------------------------------------ #M1
    def test_M1_read_mod_descriptor(self):
        path, name = DM._read_mod_descriptor(
            os.path.join(self.fx.mod_dir, "ugc_3252560242.mod"))
        self.assertEqual(name, "决议化更多铁路和补给中心")
        self.assertTrue(path.replace("\\", "/").endswith("3252560242"))
        # 不存在的描述符 -> (None, None)，不抛
        self.assertEqual(DM._read_mod_descriptor("/no/such/file.mod"), (None, None))

    def test_M1b_descriptor_without_quotes(self):
        p = os.path.join(self.fx.mod_dir, "plain.mod")
        with open(p, "w", encoding="utf-8") as f:
            f.write("name=PlainMod\npath=D:/some/where\n")
        path, name = DM._read_mod_descriptor(p)
        self.assertEqual(name, "PlainMod")
        self.assertEqual(path, "D:/some/where")

    # ------------------------------------------------------------------ #M2
    def test_M2_enabled_mods_from_dlc_load(self):
        with self.fx.patch():
            mods = DM.enabled_mods()
        names = [n for _r, n in mods]
        self.assertIn("决议化更多铁路和补给中心", names)
        self.assertIn("Force AI to leave faction", names)
        self.assertIn("成就mod", names)      # 描述符能解析，只是没有 decisions 目录
        self.assertEqual(len(mods), 3)

    def test_M2b_missing_dlc_load_returns_empty(self):
        os.remove(os.path.join(self.fx.user, "dlc_load.json"))
        with self.fx.patch():
            self.assertEqual(DM.enabled_mods(), [])

    # ------------------------------------------------------------------ #M3
    def test_M3_vfs_order_mod_overrides_vanilla(self):
        # 造一个与 vanilla 同名的决议，验证 MOD 覆盖
        d = os.path.join(self.fx.rail_root, "common", "decisions")
        with open(os.path.join(d, "override.txt"), "w", encoding="utf-8") as f:
            f.write("economy_decisions = {\n\tinfrastructure_building_slot = {\n"
                    "\t\tcost = 999\n\t\tdays_remove = 7\n\t}\n}\n")
        with self.fx.patch():
            data = DM.build(force=True)
        rec = data["decisions"]["infrastructure_building_slot"]
        self.assertEqual(rec["cost_pp"], 999)              # MOD 覆盖
        self.assertEqual(rec["source"], "mod")
        self.assertEqual(rec["mod_name"], "决议化更多铁路和补给中心")

    # ------------------------------------------------------------------ #M4
    def test_M4_mod_decisions_parsed(self):
        with self.fx.patch():
            data = DM.build(force=True)
        decs = data["decisions"]
        self.assertIn("main_dec_001", decs)
        self.assertIn("NR_zhenyin_open", decs)
        self.assertIn("NR_zhenyin_close", decs)
        self.assertIn("NR_zy_choose", decs)
        self.assertIn("NR_zy1", decs)
        for k in ("main_dec_001", "NR_zhenyin_open", "NR_zy1"):
            self.assertEqual(decs[k]["source"], "mod", k)
        # main_dec_001：无 visible/available 块 => 恒可点（与 proto_eval 的 vis+avail 一致）
        self.assertIsNone(decs["main_dec_001"]["visible"])
        self.assertFalse(decs["main_dec_001"]["has_visible"])
        self.assertFalse(decs["main_dec_001"]["has_available"])
        self.assertEqual(decs["main_dec_001"]["category"], "main_decision_categories_001")
        # NR_zhenyin_open：visible 是 NOT { has_country_flag = ... }
        self.assertIn("has_country_flag", decs["NR_zhenyin_open"]["visible"])
        self.assertEqual(decs["NR_zhenyin_open"]["fire_only_once"], False)
        # vanilla 仍标记正确
        self.assertEqual(decs["GER_price_controls_cat"]["source"], "vanilla")
        self.assertIsNone(decs["GER_price_controls_cat"]["mod_name"])

    # ------------------------------------------------------------------ #M5
    def test_M5_targeted_flag(self):
        with self.fx.patch():
            data = DM.build(force=True)
        decs = data["decisions"]
        # NR_zy_choose 带 target_trigger + state_target => 定向
        self.assertTrue(decs["NR_zy_choose"]["targeted"])
        # 同 MOD 的非定向决议必须为 False
        for k in ("NR_zhenyin_open", "NR_zhenyin_close", "NR_zy1"):
            self.assertFalse(decs[k]["targeted"], k)
        self.assertFalse(decs["main_dec_001"]["targeted"])
        self.assertFalse(decs["infrastructure_building_slot"]["targeted"])

    # ------------------------------------------------------------------ #M6
    def test_M6_decision_meta_surfaces_source(self):
        with self.fx.patch():
            DM.build(force=True)
            DM._MEM = None
            from domains.politics import PoliticsMixin

            class _G(PoliticsMixin):
                pass

            g = _G()
            m_mod = g.decision_meta("NR_zy_choose")
            m_van = g.decision_meta("GER_price_controls_cat")
            m_none = g.decision_meta("no_such_decision_xyz")

        self.assertEqual(m_mod["source"], "mod")
        self.assertEqual(m_mod["mod_name"], "Force AI to leave faction")
        self.assertTrue(m_mod["targeted"])
        self.assertEqual(m_mod["meta_source"], "mod:Force AI to leave faction")
        self.assertEqual(m_van["source"], "vanilla")
        self.assertEqual(m_van["meta_source"], "common/decisions")
        self.assertEqual(m_none["meta_source"], "not in script files")

    # ------------------------------------------------------------------ #M7
    def test_M7_include_mods_false_is_vanilla_only(self):
        with self.fx.patch():
            data = DM.build(force=True, include_mods=False)
        self.assertEqual(data["mod_count"], 0)
        self.assertNotIn("main_dec_001", data["decisions"])
        self.assertIn("GER_price_controls_cat", data["decisions"])
        self.assertEqual(data["mods"], [])

    # ------------------------------------------------------------------ #M8
    def test_M8_all_failure_modes_degrade_to_vanilla(self):
        with self.fx.patch():
            # 1) assets 不可导入
            real_import = (__builtins__["__import__"] if isinstance(__builtins__, dict)
                           else __builtins__.__import__)

            def _blocked(name, *a, **kw):
                if name == "assets":
                    raise ImportError("no assets")
                return real_import(name, *a, **kw)

            with mock.patch("builtins.__import__", side_effect=_blocked):
                self.assertEqual(DM.enabled_mods(), [])
                data = DM.build(force=True)
            self.assertEqual(data["mod_count"], 0)
            self.assertIn("GER_price_controls_cat", data["decisions"])

            # 2) active_dlc_mods 抛异常
            import assets as _assets
            with mock.patch.object(_assets, "active_dlc_mods",
                                   side_effect=RuntimeError("boom")):
                self.assertEqual(DM.enabled_mods(), [])

            # 3) 描述符指向不存在的目录
            p = os.path.join(self.fx.mod_dir, "ugc_3252560242.mod")
            with open(p, "w", encoding="utf-8") as f:
                f.write('name="Broken"\npath="D:/definitely/not/here"\n')
            mods = DM.enabled_mods()
            self.assertNotIn("Broken", [n for _r, n in mods])

    # ------------------------------------------------------------------ #M9
    def test_M9_schema_bump_invalidates_old_cache(self):
        """旧 schema=1 缓存不含 MOD 决议，必须失效重建。"""
        import safe_cache
        stale = {"schema": 1, "files": 1, "count": 1,
                 "decisions": {"GER_price_controls_cat": {"key": "GER_price_controls_cat"}}}
        with self.fx.patch():
            with mock.patch.object(safe_cache, "exists", return_value=True), \
                 mock.patch.object(safe_cache, "load", return_value=stale):
                DM._MEM = None
                data = DM.load()
        self.assertEqual(data["schema"], DM.SCHEMA)
        self.assertGreater(DM.SCHEMA, 1)
        self.assertIn("main_dec_001", data["decisions"])

    # ------------------------------------------------------------------ #M10
    def test_M10_mods_summary(self):
        with self.fx.patch():
            DM.build(force=True)
            DM._MEM = None
            s = DM.mods_summary()
        self.assertEqual(s["total"], s["vanilla_count"] + s["mod_count"])
        self.assertGreater(s["mod_count"], 0)
        self.assertEqual(len(s["mods"]), 2)          # 只有 2 个 MOD 有 common/decisions
        by_mod = s["decisions_by_mod"]
        self.assertIn("Force AI to leave faction", by_mod)
        self.assertIn("NR_zy_choose", by_mod["Force AI to leave faction"])
        self.assertIn("决议化更多铁路和补给中心", by_mod)
        # 2026-12-08: 类别容器（main_decision_categories_001 / NR_ZY）不得被算作决议
        self.assertEqual(by_mod["决议化更多铁路和补给中心"], ["main_dec_001"])
        self.assertNotIn("NR_ZY", by_mod["Force AI to leave faction"])

    # ------------------------------------------------------------------ 边界
    def test_categories_dir_is_skipped(self):
        cat = os.path.join(self.fx.rail_root, "common", "decisions", "categories")
        os.makedirs(cat, exist_ok=True)
        with open(os.path.join(cat, "cats.txt"), "w", encoding="utf-8") as f:
            f.write("main_decision_categories_001 = {\n\tpriority = 1000\n"
                    "\tallowed = { tag = root }\n}\n")
        with self.fx.patch():
            data = DM.build(force=True)
        # 类别定义本身不作为决议收录
        self.assertNotIn("main_decision_categories_001", data["decisions"])

    def test_category_container_is_not_a_decision(self):
        """类别容器（只装子决议、自己无顶层 marker）不得被误收成一条决议。

        2026-12-08: 旧实现用 `re.search(marker, body)` 在整段 body 里找标记，于是
        `GER_price_controls_cat = { GER_guns_before_butter = { cost = 30 ... } }`
        这类容器因内部子块带 cost/visible 而被当成决议，凭空污染 decisions_meta，
        进而在 decisions(which="visible") 合并视图里产出假行。
        """
        with self.fx.patch():
            data = DM.build(force=True)
        decs = data["decisions"]
        # 外层容器不得出现
        self.assertNotIn("economy_decisions", decs)
        self.assertNotIn("main_decision_categories_001", decs)
        self.assertNotIn("NR_ZY", decs)
        # 内层真决议必须都在，且 category 指向容器
        self.assertIn("infrastructure_building_slot", decs)
        self.assertEqual(decs["infrastructure_building_slot"]["category"], "economy_decisions")
        self.assertIn("main_dec_001", decs)
        self.assertEqual(decs["main_dec_001"]["category"], "main_decision_categories_001")
        self.assertIn("NR_zhenyin_open", decs)
        self.assertEqual(decs["NR_zhenyin_open"]["category"], "NR_ZY")

    def test_top_level_markers_helper(self):
        """直接验证 _top_level_markers：只看顶层，不看嵌套子块。"""
        body = ("\t\tcost = 30\n"
                "\t\tavailable = { has_stability > 0.2 }\n"
                "\t\tcomplete_effect = { every_state = { set_building_level = { level = 1 } } }\n")
        own = DM._top_level_markers(body)
        self.assertIn("complete_effect", own)
        self.assertIn("available", own)
        # cost 不是 MARKERS；set_building_level / level 在第 3 层，必须不算
        self.assertNotIn("state_target", own)

        container = ("\tGER_guns_before_butter = {\n"
                     "\t\tcost = 30\n"
                     "\t\tvisible = { NOT = { has_country_flag = x } }\n"
                     "\t}\n")
        self.assertEqual(DM._top_level_markers(container), set())

    def test_nested_marker_in_child_does_not_promote_parent(self):
        """父块只有子块里有 target_trigger 时，父块不得被标 targeted。"""
        root = os.path.join(self.fx.game, "common", "decisions", "wrapper.txt")
        with open(root, "w", encoding="utf-8") as f:
            f.write("wrapper_cat = {\n\tinner_dec = {\n"
                    "\t\ttarget_trigger = { FROM { is_capital = yes } }\n"
                    "\t\tstate_target = yes\n"
                    "\t\tcomplete_effect = { clr_state_flag = x }\n\t}\n}\n")
        with self.fx.patch():
            data = DM.build(force=True)
        decs = data["decisions"]
        self.assertNotIn("wrapper_cat", decs)
        self.assertIn("inner_dec", decs)
        self.assertTrue(decs["inner_dec"]["targeted"])

    def test_relative_mod_path_and_mod_change_invalidates_cache(self):
        """相对路径本地 MOD 可解析；切换 enabled_mods 后 load() 自动失效重建。"""
        local_mod = os.path.join(self.fx.user, "mod", "local_rel_mod")
        os.makedirs(os.path.join(local_mod, "common", "decisions"), exist_ok=True)
        with open(os.path.join(local_mod, "common", "decisions", "local.txt"),
                  "w", encoding="utf-8") as f:
            f.write("local_cat = {\n\tlocal_rel_dec = {\n"
                    "\t\tvisible = { " + " ".join("has_tech = tech_%02d" % i for i in range(20)) + " }\n"
                    "\t\tcomplete_effect = { add_political_power = 10 }\n\t}\n}\n")
        self.fx._write_descriptor("local_rel.mod", "mod/local_rel_mod", "LocalRelMod")
        self.fx._write_dlc_load(["mod/ugc_3252560242.mod", "mod/local_rel.mod"])
        with self.fx.patch():
            DM._MEM = None
            data1 = DM.load()
            self.assertIn("local_rel_dec", data1["decisions"])
            rec = data1["decisions"]["local_rel_dec"]
            self.assertTrue(rec["visible"].endswith("..."))
            self.assertIn("tech_19", rec["visible_full"])
            # 停用 local_rel.mod 后，不传 force 也必须自动重建并移除该决议
            self.fx._write_dlc_load(["mod/ugc_3252560242.mod"])
            data2 = DM.load()
            self.assertNotIn("local_rel_dec", data2["decisions"])


if __name__ == "__main__":
    unittest.main()
