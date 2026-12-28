# -*- coding: utf-8 -*-
"""1939 第三阶段实测第四节 Bug#3 纯离线零注入回归测试。

Bug#3 —— 事件/国策本地化动态宏未求值与历史事件错渲染：
  * `GER_molotov_ribbentrop_pact` 名称显示原始宏 `[GER.GetMolotovRibbentropName]`
  * `news.22` 显示 `[ALB.GetLeader]屈从于意大利`
  * `germany.22` 显示 `梅梅尔问题 - [FROM.GetNameDef]屈服`
  * `country_capitulated.0`（实为翁格瓦尔条约喀尔巴阡乌克兰投降）渲染成
    「德意志第三帝国已经停止抵抗」—— ROOT 被默认填成玩家 GER

覆盖：
  #3a  `[TAG.GetLeader]` 静态解析 `common/characters/<TAG>.txt`（depth==1 角色块）
  #3b  意识形态匹配 + loc 查名；g=None 时按 1936 开局默认意识形态兜底
  #3c  领导人块被 `#` 注释掉时不得被收录（GER_eva_braun）
  #3d  `country_capitulated.0`：FROM.FROM 不再冒充 ROOT（"德国向德国投降"根因）
  #3e  `lar_operative_event.*`：FROM.FROM 仍是被渗透方（保持旧契约）
  #3f  FROM / FROM.FROM 未解析时降级为"某国"，不留裸占位符也不冒充 ROOT
  #3g  三层作用域 ROOT.FROM.FROM / FROM.FROM.FROM 解析
  #3h  `pending()` 暴露 from_tag / from_from_tag，`open_events` 透传给 loc 渲染
  #3i  `info()` 接受并回显 scope
  #3j  角色文件缺失 / 不可读 -> GetLeader 返回 None（保留占位符，不编造人名）
"""
from __future__ import annotations

import os
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import events_win as EW  # noqa: E402
import config as _CFG  # noqa: E402

# 真实结构：characters = { <CHAR> = { portraits = {...} country_leader = { ideology = X } } }
GER_CHARS = """
characters = {
\tGER_adolf_hitler = {
\t\tname = GER_adolf_hitler
\t\tportraits = { civilian = { large = GFX_portrait_GER_adolf_hitler } }
\t\tcountry_leader = {
\t\t\tideology = nazism
\t\t\ttraits = { GER_der_fuhrer }
\t\t\texpire = "1965.1.1.1"
\t\t\tid = -1
\t\t}
\t}
\tGER_eva_braun = {
\t\tname = GER_eva_braun
\t\tportraits = { civilian = { large = GFX_portrait_GER_eva_braun } }
\t\t#country_leader = {
\t\t#\tideology = nazism
\t\t#}
\t}
\tGER_konrad_adenauer = {
\t\tname = GER_konrad_adenauer
\t\tcountry_leader = {
\t\t\tideology = conservatism
\t\t\texpire = "1965.1.1.1"
\t\t\tid = -1
\t\t}
\t}
}
"""


#: `common/ideologies` 的真实结构：ideologies = { <group> = { types = { <sub> = {} } } }
IDEOLOGIES = """
ideologies = {
\tdemocratic = {
\t\ttypes = {
\t\t\tconservatism = { }
\t\t\tliberalism = { }
\t\t}
\t\tdynamic_faction_names = { "FACTION_NAME_DEMOCRATIC_1" }
\t\tcolor = { 0 0 255 }
\t}
\tcommunism = {
\t\ttypes = {
\t\t\tmarxism = { }
\t\t\tstalinism = { }
\t\t}
\t\tcolor = { 255 0 0 }
\t}
\tfascism = {
\t\ttypes = {
\t\t\tnazism = { }
\t\t\tgen_nazism = { }
\t\t\tfascism_ideology = { }
\t\t}
\t\tcolor = { 150 75 0 }
\t}
\tneutrality = {
\t\ttypes = {
\t\t\tdespotism = { }
\t\t\toligarchism = { }
\t\t}
\t\tcolor = { 124 124 124 }
\t}
}
"""


class TestBug3LocMacros(unittest.TestCase):

    def setUp(self):
        EW._COUNTRY_LEADER_CACHE.clear()

    def tearDown(self):
        EW._COUNTRY_LEADER_CACHE.clear()

    # ------------------------------------------------------------------ #3a
    def test_3a_country_leader_parsed_at_depth_one(self):
        """角色在 depth==1；characters 是 depth==0 包装块，不得被当成角色。"""
        import tempfile
        d = tempfile.mkdtemp(prefix="hoi4_chars_")
        os.makedirs(os.path.join(d, "common", "characters"), exist_ok=True)
        with open(os.path.join(d, "common", "characters", "GER.txt"), "w",
                  encoding="utf-8") as f:
            f.write(GER_CHARS)
        with mock.patch.object(_CFG, "game_dir",
                               mock.Mock(return_value=d)):
            leaders = EW._load_country_leaders("GER")
        self.assertEqual(leaders.get("nazism"), "GER_adolf_hitler")
        self.assertEqual(leaders.get("conservatism"), "GER_konrad_adenauer")
        # 包装块绝不能成为 key
        self.assertNotIn("characters", leaders.values())

    # ------------------------------------------------------------------ #3b
    def test_3b_ideology_match_and_loc_name(self):
        import tempfile
        d = tempfile.mkdtemp(prefix="hoi4_chars_")
        os.makedirs(os.path.join(d, "common", "characters"), exist_ok=True)
        with open(os.path.join(d, "common", "characters", "GER.txt"), "w",
                  encoding="utf-8") as f:
            f.write(GER_CHARS)
        with mock.patch.object(_CFG, "game_dir", mock.Mock(return_value=d)), \
             mock.patch.object(EW, "_lookup_event_loc_fallback",
                               side_effect=lambda k, lg: {"GER_adolf_hitler": "阿道夫·希特勒"
                                                          if lg == "zh" else "Adolf Hitler"}.get(k)):
            # g=None -> 走 1936 开局默认意识形态（GER=nazism）
            self.assertEqual(EW._country_leader_name("GER", "zh", g=None), "阿道夫·希特勒")
            # 显式意识形态优先（legality.ruling_ideology 走活内存，替身里用 politics 兜底）
            import legality as _LEG
            fake_g = types.SimpleNamespace(
                politics=lambda tag=None: {"ruling_ideology": "conservatism"})
            with mock.patch.object(_LEG, "ruling_ideology",
                                   side_effect=lambda g, tag=None: "conservatism"):
                self.assertEqual(EW._country_leader_name("GER", "en", g=fake_g),
                                 "GER_konrad_adenauer")

    # ------------------------------------------------------------------ #3c
    def test_3c_commented_out_leader_is_not_collected(self):
        """GER_eva_braun 的 country_leader 整块被 # 注释，必须不被收录。"""
        import tempfile
        d = tempfile.mkdtemp(prefix="hoi4_chars_")
        os.makedirs(os.path.join(d, "common", "characters"), exist_ok=True)
        with open(os.path.join(d, "common", "characters", "GER.txt"), "w",
                  encoding="utf-8") as f:
            f.write(GER_CHARS)
        with mock.patch.object(_CFG, "game_dir", mock.Mock(return_value=d)):
            leaders = EW._load_country_leaders("GER")
        self.assertNotIn("GER_eva_braun", leaders.values())

    # ------------------------------------------------------------------ #3d
    def test_3d_capitulation_from_from_is_not_root(self):
        """战报根因：country_capitulated.0 的 FROM.FROM 不得冒充 ROOT。"""
        desc = "[Root.GetNameDefCap]日前宣布向[From.From.GetNameDef]全面投降"
        out = EW.resolve_loc_text(desc, lang="zh", g=None, root_tag="GER",
                                  event_id="country_capitulated.0")
        # 旧实现渲染成"德国向德国投降"
        self.assertNotEqual(out.count("德国"), 2, out)
        self.assertIn("德国", out)          # ROOT 仍是本国
        self.assertIn("某国", out)          # FROM.FROM 未解析 -> 语义化占位符
        self.assertNotIn("[", out)

    def test_3d2_capitulation_with_explicit_from_from(self):
        desc = "[Root.GetNameDefCap]日前宣布向[From.From.GetNameDef]全面投降"
        out = EW.resolve_loc_text(desc, lang="zh", g=None, root_tag="GER",
                                  event_id="country_capitulated.0",
                                  from_tag="POL", from_from_tag="HUN")
        self.assertIn("德国", out)
        self.assertIn("匈牙利", out)

    # ------------------------------------------------------------------ #3e
    def test_3e_operative_event_keeps_legacy_from_from_is_root(self):
        """lar_operative_event.* 的 FROM.FROM 仍是被渗透方（ROOT），保持旧契约。"""
        raw = "在[From.From.GetAdjective]土地上活动的海外特工。"
        out = EW.resolve_loc_text(raw, lang="zh", g=None, root_tag="GER",
                                  event_id="lar_operative_event.6")
        self.assertIn("德国", out)
        self.assertNotIn("某国", out)

    # ------------------------------------------------------------------ #3f
    def test_3f_unresolved_from_degrades_semantically(self):
        """FROM 未解析时降级为"某国"，不留裸占位符也不冒充 ROOT。"""
        out = EW.resolve_loc_text("梅梅尔问题 - [FROM.GetNameDef]屈服", lang="zh",
                                  g=None, root_tag="GER", event_id="germany.22",
                                  from_tag=None)
        self.assertIn("某国", out)
        self.assertNotIn("[", out)
        self.assertNotIn("德国", out)

    def test_3f2_explicit_from_tag_is_used(self):
        with mock.patch.object(EW, "_load_full_loc", return_value={"LIT_DEF": "立陶宛", "LIT": "立陶宛"}):
            out = EW.resolve_loc_text("梅梅尔问题 - [FROM.GetNameDef]屈服", lang="zh",
                                      g=None, root_tag="GER", event_id="germany.22",
                                      from_tag="LIT")
        self.assertIn("立陶宛", out)
        self.assertNotIn("[", out)

    # ------------------------------------------------------------------ #3g
    def test_3g_three_level_scope_chains(self):
        for expr, want in (
            ("[ROOT.FROM.FROM.GetNameDef]", "某国"),
            ("[FROM.FROM.FROM.GetNameDef]", "某国"),
            ("[ROOT.GetNameDef]", "德国"),
        ):
            out = EW.resolve_loc_text(expr, lang="zh", g=None, root_tag="GER",
                                      event_id="some_event.1")
            self.assertIn(want, out, "%s -> %s" % (expr, out))

    def test_3g2_three_level_with_explicit_from_from(self):
        out = EW.resolve_loc_text("[ROOT.FROM.FROM.GetNameDef]", lang="zh", g=None,
                                  root_tag="GER", event_id="some_event.1",
                                  from_tag="POL", from_from_tag="HUN")
        self.assertIn("匈牙利", out)

    # ------------------------------------------------------------------ #3h
    def test_3h_pending_diagnostics_and_open_events_scope_passthrough(self):
        """pending() 仅暴露诊断候选且跳过 64 位指针高半字，不盲填 from_tag；显式 scope 仍透传。"""

        class _FakeP:
            base = 0x140000000

            def u64(self, a):
                if a == self.base + EW.GS_HANDLE_RVA:
                    return 0x200000
                if a == 0x200000 + EW.GS_PENDING:
                    return 0x300000
                if a == 0x300000 + 0x10:          # scope ptr
                    return 0x400000
                if a == 0x400000:                  # scope vtable
                    return self.base + EW.SCOPE_VT
                if a == 0x300000 + 0x08:          # event ptr
                    return 0x500000
                if a == 0x400000 + 0x18:          # 64 位堆指针：高 32 位为 0x00000003（不可误认成 HUN）
                    return 0x00000003_12345678
                return 0

            def u32(self, a):
                if a == 0x200000 + EW.GS_PENDING_N:
                    return 1
                if a == 0x300000:
                    return 0
                return 0

            def i32(self, a):
                if a == 0x400000 + 0x08:
                    return 1                       # owner_tid = GER
                if a == 0x400000 + 0x10:
                    return 2                       # 小整数诊断候选 POL
                if a == 0x400000 + 0x1C:
                    return 3                       # 堆指针高 32 位，应被跳过
                return 0

            def read(self, a, n):
                return b"\x00" * n

        class _FakeG:
            p = _FakeP()
            _tags = ["", "GER", "POL", "HUN"]

            def _load_tags(self):
                pass

            def player(self):
                return types.SimpleNamespace(tag_id=1)

            def player_tag(self):
                return "GER"

        g = _FakeG()
        with mock.patch.object(EW, "read_event_obj",
                               return_value={"event_id": "country_capitulated.0"}):
            rows = EW.pending(g)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["owner_tag"], "GER")
        # 仅保留诊断字段，不自动污染 from_tag/from_from_tag，且跳过堆指针高半字 3 (HUN)
        self.assertEqual(rows[0]["scope_tag_candidates"], ["POL"])
        self.assertNotIn("from_tag", rows[0])
        self.assertNotIn("from_from_tag", rows[0])

        # 当行上存在已证实的 from_tag / from_from_tag 时，open_events 必须原样透传给 info()
        rows_with_scope = [dict(rows[0], from_tag="POL", from_from_tag="HUN")]
        captured = {}

        def _fake_info(eid, lang="zh", g=None, tag=None, from_tag=None, from_from_tag=None):
            captured.update(eid=eid, tag=tag, from_tag=from_tag, from_from_tag=from_from_tag)
            return {"ok": True, "title": "t", "desc": "d", "options": [],
                    "kind": "news_event", "major": False}

        with mock.patch.object(EW, "pending", return_value=rows_with_scope), \
             mock.patch.object(EW, "info", side_effect=_fake_info):
            out = EW.open_events(g, with_db=True, lang="zh")
        self.assertTrue(out["ok"])
        self.assertEqual(captured["tag"], "GER")
        self.assertEqual(captured["from_tag"], "POL")
        self.assertEqual(captured["from_from_tag"], "HUN")

    # ------------------------------------------------------------------ #3i
    def test_3i_info_accepts_and_echoes_scope(self):
        fake_db = {"country_capitulated.0": {
            "kind": "news_event", "file": "x", "picture": None, "major": True,
            "hidden": False, "fire_only_once": False,
            "title_zh": "[Root.GetName]已经停止抵抗", "desc_zh": "",
            "title_en": "", "desc_en": "", "title": "country_capitulated.0.t",
            "desc": "country_capitulated.0.t", "options": [],
        }}
        with mock.patch.object(EW, "load_db", return_value=fake_db):
            d = EW.info("country_capitulated.0", lang="zh", g=None, tag="GER",
                        from_tag="POL", from_from_tag="HUN")
        self.assertTrue(d["ok"])
        self.assertEqual(d["scope"], {"root": "GER", "from": "POL", "from_from": "HUN"})
        # scope 必须真的影响渲染：ROOT=GER，FROM.FROM=HUN
        self.assertIn("德国", d["title"])

    def test_3i2_info_without_scope_has_no_scope_key(self):
        fake_db = {"country_capitulated.0": {
            "kind": "news_event", "file": "x", "picture": None, "major": True,
            "hidden": False, "fire_only_once": False,
            "title_zh": "x", "desc_zh": "", "title_en": "", "desc_en": "",
            "title": "t", "desc": "t", "options": [],
        }}
        with mock.patch.object(EW, "load_db", return_value=fake_db):
            d = EW.info("country_capitulated.0", lang="zh", g=None, tag="GER")
        self.assertTrue(d["ok"])
        self.assertNotIn("scope", d)

    # ------------------------------------------------------------------ #3j
    def test_3j_missing_character_file_returns_none(self):
        """角色文件缺失 -> GetLeader 返回 None（保留占位符，不编造人名）。"""
        with mock.patch.object(_CFG, "game_dir",
                               mock.Mock(return_value="/definitely/not/here")):
            EW._COUNTRY_LEADER_CACHE.clear()
            self.assertIsNone(EW._country_leader_name("GER", "zh", g=None))
            # resolve_loc_text 保留裸占位符而不是编造
            out = EW.resolve_loc_text("[ALB.GetLeader]屈从于意大利", lang="zh",
                                      g=None, root_tag="GER", event_id="news.22")
            self.assertIn("GetLeader", out)

    def test_3j2_getleader_not_in_scripted_loc_defs(self):
        """GetLeader 是引擎内置宏，确认它不在 scripted_localisation 里（走专用分支）。"""
        sdefs = EW._load_scripted_loc_defs()
        self.assertNotIn("GetLeader", sdefs)

    # ------------------------------------------------- 2026-12-08 活体实测新增
    def test_3k_ideology_group_expands_to_subtypes(self):
        """活体根因：ruling_ideology 给的是**组**（fascism），characters 给的是
        **子类型**（nazism）。旧实现直接 `leaders.get('fascism')` -> None，
        活体 GetLeader 一律返回 None（离线靠 _DEFAULT_START_IDEOLOGY 恰好命中而全绿）。
        """
        import tempfile
        d = tempfile.mkdtemp(prefix="hoi4_chars_")
        os.makedirs(os.path.join(d, "common", "characters"), exist_ok=True)
        os.makedirs(os.path.join(d, "common", "ideologies"), exist_ok=True)
        with open(os.path.join(d, "common", "characters", "GER.txt"), "w",
                  encoding="utf-8") as f:
            f.write(GER_CHARS)
        with open(os.path.join(d, "common", "ideologies", "00_ideologies.txt"), "w",
                  encoding="utf-8") as f:
            f.write(IDEOLOGIES)
        with mock.patch.object(_CFG, "game_dir", mock.Mock(return_value=d)):
            EW._COUNTRY_LEADER_CACHE.clear()
            EW._IDEOLOGY_TYPES = None
            self.assertIn("nazism", EW._subtypes_of("fascism"))
            self.assertIn("stalinism", EW._subtypes_of("communism"))
            self.assertEqual(EW._subtypes_of("不存在的组"), [])
            # 组名 fascism -> 展开子类型 -> 命中 nazism -> GER_adolf_hitler
            import legality as _LEG
            fake_g = types.SimpleNamespace(
                politics=lambda tag=None: {"ruling_ideology": "fascism"})
            with mock.patch.object(_LEG, "ruling_ideology",
                                   side_effect=lambda g, tag=None: "fascism"), \
                 mock.patch.object(EW, "_lookup_event_loc_fallback",
                                   side_effect=lambda k, lg: {"GER_adolf_hitler": "阿道夫·希特勒"}
                                   .get(k)):
                self.assertEqual(EW._country_leader_name("GER", "zh", g=fake_g),
                                 "阿道夫·希特勒")
        EW._IDEOLOGY_TYPES = None

    def test_3k2_group_name_never_matches_subtype_key_directly(self):
        """护栏：组名本身绝不能直接当 characters 的 ideology key 命中。"""
        import tempfile
        d = tempfile.mkdtemp(prefix="hoi4_chars_")
        os.makedirs(os.path.join(d, "common", "characters"), exist_ok=True)
        with open(os.path.join(d, "common", "characters", "GER.txt"), "w",
                  encoding="utf-8") as f:
            f.write(GER_CHARS)
        with mock.patch.object(_CFG, "game_dir", mock.Mock(return_value=d)):
            EW._COUNTRY_LEADER_CACHE.clear()
            leaders = EW._load_country_leaders("GER")
        self.assertNotIn("fascism", leaders)
        self.assertIn("nazism", leaders)

    def test_3l_unresolved_scope_leader_and_ideology_do_not_impersonate_root(self):
        """活体根因：`[From.From.GetLeader]` / `[From.From.GetRulingIdeology]` 在作用域
        未解析时落到 `sc_tag or root_u`，被静默当成 ROOT 求值 —— country_capitulated.0
        无 scope 时渲染出"阿道夫·希特勒宣称…"，与"某国军队…"自相矛盾。
        """
        for expr, bad in (("[From.From.GetLeader]", "希特勒"),
                          ("[From.From.GetRulingIdeology]", "法西斯")):
            out = EW.resolve_loc_text(expr, lang="zh", g=None, root_tag="GER",
                                      event_id="country_capitulated.0")
            self.assertNotIn(bad, out, "%s -> %s" % (expr, out))
            self.assertNotIn("[", out, "%s -> %s" % (expr, out))

    def test_3l2_resolved_from_from_leader_is_used(self):
        """作用域解析出来时必须用该国的领导人，而不是 ROOT 的。"""
        with mock.patch.dict(EW._COUNTRY_LEADER_CACHE, {"SOV": {"stalinism": "SOV_iosif_stalin"}}), \
             mock.patch.object(EW, "_lookup_event_loc_fallback",
                               side_effect=lambda k, lg: {"SOV_iosif_stalin": "约瑟夫·斯大林"}.get(k)):
            out = EW.resolve_loc_text("[From.From.GetLeader]", lang="zh", g=None,
                                      root_tag="GER", event_id="country_capitulated.0",
                                      from_tag="POL", from_from_tag="SOV")
        self.assertIn("斯大林", out)
        self.assertNotIn("[", out)
        self.assertNotIn("另一位领导人", out)

    def test_3l3_operative_from_from_leader_still_root(self):
        """operative 事件的 FROM.FROM 仍取 ROOT（保留旧契约），不得被新降级误伤。"""
        out = EW.resolve_loc_text("[From.From.GetLeader]", lang="zh", g=None,
                                  root_tag="GER", event_id="lar_operative_event.6")
        self.assertNotIn("另一位领导人", out)

    def test_3m_get_ruling_ideology_is_resolved(self):
        """活体实测：[GER.GetRulingIdeology] 此前完全没实现，渲染出裸占位符。"""
        out = EW.resolve_loc_text("[GER.GetRulingIdeology]", lang="zh", g=None,
                                  root_tag="GER")
        self.assertNotIn("[", out)
        self.assertTrue(out.strip())
        # 专用分支必须存在
        v = EW._eval_scripted_loc("GetRulingIdeology", "GER", "zh", g=None,
                                  root_tag="GER")
        self.assertIsNotNone(v)

    def test_3m2_get_ruling_ideology_reads_live_ideology(self):
        import legality as _LEG
        fake_g = types.SimpleNamespace(
            politics=lambda tag=None: {"ruling_ideology": "communism"})
        with mock.patch.object(_LEG, "ruling_ideology",
                               side_effect=lambda g, tag=None: "communism"):
            v = EW._eval_scripted_loc("GetRulingIdeology", "SOV", "zh", g=fake_g,
                                      root_tag="GER")
        self.assertIsNotNone(v)

    # ------------------------------------------------------------------ 回归护栏
    def test_existing_scripted_loc_still_works(self):
        """GetTheUSSRName / GetMolotovRibbentropName 等既有专用分支不得回归。"""
        for name in ("GetTheUSSRName", "GetMolotovRibbentropName"):
            v = EW._eval_scripted_loc(name, "GER", "zh", g=None, root_tag="GER")
            self.assertIsNotNone(v, name)
            self.assertTrue(str(v).strip(), name)

    def test_dollar_refs_still_expand(self):
        with mock.patch.object(
            EW, "_load_full_loc",
            return_value={"country_capitulated.0.t": "[Root.GetName]已经停止抵抗"},
        ):
            out = EW.resolve_loc_text("$country_capitulated.0.t$", lang="zh", g=None,
                                      root_tag="GER")
        self.assertNotIn("$", out)
        self.assertIn("已经停止抵抗", out)

    def test_3n_shared_character_file_does_not_pollute_country_leaders(self):
        """Warlords_China.txt 里的 SIK_/YUN_ 角色绝不能污染 CHI 领导人表。"""
        import tempfile
        d = tempfile.mkdtemp(prefix="hoi4_chi_")
        cdir = os.path.join(d, "common", "characters")
        os.makedirs(cdir, exist_ok=True)
        with open(os.path.join(cdir, "CHI.txt"), "w", encoding="utf-8") as f:
            f.write("characters = {\n\tCHI_chiang_kaishek = {\n"
                    "\t\tcountry_leader = { ideology = despotism }\n\t}\n}\n")
        with open(os.path.join(cdir, "Warlords_China.txt"), "w", encoding="utf-8") as f:
            f.write("characters = {\n\tSIK_sheng_shicai = {\n"
                    "\t\tcountry_leader = { ideology = stalinism }\n\t}\n"
                    "\tCHI_extra_leader = {\n"
                    "\t\tcountry_leader = { ideology = liberalism }\n\t}\n}\n")
        with mock.patch.object(_CFG, "game_dir", mock.Mock(return_value=d)):
            EW._COUNTRY_LEADER_CACHE.clear()
            leaders = EW._load_country_leaders("CHI")
        self.assertEqual(leaders.get("despotism"), "CHI_chiang_kaishek")
        self.assertEqual(leaders.get("liberalism"), "CHI_extra_leader")
        self.assertNotIn("stalinism", leaders)

    def test_3o_ideology_nested_blocks_and_offline_subtype_fallback(self):
        """嵌套属性块不污染子意识形态表；无 loc 表时 nazism 仍能中文兜底为法西斯。"""
        from events_sub import leaders as _LD
        mod_txt = (
            "ideologies = {\n"
            "\tfascism = {\n"
            "\t\ttypes = {\n"
            "\t\t\tnazism = { can_be_randomly_selected = { always = no } }\n"
            "\t\t}\n"
            "\t}\n"
            "}\n"
        )
        out = {}
        _LD._collect_ideology_groups(mod_txt, out)
        self.assertEqual(out.get("fascism"), ["nazism"])
        with mock.patch.object(EW, "_lookup_event_loc_fallback", return_value=None):
            v = EW._eval_scripted_loc("GetRulingIdeology", "GER", "zh", g=None, root_tag="GER")
        self.assertEqual(v, "法西斯")

    def test_3p_from_from_from_is_not_aliased_to_from_from(self):
        """FROM.FROM.FROM 是三级作用域，不能冒用二级 from_from_tag。"""
        out = EW.resolve_loc_text("[FROM.FROM.FROM.GetNameDef]", lang="zh", g=None,
                                  root_tag="GER", from_tag="POL", from_from_tag="HUN")
        self.assertEqual(out, "某国")


if __name__ == "__main__":
    unittest.main()
