"""单元测试：编制网格归列、团级支援连与原型奖励解析。"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CALLING = str(ROOT / "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)

from pe_sub.projects_rewards import INVALID_REWARD_TOKEN, resolve_option_token_id
from land_sub.templedit_grid import SUBUNIT_GROUP_TOKEN_OFF, SUPPORT_GROUP_TOKEN, place_line_battalions, plan_regimental_support


class _FakeProc:
    def __init__(self, groups):
        self._groups = dict(groups)

    def i32(self, addr):
        base = addr - SUBUNIT_GROUP_TOKEN_OFF
        if base in self._groups:
            return self._groups[base]
        raise KeyError(hex(base))


class TestTempleditGrid(unittest.TestCase):
    def test_artillery_opens_fourth_column_instead_of_mixing_into_infantry(self):
        inf_p, art_p, null_p = 0x100000, 0x200000, 0x900000
        p = _FakeProc({inf_p: 10113, art_p: 29161})
        slots = [
            inf_p, inf_p, inf_p, null_p, null_p,
            inf_p, inf_p, inf_p, null_p, null_p,
            inf_p, inf_p, inf_p,
        ]
        names = [
            "infantry", "infantry", "infantry", "", "",
            "infantry", "infantry", "infantry", "", "",
            "infantry", "infantry", "infantry",
        ]
        expected_prefix = list(names) + ["", ""]
        out_slots, out_names = place_line_battalions(
            p, slots, names, art_p, "artillery_brigade", 3, null_p, (5, 5),
        )
        self.assertEqual(out_names[:15], expected_prefix)
        self.assertEqual(out_names[15:18], ["artillery_brigade"] * 3)
        self.assertEqual(out_slots[15:18], [art_p] * 3)

    def test_same_group_fills_safe_rows_before_locked_rows(self):
        inf_p, null_p = 0x100000, 0x900000
        p = _FakeProc({inf_p: 10113})
        slots = [inf_p, inf_p, null_p, null_p, null_p, inf_p, inf_p, null_p, null_p, null_p]
        names = ["infantry", "infantry", "", "", "", "infantry", "infantry", "", "", ""]
        _, out_names = place_line_battalions(
            p, slots, names, inf_p, "infantry", 2, null_p, (5, 5),
        )
        self.assertEqual(out_names[2], "infantry")
        self.assertEqual(out_names[7], "infantry")
        self.assertEqual(out_names[3], "")
        self.assertEqual(out_names[4], "")

    def test_fallback_without_group_token(self):
        inf_p, null_p = 0x100000, 0x900000
        _, out_names = place_line_battalions(
            None, [inf_p, null_p], ["infantry", ""], inf_p, "infantry", 2, null_p, (5, 5),
        )
        self.assertEqual(out_names, ["infantry", "infantry", "infantry"])

    def test_regimental_support_enforces_capacity_and_group(self):
        fg_p, inf_p = 0x300000, 0x100000
        p = _FakeProc({fg_p: SUPPORT_GROUP_TOKEN, inf_p: 10113})
        arr = {"dims": (5, 1), "ptrs": [], "names": [], "size": 0}
        pool = {"field_guns": fg_p, "infantry": inf_p}

        slots, info = plan_regimental_support(p, arr, {"field_guns": 3}, pool, tag="USA")
        self.assertEqual(slots, [fg_p] * 3)
        self.assertEqual(info["after"], ["field_guns"] * 3)

        bad_slots, bad_err = plan_regimental_support(p, arr, {"field_guns": 6}, pool, tag="USA")
        self.assertIsNone(bad_slots)
        self.assertIn("out of range", bad_err)

        bad_grp, bad_grp_err = plan_regimental_support(p, arr, {"infantry": 1}, pool, tag="USA")
        self.assertIsNone(bad_grp)
        self.assertIn("support group", bad_grp_err)

    def test_regimental_support_replace_when_full(self):
        fg_p, fs_p = 0x300000, 0x310000
        p = _FakeProc({fg_p: SUPPORT_GROUP_TOKEN, fs_p: SUPPORT_GROUP_TOKEN})
        arr = {"dims": (5, 1), "ptrs": [fg_p] * 5, "names": ["field_guns"] * 5, "size": 5}
        slots, info = plan_regimental_support(
            p, arr, {"field_guns": 4, "fire_support": 1}, {"field_guns": fg_p, "fire_support": fs_p}, tag="USA",
        )
        self.assertEqual(slots, [fg_p] * 4 + [fs_p])
        self.assertEqual(info["after"].count("fire_support"), 1)

    def test_resolve_option_token_id(self):
        rws = [{"reward_id": 36179, "option_token_ids": [36180, 36181, 36182]}]
        self.assertEqual(resolve_option_token_id(36179, 36181, 0, rws), 36181)
        self.assertEqual(resolve_option_token_id(36179, None, 1, rws), 36181)
        self.assertEqual(resolve_option_token_id(36179, None, 36182, rws), 36182)
        self.assertIsNone(resolve_option_token_id(36179, INVALID_REWARD_TOKEN, None, rws))
        # 索引未命中奖励定义或越界时必须返回 None，严禁把 0/1 当成 option_token_id 误发
        self.assertIsNone(resolve_option_token_id(36179, None, 0, []))
        self.assertIsNone(resolve_option_token_id(36179, None, 9, rws))
        self.assertIsNone(resolve_option_token_id(99999, None, 0, rws))


if __name__ == "__main__":
    unittest.main()
