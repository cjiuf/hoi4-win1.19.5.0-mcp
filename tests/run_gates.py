# -*- coding: utf-8 -*-
"""SiliconOKW / IronCouncil 统一离线验收门禁入口。

一行串联全仓全部提交前验收项，消除多条手工命令遗漏风险：
  1. 架构棘轮守卫（tests/test_architecture_guard.py）
  2. 偏移单一真源校验（research/windows/test_offsets_single_source.py）
  3. 跨版本 ABI 与 Profile v2 校验（tests/abi/test_engine_abi.py）
  4. Full / Compact MCP 工具契约校验（tests/test_mcp_schema_contract.py）
  5. 全量离线回归套件（tests/run_hermetic.py --with-legacy -q）
  可选：--with-pyflakes（L0-L4 核心包零 pyflakes 警告）
  可选：--with-rust（native/{hoi4_bridge,hoi4_fastmem,hoi4_recalc} 全部 cargo test）
  可选：--all（一次性运行以上全部项）

用法：
    python tests/run_gates.py
    python tests/run_gates.py --all
    python tests/run_gates.py --with-rust --no-legacy
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from typing import List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PYFLAKES_TARGETS = ("engine_abi", "game_model", "autopilot", "arena", "mcp_server", "mcp")
RUST_MANIFESTS = (
    ("rust:hoi4_bridge", "native/hoi4_bridge/Cargo.toml"),
    ("rust:hoi4_fastmem", "native/hoi4_fastmem/Cargo.toml"),
    ("rust:hoi4_recalc", "native/hoi4_recalc/Cargo.toml"),
)


def _find_cargo() -> Optional[str]:
    """定位本机 cargo 可执行文件（优先 PATH，其次 ~/.cargo/bin）。"""
    found = shutil.which("cargo")
    if found:
        return found
    home = os.path.expanduser("~")
    exe_name = "cargo.exe" if os.name == "nt" else "cargo"
    cand = os.path.join(home, ".cargo", "bin", exe_name)
    return cand if os.path.isfile(cand) else None


def _build_steps(ns: argparse.Namespace) -> Tuple[List[Tuple[str, List[str], dict]], Optional[str]]:
    """按 CLI 参数组装待执行门禁步骤列表。"""
    py = sys.executable
    base_env = dict(os.environ)
    base_env.setdefault("PYTHONIOENCODING", "utf-8")

    steps: List[Tuple[str, List[str], dict]] = []
    if ns.with_pyflakes or ns.all:
        steps.append(("pyflakes", [py, "-m", "pyflakes", *PYFLAKES_TARGETS], base_env))

    steps.extend([
        ("arch-guard", [py, "tests/test_architecture_guard.py"], base_env),
        ("offsets-ssot", [py, "research/windows/test_offsets_single_source.py"], base_env),
        ("engine-abi", [py, "tests/abi/test_engine_abi.py"], base_env),
        ("mcp-contract", [py, "tests/test_mcp_schema_contract.py"], base_env),
    ])

    hermetic_cmd = [py, "tests/run_hermetic.py", "-q"]
    if ns.cross_platform:
        hermetic_cmd.append("--cross-platform")
    if not ns.no_legacy:
        hermetic_cmd.append("--with-legacy")
    steps.append(("hermetic", hermetic_cmd, base_env))

    if ns.with_rust or ns.all:
        cargo = _find_cargo()
        if not cargo:
            return steps, "未找到 cargo 可执行文件（请确认已安装 Rust 或将 ~/.cargo/bin 加入 PATH）"
        rust_env = dict(base_env)
        cargo_dir = os.path.dirname(cargo)
        rust_env["PATH"] = cargo_dir + os.pathsep + rust_env.get("PATH", "")
        for label, manifest in RUST_MANIFESTS:
            steps.append((label, [cargo, "test", "--manifest-path", manifest], rust_env))

    return steps, None


def _run_step(name: str, cmd: List[str], env: dict, verbose: bool) -> Tuple[bool, float]:
    """执行单个门禁步骤，失败时原样回显诊断输出。"""
    t0 = time.monotonic()
    print(f"[gate] ==> {name}: {' '.join(cmd)}", flush=True)
    if verbose:
        cp = subprocess.run(cmd, cwd=ROOT, env=env)
        return cp.returncode == 0, time.monotonic() - t0

    cp = subprocess.run(
        cmd,
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    dt = time.monotonic() - t0
    if cp.returncode != 0:
        print(f"[gate] FAIL {name} (rc={cp.returncode}, {dt:.2f}s)", flush=True)
        if cp.stdout:
            print(cp.stdout[-2000:], flush=True)
        if cp.stderr:
            print(cp.stderr[-2000:], flush=True)
        return False, dt
    print(f"[gate] PASS {name} ({dt:.2f}s)", flush=True)
    return True, dt


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="SiliconOKW 统一提交前离线验收门禁")
    ap.add_argument("--all", action="store_true", help="运行全部检查（Python 门禁 + pyflakes + Rust cargo test）")
    ap.add_argument("--with-pyflakes", action="store_true", help="额外检查 L0-L4 核心包 pyflakes 零警告")
    ap.add_argument("--with-rust", action="store_true", help="额外运行全部 3 个 Rust crate 的 cargo test")
    ap.add_argument("--no-legacy", action="store_true", help="跳过 research/windows/test_*.py 旧回归脚本")
    ap.add_argument("--cross-platform", action="store_true", help="仅运行跨平台纯逻辑套件（供非 Windows CI 验证零导入硬锁与 L0-L3 契约）")
    ap.add_argument("--fail-fast", action="store_true", help="任一步骤失败后立即中止")
    ap.add_argument("-v", "--verbose", action="store_true", help="实时透传子命令完整输出")
    ns = ap.parse_args(argv)

    steps, err = _build_steps(ns)
    if err:
        print(f"[gate] ERROR: {err}", file=sys.stderr)
        return 2

    t_total = time.monotonic()
    results: List[Tuple[str, bool, float]] = []
    for name, cmd, env in steps:
        ok, dt = _run_step(name, cmd, env, ns.verbose)
        results.append((name, ok, dt))
        if not ok and ns.fail_fast:
            break

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    elapsed = time.monotonic() - t_total
    print(f"\n[gate] SUMMARY: {passed}/{total} passed in {elapsed:.2f}s")
    for name, ok, dt in results:
        tag = "PASS" if ok else "FAIL"
        print(f"  - [{tag}] {name:20s} ({dt:.2f}s)")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
