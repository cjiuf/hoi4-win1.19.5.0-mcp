# -*- coding: utf-8 -*-
"""Stage1a~Stage3 重构审查发现的 P0~P3 回归单测。"""
from __future__ import annotations

import os
import subprocess
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
for _p in (ROOT, CALLING):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from domains import _ov_sections as ov_sec  # noqa: E402
from legality_sub import state as leg_state  # noqa: E402
from read_scope import read_scoped  # noqa: E402
from tests.fakes import FakeProcess  # noqa: E402


class TestRefactorReviewFixes(unittest.TestCase):
    """锁定双模块单例、启动预注册、orchestrator CLI、_rs_cache 失效与 FakeProcess 重叠写。"""

    def test_autopilot_hooks_and_frontd_share_single_module_instance(self):
        import autopilot
        import autopilot_hooks as h_short
        import calling.autopilot_hooks as h_pkg
        import calling.frontd as fd_pkg
        import frontd as fd_short

        self.assertIs(h_short, h_pkg)
        self.assertIs(h_pkg.get_autopilot_provider(), autopilot)
        self.assertIs(fd_short, fd_pkg)

        sentinel = object()
        orig = fd_short._game_factory[0]
        try:
            fd_pkg.register_game_factory(sentinel)
            self.assertIs(fd_short._game_factory[0], sentinel)
        finally:
            fd_short.register_game_factory(orig)

    def test_mcp_server_import_preloads_autopilot_for_game_facade(self):
        # 独立干净子进程：仅导入 mcp/server.py（不跑 main()），Game.strategy_catalog 必须立即可用
        code = (
            "import sys; sys.path.insert(0, 'mcp'); "
            "import server; "
            "from game import Game; "
            "cat = Game.strategy_catalog(); "
            "assert isinstance(cat, dict) and cat, cat"
        )
        cp = subprocess.run(
            [sys.executable, "-c", code],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(cp.returncode, 0, msg=cp.stdout + "\n" + cp.stderr)

    def test_orchestrator_module_cli_works_and_direct_script_guides_user(self):
        cp_mod = subprocess.run(
            [sys.executable, "-m", "mcp_server.compact.orchestrator", "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(cp_mod.returncode, 0, msg=cp_mod.stdout + "\n" + cp_mod.stderr)
        self.assertIn("--brief-only", cp_mod.stdout)

        cp_direct = subprocess.run(
            [sys.executable, os.path.join("mcp_server", "compact", "orchestrator.py"), "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertNotEqual(cp_direct.returncode, 0)
        self.assertIn("python -m mcp_server.compact.orchestrator", cp_direct.stderr)

    def test_invalidate_unassigned_read_scope_clears_rs_cache(self):
        # 验证 sync_army_summary 在总师数跳变时真正清除 g._rs_cache 中的 unassigned_divisions 缓存
        class _FakeG:
            def __init__(self):
                self.p = object()
                self._rs_cache = {}
                self.calls = 0

            def _rs_tag_key(self, tag=None):
                return str(tag or "GER").upper()

            @read_scoped("unassigned_divisions", key_fn=lambda self, tag=None: (self._rs_tag_key(tag),))
            def unassigned_divisions(self, tag=None):
                self.calls += 1
                # 第 1 次返回 1 个未编师，第 2 次（缓存失效后）返回 2 个
                return list(range(self.calls))

        fg = _FakeG()
        c = types.SimpleNamespace(tag="GER", ptr=0x1000)
        arr_seq = iter([[1, 2, 3], [1, 2, 3, 4]])
        orig_arr = ov_sec._arr
        try:
            ov_sec._arr = lambda _p, _ptr, _off: next(arr_seq)
            summary = ov_sec.sync_army_summary(fg, c)
        finally:
            ov_sec._arr = orig_arr
        self.assertEqual(fg.calls, 2, "总师数变化后必须失效 _rs_cache 并重读 unassigned_divisions")
        self.assertEqual(summary, {"total_divisions": 4, "unassigned_divisions": 2})

    def test_legality_collect_completed_focuses_accepts_dict_rows(self):
        fg = types.SimpleNamespace(
            completed_focuses=lambda: [{"key": "GER_rhineland"}, "GER_four_year_plan", {"key": None}]
        )
        self.assertEqual(
            leg_state._collect_completed_focuses(fg),
            {"GER_rhineland", "GER_four_year_plan"},
        )

    def test_fake_process_default_zero_overlapping_subrange_write(self):
        p = FakeProcess(default_zero=True)
        p.write(0x100, b"\x11" * 16)   # [0x100, 0x110)
        p.write(0x108, b"\x22" * 16)   # [0x108, 0x118)
        p.write(0x108, b"\x33" * 4)    # 子区间落在首段内，必须同步刷新第二段
        self.assertEqual(p.read(0x108, 16), b"\x33" * 4 + b"\x22" * 12)


if __name__ == "__main__":
    unittest.main()
