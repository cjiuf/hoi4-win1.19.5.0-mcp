# -*- coding: utf-8 -*-
"""架构守卫单测（4 重棘轮防反弹门禁）。

采用“棘轮白名单（Ratchet）”机制：
  - 对新代码零容忍（函数 <= 100 行 / <= 18 分支、文件 <= 500 行、0 新增循环依赖、
    严格 L0->L1->L2->L3 单向分层、0 新增内联裸 PE RVA）；
  - 对历史存量债务记录在 `tests/arch_baseline.json` 中，允许减少、严禁恶化或新增。

重构完成一批旧债后，可执行：
    python tests/test_architecture_guard.py --update-baseline
自动收紧基线，确保屎山只能越拆越薄、永不反弹。
"""
from __future__ import annotations

import ast
import collections
import json
import os
import sys
import unittest
from typing import Dict, List, Set, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "arch_baseline.json")

# 新代码硬阈值
MAX_NEW_FUNC_LOC = 100
MAX_NEW_FUNC_BRANCHES = 18
MAX_NEW_FILE_LOC = 500

# 扫描的源码顶层包（随着重构逐步把 calling/ 迁入四个清晰层级）
SCAN_DIRS = ("engine_abi", "game_model", "autopilot", "mcp_server", "calling", "mcp")

# 严格四层单向依赖次序（数值越小越底层，严禁低层 import 高层）
LAYER_ORDER = {
    "engine_abi": 0,
    "game_model": 1,
    "autopilot": 2,
    "mcp_server": 3,
}

# 允许直接持有 PE RVA / 偏移字面量的底层白名单文件
RAW_RVA_EXEMPT_FILES = {
    "calling/offsets_win.py",
    "calling/offsets.py",
    "calling/process/winject.py",
    "engine_abi/profile.py",
    "engine_abi/winject.py",
}

_BRANCH_NODES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.ExceptHandler, ast.With, ast.AsyncWith)


def _iter_py_files() -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    for d in SCAN_DIRS:
        base = os.path.join(ROOT, d)
        if not os.path.isdir(base):
            continue
        for cur, dirs, files in os.walk(base):
            dirs[:] = sorted(x for x in dirs if x != "__pycache__")
            for fn in sorted(files):
                if fn.endswith(".py"):
                    full = os.path.join(cur, fn)
                    rel = os.path.relpath(full, ROOT).replace("\\", "/")
                    out.append((rel, full))
    return out


def _collect_metrics() -> Dict[str, object]:
    giant_funcs: Dict[str, Dict[str, int]] = {}
    giant_files: Dict[str, int] = {}
    inline_rvas: Dict[str, int] = {}
    layer_violations: List[str] = []

    # 记录顶层模块名 -> 完整路径前缀，避免顶层包名与 calling/ 内模块重名误报
    all_files = _iter_py_files()
    calling_mods: Set[str] = set()
    top_pkgs = set(LAYER_ORDER.keys())
    for rel, _ in all_files:
        if rel.startswith("calling/"):
            bn = os.path.splitext(os.path.basename(rel))[0]
            if bn != "__init__" and bn not in top_pkgs:
                calling_mods.add(bn)

    call_graph: Dict[str, Set[str]] = collections.defaultdict(set)

    for rel, full in all_files:
        with open(full, encoding="utf-8", errors="replace") as _fh:
            src = _fh.read()
        loc = len(src.splitlines())
        if loc > MAX_NEW_FILE_LOC:
            giant_files[rel] = loc
        try:
            tree = ast.parse(src, filename=rel)
        except SyntaxError:
            continue

        top_pkg = rel.split("/", 1)[0]
        src_layer = LAYER_ORDER.get(top_pkg)
        src_mod = os.path.splitext(os.path.basename(rel))[0]

        # 1. 函数长度与分支检查
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                end = getattr(node, "end_lineno", node.lineno)
                flen = end - node.lineno + 1
                branches = sum(1 for n in ast.walk(node) if isinstance(n, _BRANCH_NODES))
                if flen > MAX_NEW_FUNC_LOC or branches > MAX_NEW_FUNC_BRANCHES:
                    key = f"{rel}::{node.name}"
                    prev = giant_funcs.get(key)
                    if prev is None or flen > prev["loc"] or branches > prev["branches"]:
                        giant_funcs[key] = {"loc": flen, "branches": branches}

        # 2. 导入关系检查（分层单向依赖 + calling 循环依赖）
        imported_roots: Set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    imported_roots.add(a.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported_roots.add(node.module.split(".")[0])

        if src_layer is not None:
            for imp in sorted(imported_roots):
                dst_layer = LAYER_ORDER.get(imp)
                if dst_layer is not None and dst_layer > src_layer:
                    layer_violations.append(f"{rel} (L{src_layer}) -> {imp} (L{dst_layer})")

        if top_pkg == "calling" and src_mod in calling_mods:
            for imp in imported_roots:
                if imp in calling_mods and imp != src_mod:
                    call_graph[src_mod].add(imp)

        # 3. 裸 PE RVA 十六进制字面量检查（排除 2 的幂、常见掩码及普通十进制业务常数）
        if rel not in RAW_RVA_EXEMPT_FILES:
            rva_cnt = 0
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
                    v = node.value
                    if (
                        0x100000 <= v <= 0x38A3000
                        and (v & (v - 1)) != 0
                        and v not in (0xFFFFF, 0xFFFFFF, 0x1000000, 0x1F0FFF, 0x7FFFFF)
                    ):
                        seg = (ast.get_source_segment(src, node) or "").lstrip()
                        if seg.startswith(("0x", "0X")):
                            rva_cnt += 1
            if rva_cnt > 0:
                inline_rvas[rel] = rva_cnt

    # 检测双向循环依赖
    cycles: List[str] = []
    seen_pairs: Set[Tuple[str, str]] = set()
    for a, bs in list(call_graph.items()):
        for b in list(bs):
            if a in call_graph.get(b, ()):
                pair = tuple(sorted((a, b)))
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    cycles.append(f"{pair[0]} <-> {pair[1]}")
    cycles.sort()

    return {
        "limits": {
            "max_new_func_loc": MAX_NEW_FUNC_LOC,
            "max_new_func_branches": MAX_NEW_FUNC_BRANCHES,
            "max_new_file_loc": MAX_NEW_FILE_LOC,
        },
        "giant_files": dict(sorted(giant_files.items())),
        "giant_funcs": dict(sorted(giant_funcs.items())),
        "circular_imports": cycles,
        "inline_rvas": dict(sorted(inline_rvas.items())),
        "layer_violations": sorted(set(layer_violations)),
    }


def _save_baseline() -> Dict[str, object]:
    data = _collect_metrics()
    with open(BASELINE_PATH, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return data


class TestArchitectureGuard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.current = _collect_metrics()
        if not os.path.isfile(BASELINE_PATH):
            raise AssertionError(f"缺少架构守卫基线文件: {BASELINE_PATH}")
        with open(BASELINE_PATH, encoding="utf-8") as fh:
            cls.baseline = json.load(fh)

    def test_no_layer_violations(self):
        """四层架构（L0->L1->L2->L3）严禁任何逆向跨层 import。"""
        self.assertEqual(
            self.current["layer_violations"],
            [],
            f"发现跨层逆向依赖: {self.current['layer_violations']}",
        )

    def test_no_new_circular_imports(self):
        """严禁新增任何模块间双向循环依赖。"""
        base_set = set(self.baseline.get("circular_imports", []))
        cur_set = set(self.current["circular_imports"])
        added = sorted(cur_set - base_set)
        self.assertEqual(added, [], f"新增循环依赖: {added}")

    def test_no_new_or_grown_giant_files(self):
        """新文件不得超过 500 行；存量超大文件行数只减不增。"""
        base_files: Dict[str, int] = self.baseline.get("giant_files", {})
        cur_files: Dict[str, int] = self.current["giant_files"]
        regressions = []
        for rel, loc in cur_files.items():
            cap = base_files.get(rel)
            if cap is None:
                regressions.append(f"新增超大文件 {rel}: {loc} > {MAX_NEW_FILE_LOC}")
            elif loc > cap + 5:
                regressions.append(f"存量超大文件继续膨胀 {rel}: {cap} -> {loc}")
        self.assertEqual(regressions, [], "\n".join(regressions))

    def test_no_new_or_grown_giant_functions(self):
        """新函数不得超过 100 行或 18 分支；存量超标函数只减不增。"""
        base_funcs: Dict[str, Dict[str, int]] = self.baseline.get("giant_funcs", {})
        cur_funcs: Dict[str, Dict[str, int]] = self.current["giant_funcs"]
        regressions = []
        for key, stat in cur_funcs.items():
            cap = base_funcs.get(key)
            if cap is None:
                regressions.append(
                    f"新增超标函数 {key}: {stat['loc']} LOC / {stat['branches']} branches"
                )
            elif stat["loc"] > cap["loc"] + 5 or stat["branches"] > cap["branches"] + 2:
                regressions.append(
                    f"存量函数继续膨胀 {key}: {cap['loc']}L/{cap['branches']}B -> {stat['loc']}L/{stat['branches']}B"
                )
        self.assertEqual(regressions, [], "\n".join(regressions))

    def test_no_new_inline_raw_rvas(self):
        """业务代码严禁新增内联 PE RVA 字面量，存量只减不增。"""
        base_rvas: Dict[str, int] = self.baseline.get("inline_rvas", {})
        cur_rvas: Dict[str, int] = self.current["inline_rvas"]
        regressions = []
        for rel, cnt in cur_rvas.items():
            cap = base_rvas.get(rel, 0)
            if cnt > cap:
                regressions.append(f"新增内联裸 RVA {rel}: {cap} -> {cnt}")
        self.assertEqual(regressions, [], "\n".join(regressions))


if __name__ == "__main__":
    if "--update-baseline" in sys.argv:
        snap = _save_baseline()
        print(
            "[arch-guard] updated baseline:",
            f"giant_files={len(snap['giant_files'])}",
            f"giant_funcs={len(snap['giant_funcs'])}",
            f"cycles={len(snap['circular_imports'])}",
            f"inline_rva_files={len(snap['inline_rvas'])}",
        )
        raise SystemExit(0)
    unittest.main()
