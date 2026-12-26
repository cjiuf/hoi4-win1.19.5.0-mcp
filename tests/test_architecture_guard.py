# -*- coding: utf-8 -*-
"""架构守卫单测（7 重棘轮防反弹门禁）。

采用“棘轮白名单（Ratchet）”机制：
  - 对新代码零容忍（函数 <= 100 行 / <= 18 分支、文件 <= 500 行、0 新增循环依赖、
    严格 L0->L4 单向分层、0 新增内联裸 PE RVA、0 新增 sys.path.insert/append、
    0 新增静默吞异常的宽泛 except: pass）；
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
from typing import Dict, List, Optional, Set, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "arch_baseline.json")

# 新代码硬阈值
MAX_NEW_FUNC_LOC = 100
MAX_NEW_FUNC_BRANCHES = 18
MAX_NEW_FILE_LOC = 500

# 扫描的源码顶层包（随着重构逐步把 calling/ 迁入四个清晰层级）
SCAN_DIRS = ("engine_abi", "game_model", "autopilot", "mcp_server", "arena", "calling", "mcp")

# 分层次序（数值越小越底层，严禁低层 import 高层）
LAYER_ORDER = {
    "engine_abi": 0,
    "calling": 1,
    "game_model": 1,
    "autopilot": 2,
    "mcp_server": 3,
    "arena": 3,
    "mcp": 4,
}

# mcp/ 属历史协议入口壳：允许向 L3 mcp_server/ 薄壳转发，禁止直连 L2 autopilot/ 内部实现
MCP_FORBIDDEN_TARGETS = frozenset({"autopilot"})

# calling/ 内部三子层划分（防止历史冻结区内部 L0/L1/L2 继续混装）：
#   C-L0: 底层进程内存、偏移、注入、命令通道、RTTI/对象索引与通用工具（零反向依赖 C-L1/C-L2）
#   C-L1: 游戏领域对象读写、静态元数据、规则校验（legality）与 PE 领域只读/命令封装（默认归此层）
#   C-L2: 高层参谋规划、微操编排、前线守护、自动管家与战略剧本（严禁被 C-L0 / C-L1 反向新增引用）
CALLING_SUBLAYER_L0 = frozenset({
    "process", "cmdwin", "cmdwin_sub", "win_pipeline", "offsets", "offsets_win",
    "profile", "rtti_win", "mem", "fastmem", "safe_cache", "session_state",
    "read_scope", "diag", "config", "xlock", "pdx_parser", "fieldmap",
    "pecmd", "commands", "explore", "probe", "objindex", "windowstate",
    "call", "verify", "assets", "autopilot_hooks",
})
CALLING_SUBLAYER_L0_EXACT = frozenset({
    "calling.runtime_sub",
    "calling.runtime_sub.objindex_scan",
    "calling.runtime_sub.objindex_cache",
})
CALLING_SUBLAYER_L2 = frozenset({
    "housekeep", "housekeep_sub", "macros", "macros_sub", "movemicro", "micro",
    "frontd", "front_topology", "front_topology_sub", "paradrop_sm", "paradrop_sub",
    "staff_army", "staff_focus", "staff_industry", "staff_supply",
    "focusplan", "playbooks", "milestones", "predicates",
})
CALLING_SUBLAYER_L2_EXACT = frozenset({
    "calling.staff_sub.supply_static",
    "calling.staff_sub.supply_plan",
    "calling.staff_sub.playbooks_data",
})


def _calling_sublayer(module: str) -> Optional[int]:
    """返回 `calling.*` 模块的内部子层编号（0/1/2）；非 calling 模块返回 None。"""
    if not module.startswith("calling."):
        return None
    if module in CALLING_SUBLAYER_L0_EXACT:
        return 0
    if module in CALLING_SUBLAYER_L2_EXACT:
        return 2
    parts = module.split(".")
    head = parts[1] if len(parts) > 1 else ""
    if head in CALLING_SUBLAYER_L0:
        return 0
    if head in CALLING_SUBLAYER_L2:
        return 2
    return 1

# 允许直接持有 PE RVA / 偏移字面量的底层白名单文件
RAW_RVA_EXEMPT_FILES = {
    "calling/offsets_win.py",
    "calling/offsets.py",
    "calling/process/winject.py",
}

_BRANCH_NODES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.ExceptHandler, ast.With, ast.AsyncWith)
_BROAD_EXCEPTIONS = frozenset({"Exception", "BaseException"})


def _module_name(rel: str) -> str:
    """仓库相对路径 -> 规范模块名（`pkg/__init__.py` 记为 `pkg`）。"""
    name = rel[:-3].replace("/", ".")
    return name[: -len(".__init__")] if name.endswith(".__init__") else name


def _resolve_import(name: str, known: Set[str]) -> Optional[str]:
    """把绝对导入名解析到扫描包内的规范模块名（calling/、mcp/ 同时是 sys.path 根）。"""
    for candidate in (name, "calling." + name, "mcp." + name):
        if candidate in known:
            return candidate
    return None


def _tarjan_scc(graph: Dict[str, Set[str]]) -> List[List[str]]:
    """迭代版 Tarjan 强连通分量（只返回节点数 >= 2 的环，按字典序稳定输出）。"""
    nodes = sorted(set(graph) | {dst for dsts in graph.values() for dst in dsts})
    indices: Dict[str, int] = {}
    lowlinks: Dict[str, int] = {}
    stack: List[str] = []
    on_stack: Set[str] = set()
    comps: List[List[str]] = []
    next_index = 0
    for root in nodes:
        if root in indices:
            continue
        indices[root] = lowlinks[root] = next_index
        next_index += 1
        stack.append(root)
        on_stack.add(root)
        work: List[Tuple[str, int, List[str]]] = [
            (root, 0, sorted(graph.get(root, ())))
        ]
        while work:
            node, pos, targets = work[-1]
            if pos < len(targets):
                child = targets[pos]
                work[-1] = (node, pos + 1, targets)
                if child not in indices:
                    indices[child] = lowlinks[child] = next_index
                    next_index += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, 0, sorted(graph.get(child, ()))))
                elif child in on_stack:
                    lowlinks[node] = min(lowlinks[node], indices[child])
                continue
            work.pop()
            if lowlinks[node] == indices[node]:
                comp: List[str] = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    comp.append(member)
                    if member == node:
                        break
                if len(comp) > 1:
                    comps.append(sorted(comp))
            if work:
                parent = work[-1][0]
                lowlinks[parent] = min(lowlinks[parent], lowlinks[node])
    return sorted(comps)


def _resolve_relative_import(
    rel: str,
    module: str,
    level: int,
    mod_name: Optional[str],
    names: List[ast.alias],
    known: Set[str],
) -> Set[str]:
    """解析相对导入（`from . import x` / `from ..pkg import y`）到扫描包内规范模块名。"""
    base_parts = module.split(".") if rel.endswith("/__init__.py") else module.split(".")[:-1]
    up = level - 1
    if up > len(base_parts):
        return set()
    prefix = base_parts[: len(base_parts) - up]
    hits: Set[str] = set()
    if mod_name:
        base_mod = ".".join(prefix + mod_name.split("."))
        if base_mod in known and base_mod != module:
            hits.add(base_mod)
        for alias in names:
            sub = f"{base_mod}.{alias.name}"
            if sub in known and sub != module:
                hits.add(sub)
    else:
        for alias in names:
            cand = ".".join(prefix + [alias.name])
            if cand in known and cand != module:
                hits.add(cand)
    return hits


def _is_sys_path_mutation(func: ast.AST, sys_aliases: Set[str]) -> bool:
    return (
        isinstance(func, ast.Attribute)
        and func.attr in ("insert", "append")
        and isinstance(func.value, ast.Attribute)
        and func.value.attr == "path"
        and isinstance(func.value.value, ast.Name)
        and func.value.value.id in sys_aliases
    )


def _is_broad_exception(expr: Optional[ast.AST]) -> bool:
    if expr is None:
        return True
    if isinstance(expr, ast.Name):
        return expr.id in _BROAD_EXCEPTIONS
    if isinstance(expr, ast.Tuple):
        return any(
            isinstance(elt, ast.Name) and elt.id in _BROAD_EXCEPTIONS
            for elt in expr.elts
        )
    return False


def _is_silent_broad_except(handler: ast.ExceptHandler) -> bool:
    """匹配裸 except / except Exception / BaseException 且函数体只有 pass。"""
    return (
        _is_broad_exception(handler.type)
        and len(handler.body) == 1
        and isinstance(handler.body[0], ast.Pass)
    )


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
    calling_sublayer_violations: List[str] = []
    sys_path_mutations: Dict[str, int] = {}
    silent_except_passes: Dict[str, int] = {}

    all_files = _iter_py_files()
    known_modules = {_module_name(rel) for rel, _ in all_files}
    import_graph: Dict[str, Set[str]] = collections.defaultdict(set)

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
        module = _module_name(rel)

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

        # 2. 完整导入图（绝对导入 + calling/mcp 裸模块别名 + 子包相对导入）
        sys_aliases: Set[str] = set()
        imported_modules: Set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name == "sys":
                        sys_aliases.add(a.asname or "sys")
                    target = _resolve_import(a.name, known_modules)
                    if target is not None and target != module:
                        imported_modules.add(target)
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    target = _resolve_import(node.module, known_modules)
                    if target is not None and target != module:
                        imported_modules.add(target)
                    for a in node.names:
                        sub = _resolve_import(f"{node.module}.{a.name}", known_modules)
                        if sub is not None and sub != module:
                            imported_modules.add(sub)
                elif node.level > 0:
                    imported_modules.update(
                        _resolve_relative_import(rel, module, node.level, node.module, node.names, known_modules)
                    )

        if src_layer is not None:
            dst_roots = {target.split(".", 1)[0] for target in imported_modules}
            for dst_root in sorted(dst_roots):
                dst_layer = LAYER_ORDER.get(dst_root)
                if dst_layer is None:
                    continue
                if dst_layer > src_layer:
                    layer_violations.append(f"{rel} (L{src_layer}) -> {dst_root} (L{dst_layer})")
                elif top_pkg == "mcp" and dst_root in MCP_FORBIDDEN_TARGETS:
                    layer_violations.append(
                        f"{rel} (协议入口壳 mcp) -> {dst_root} (L{dst_layer})"
                    )
        if top_pkg == "calling":
            src_sub = _calling_sublayer(module)
            if src_sub is not None:
                for dst in sorted(imported_modules):
                    dst_sub = _calling_sublayer(dst)
                    if dst_sub is not None and dst_sub > src_sub:
                        calling_sublayer_violations.append(
                            f"{rel} (C-L{src_sub}) -> {dst} (C-L{dst_sub})"
                        )
        import_graph[module].update(imported_modules)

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

        # 4. sys.path.insert/append 与静默宽泛 except: pass（均按文件计数，存量只减不增）
        sys_mut_cnt = 0
        silent_except_cnt = 0
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _is_sys_path_mutation(node.func, sys_aliases):
                sys_mut_cnt += 1
            elif isinstance(node, ast.ExceptHandler) and _is_silent_broad_except(node):
                silent_except_cnt += 1
        if sys_mut_cnt:
            sys_path_mutations[rel] = sys_mut_cnt
        if silent_except_cnt:
            silent_except_passes[rel] = silent_except_cnt

    cycles = _tarjan_scc(import_graph)
    calling_root_py = [rel for rel, _ in all_files if rel.startswith("calling/") and rel.count("/") == 1]
    calling_root_priv = [rel for rel in calling_root_py if os.path.basename(rel).startswith("_") and rel != "calling/__init__.py"]

    return {
        "limits": {
            "max_new_func_loc": MAX_NEW_FUNC_LOC,
            "max_new_func_branches": MAX_NEW_FUNC_BRANCHES,
            "max_new_file_loc": MAX_NEW_FILE_LOC,
        },
        "calling_root_layout": {
            "py_files": len(calling_root_py),
            "private_py_files": len(calling_root_priv),
        },
        "giant_files": dict(sorted(giant_files.items())),
        "giant_funcs": dict(sorted(giant_funcs.items())),
        "circular_imports": cycles,
        "inline_rvas": dict(sorted(inline_rvas.items())),
        "layer_violations": sorted(set(layer_violations)),
        "calling_sublayer_violations": sorted(set(calling_sublayer_violations)),
        "sys_path_mutations": dict(sorted(sys_path_mutations.items())),
        "silent_except_passes": dict(sorted(silent_except_passes.items())),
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

    def test_no_new_layer_violations(self):
        """L0->L4 分层只减不增：存量逆向跨层 import 锁基线，新增即失败。"""
        base_violations = set(self.baseline.get("layer_violations", []))
        cur_violations = set(self.current["layer_violations"])
        added = sorted(cur_violations - base_violations)
        self.assertEqual(added, [], f"新增跨层逆向依赖: {added}")

    def test_no_new_calling_sublayer_violations(self):
        """calling/ 内部 C-L0 -> C-L1 -> C-L2 单向分层：存量锁基线，严禁新增低层反向引用高层。"""
        base_sub = set(self.baseline.get("calling_sublayer_violations", []))
        cur_sub = set(self.current["calling_sublayer_violations"])
        added = sorted(cur_sub - base_sub)
        self.assertEqual(added, [], f"calling/ 内部新增逆向跨子层依赖: {added}")

    def test_no_new_circular_imports(self):
        """Tarjan SCC：每个现存环只能拆分/缩小，严禁新增节点或合并扩大。"""
        base_comps = [set(comp) for comp in self.baseline.get("circular_imports", [])]
        base_nodes = set().union(*base_comps) if base_comps else set()
        bad = []
        for comp in self.current["circular_imports"]:
            comp_set = set(comp)
            if any(comp_set <= base for base in base_comps):
                continue
            extra = sorted(comp_set - base_nodes)
            if extra:
                bad.append(f"{sorted(comp_set)}（新增节点: {extra}）")
            else:
                bad.append(f"{sorted(comp_set)}（跨越/合并存量环）")
        self.assertEqual(bad, [], "循环依赖反弹:\n" + "\n".join(bad))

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

    def test_no_new_sys_path_mutations(self):
        """业务代码严禁新增 sys.path.insert/append（含 import sys as X 的别名写法）。"""
        base_counts: Dict[str, int] = self.baseline.get(
            "sys_path_mutations", self.baseline.get("sys_path_inserts", {})
        )
        cur_counts: Dict[str, int] = self.current["sys_path_mutations"]
        regressions = []
        for rel, cnt in cur_counts.items():
            cap = base_counts.get(rel, 0)
            if cnt > cap:
                regressions.append(f"新增 sys.path.insert/append {rel}: {cap} -> {cnt}")
        self.assertEqual(regressions, [], "\n".join(regressions))

    def test_no_new_silent_except_passes(self):
        """禁止新增裸 except / except Exception / BaseException 且包体仅 pass。"""
        base_counts: Dict[str, int] = self.baseline.get("silent_except_passes", {})
        cur_counts: Dict[str, int] = self.current["silent_except_passes"]
        regressions = []
        for rel, cnt in cur_counts.items():
            cap = base_counts.get(rel, 0)
            if cnt > cap:
                regressions.append(f"新增静默吞异常 {rel}: {cap} -> {cnt}")
        self.assertEqual(regressions, [], "\n".join(regressions))

    def test_no_calling_root_proliferation(self):
        """禁止继续向 calling/ 根目录平铺新 .py 或 _*.py 私有文件（拆解应按主题归入子包）。"""
        base_lay = self.baseline.get("calling_root_layout")
        if not isinstance(base_lay, dict):
            return
        cur_lay = self.current["calling_root_layout"]
        regressions = []
        if cur_lay["py_files"] > base_lay.get("py_files", cur_lay["py_files"]):
            regressions.append(
                f"calling/ 顶层 .py 文件数增长: {base_lay['py_files']} -> {cur_lay['py_files']}（请按主题归入子包）"
            )
        if cur_lay["private_py_files"] > base_lay.get("private_py_files", cur_lay["private_py_files"]):
            regressions.append(
                f"calling/ 顶层私有 _*.py 文件数增长: {base_lay['private_py_files']} -> {cur_lay['private_py_files']}（请按主题归入子包）"
            )
        self.assertEqual(regressions, [], "\n".join(regressions))


class TestTarjanScc(unittest.TestCase):
    def test_detects_multi_node_cycle_not_only_two_node_pairs(self):
        graph = {
            "a": {"b"},
            "b": {"c"},
            "c": {"a"},
            "d": {"e"},
            "e": {"d"},
            "f": set(),
        }
        self.assertEqual(_tarjan_scc(graph), [["a", "b", "c"], ["d", "e"]])

    def test_resolves_relative_imports_inside_subpackages(self):
        known = {"calling.events_sub.loc", "calling.events_sub.leaders", "calling.events_sub.db"}
        tree = ast.parse("from . import leaders\nfrom .loc import x\n")
        hits: Set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level > 0:
                hits.update(
                    _resolve_relative_import(
                        "calling/events_sub/db.py", "calling.events_sub.db",
                        node.level, node.module, node.names, known,
                    )
                )
        self.assertEqual(hits, {"calling.events_sub.leaders", "calling.events_sub.loc"})


if __name__ == "__main__":
    if "--update-baseline" in sys.argv:
        snap = _save_baseline()
        print(
            "[arch-guard] updated baseline:",
            f"giant_files={len(snap['giant_files'])}",
            f"giant_funcs={len(snap['giant_funcs'])}",
            f"cycles={len(snap['circular_imports'])}",
            f"cycle_nodes={sum(len(c) for c in snap['circular_imports'])}",
            f"layer_violations={len(snap['layer_violations'])}",
            f"calling_sublayer_violations={len(snap['calling_sublayer_violations'])}",
            f"inline_rva_files={len(snap['inline_rvas'])}",
            f"sys_path_mutations={sum(snap['sys_path_mutations'].values())}",
            f"silent_except_passes={sum(snap['silent_except_passes'].values())}",
            f"calling_root_py={snap['calling_root_layout']['py_files']}",
            f"calling_root_priv={snap['calling_root_layout']['private_py_files']}",
        )
        raise SystemExit(0)
    unittest.main()
