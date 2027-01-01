# -*- coding: utf-8 -*-
"""零 Win32 / 零活进程 / 零 Pickle 跨平台离线纯逻辑测试统一入口。

用法：
    python tests/run_hermetic.py            # 默认开启 HOI4_NO_PICKLE=1 + 隔离临时 HOI4_STATE_DIR
    python tests/run_hermetic.py --with-legacy  # 额外串联全部 research/windows/test_*.py
"""
from __future__ import annotations

import argparse
import glob
import os
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS_DIR = os.path.join(ROOT, "tests")


CROSS_PLATFORM_DIRS = ("abi", "game_model", "autopilot")


def run_unittest_suite(verbosity: int = 2, cross_platform: bool = False) -> unittest.TestResult:
    # 始终剔除 tests/ 目录并置顶仓库根目录 ROOT，防止 tests/game_model 与 tests/autopilot 遮蔽顶层生产包
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != TESTS_DIR]
    if not sys.path or os.path.abspath(sys.path[0]) != ROOT:
        sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != ROOT]
        sys.path.insert(0, ROOT)
    loader = unittest.TestLoader()
    if cross_platform:
        suite = unittest.TestSuite()
        for sub in CROSS_PLATFORM_DIRS:
            suite.addTests(loader.discover(os.path.join(TESTS_DIR, sub), pattern="test_*.py", top_level_dir=ROOT))
    else:
        suite = loader.discover(TESTS_DIR, pattern="test_*.py", top_level_dir=ROOT)
    runner = unittest.TextTestRunner(verbosity=verbosity)
    return runner.run(suite)


def _run_one_legacy_script(script: str, base_env: dict) -> tuple[str, int, str]:
    sub_env = dict(base_env)
    sub_env.setdefault("PYTHONIOENCODING", "utf-8")
    with tempfile.TemporaryDirectory(prefix="hoi4_leg_") as ltd:
        sub_env["HOI4_STATE_DIR"] = ltd
        cp = subprocess.run(
            [sys.executable, script],
            cwd=ROOT,
            env=sub_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    rel = os.path.relpath(script, ROOT)
    tail = (cp.stdout + "\n" + cp.stderr)[-600:] if cp.returncode != 0 else ""
    return rel, cp.returncode, tail


def run_legacy_scripts(env: dict) -> tuple[int, list[tuple[str, int, str]]]:
    from concurrent.futures import ThreadPoolExecutor

    scripts = sorted(glob.glob(os.path.join(ROOT, "research", "windows", "test_*.py")))
    workers = max(1, min(8, os.cpu_count() or 4, len(scripts)))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(lambda s: _run_one_legacy_script(s, env), scripts))
    failures = [(rel, rc, tail) for rel, rc, tail in results if rc != 0]
    return len(scripts), failures


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="运行零依赖纯逻辑离线回归测试")
    ap.add_argument("--with-legacy", action="store_true", help="同时运行 research/windows/test_*.py 全部旧回归脚本")
    ap.add_argument("--cross-platform", action="store_true", help="仅运行跨平台纯逻辑套件（abi/game_model/autopilot），供非 Windows CI 使用")
    ap.add_argument("--no-pickle", action="store_true", help="全局强制 HOI4_NO_PICKLE=1（注意：依赖本地未入库 evdb_win.pkl 的用例将拒载）")
    ap.add_argument("-q", "--quiet", action="store_true", help="精简输出")
    ns = ap.parse_args(argv)

    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="hoi4_hermetic_") as td:
        old_state = os.environ.get("HOI4_STATE_DIR")
        old_no_pkl = os.environ.get("HOI4_NO_PICKLE")
        old_no_live = os.environ.get("HOI4_HERMETIC_NO_LIVE")
        os.environ["HOI4_STATE_DIR"] = td
        os.environ["HOI4_HERMETIC_NO_LIVE"] = "1"
        if ns.no_pickle:
            os.environ["HOI4_NO_PICKLE"] = "1"
        try:
            res = run_unittest_suite(verbosity=1 if ns.quiet else 2, cross_platform=ns.cross_platform)
            ok_unit = res.wasSuccessful()
        finally:
            if old_state is None:
                os.environ.pop("HOI4_STATE_DIR", None)
            else:
                os.environ["HOI4_STATE_DIR"] = old_state
            if old_no_pkl is None:
                os.environ.pop("HOI4_NO_PICKLE", None)
            else:
                os.environ["HOI4_NO_PICKLE"] = old_no_pkl
            if old_no_live is None:
                os.environ.pop("HOI4_HERMETIC_NO_LIVE", None)
            else:
                os.environ["HOI4_HERMETIC_NO_LIVE"] = old_no_live

        legacy_ok = True
        if ns.with_legacy:
            env = dict(os.environ)
            env["HOI4_STATE_DIR"] = td
            env["HOI4_HERMETIC_NO_LIVE"] = "1"
            total_leg, bad_leg = run_legacy_scripts(env)
            legacy_ok = (len(bad_leg) == 0)
            print(f"\n[legacy] PASSED {total_leg - len(bad_leg)}/{total_leg}")
            for rel, rc, tail in bad_leg:
                print(f"  [FAIL] {rel} (rc={rc}):\n{tail}")

    dt = time.monotonic() - t0
    print(f"\n[hermetic] elapsed={dt:.2f}s unit_ok={ok_unit} legacy_ok={legacy_ok}")
    return 0 if (ok_unit and legacy_ok) else 1


if __name__ == "__main__":
    raise SystemExit(main())
