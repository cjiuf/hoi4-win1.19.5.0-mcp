"""离线守门单测：PE 1.19.5.0 偏移单一真源（Single Source of Truth）一致性校验。

在仓库根目录执行：
    python research/windows/test_offsets_single_source.py

校验内容：
  1. `calling/offsets.py` 无 `import *`（保证 `pyflakes` 零盲区）且导出符号全覆盖 `offsets_win.py`；
  2. `calling/offsets_win.py` 保留全部 PE tombstone 保护（`FP_COMPLETED` 等必须显式为 `None`）；
  3. `research/windows/profile_1.19.5.0.json` 全部 56 个 `anchors` 已接入 `offsets_win.py` 且数值 100% 吻合（该 profile 为本地构建产物，文件缺失时本项跳过）；
  4. 全部 13 个核心业务模块跨文件无同名异值偏移冲突，且不私自硬编码已收敛的 PE RVA/字段常量。
"""
import ast
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
for _p in (ROOT, os.path.join(ROOT, "calling")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import offsets as O  # noqa: E402
import offsets_win as OW  # noqa: E402

ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS  %s" % name)
    else:
        fail += 1
        print("FAIL  %s %s" % (name, detail))


# 1. offsets.py 无 star-import 且完整转发 offsets_win 符号集
off_src = open(os.path.join(ROOT, "calling", "offsets.py"), encoding="utf-8").read()
off_tree = ast.parse(off_src)
has_star = any(
    isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names)
    for n in ast.walk(off_tree)
)
check("offsets.py 无 star-import", not has_star)

ow_names = {k for k in vars(OW) if not k.startswith("_")}
o_all = set(getattr(O, "__all__", ()))
check("offsets.__all__ 完整覆盖 offsets_win 公开符号", ow_names == o_all,
      {"missing_in_all": sorted(ow_names - o_all)[:10],
       "extra_in_all": sorted(o_all - ow_names)[:10]})

# 2. PE tombstone 保护不退化（CO_CAPITAL_STATE 已于 2026-11-26 实测确认为 0x1018，绝不等于 Linux 0xFF0）
for tomb in ("FP_CURRENT", "FP_COMPLETED", "FP_ROOT_FOCUSES",
             "GS_PLAYER_TAG_ALT", "FN_IDLER_SET_PAUSED"):
    check(f"offsets_win.{tomb} 保持显式 None", getattr(OW, tomb) is None)
check("offsets_win.CO_CAPITAL_STATE 已实测定位为 0x1018 且不撞 Linux 0xFF0",
      OW.CO_CAPITAL_STATE == 0x1018 and OW.CO_CAPITAL_STATE != 0xFF0)
check("offsets_win doctrine PE 1.19.5.0 实证偏移完整一致",
      OW.COMBAT_A_DIGIN == 0x458
      and OW.COMBAT_A_SUPPLY_RATIO == 0x610
      and OW.TMPL_LINE_BNS == 0x68
      and OW.SUB_COMBAT_WIDTH == 0x58)
check("offsets_win 装备设计器 PE 1.19.5.0 实证偏移完整一致",
      OW.G_EQUIPMENT_DB == 0x33DD300
      and OW.DESIGN_VT_CREATE == 0x2A9D1F0
      and OW.DESIGN_CANEXEC_CREATE == 0x1A3B020
      and OW.DESIGN_EXEC_CREATE == 0x1A38540
      and OW.DESIGN_SIZE_CREATE == 0x190
      and OW.DESIGN_VT_UPDATE == 0x2A9D2B0
      and OW.DESIGN_VT_SET_OBSOLETE == 0x2A9D7F0
      and OW.DESIGN_VT_RENAME == 0x2A9D670
      and OW.VARIANT_VT == 0x29CE250
      and OW.DESIGN_VT_MODULE == 0x29B5DD0)
check("offsets_win P2 产线实时效率与联队目标空域 PE 1.19.5.0 实证偏移一致",
      OW.ML_EFFICIENCY_ARR == 0xC0
      and OW.ML_EFFICIENCY_Q15_SCALE == 32768
      and OW.AIR_WING_TARGET_REGION_PTR == 0xC0
      and OW.AIR_STRAT_REGION_VT == 0x29EA078
      and OW.AIR_STRAT_REGION_ID == 0x58)
check("offsets_win P3 两栖/情报/特别工程/多态外交 PE 1.19.5.0 实证偏移一致",
      OW.CO_INTELLIGENCE_AGENCY == 0xFC0
      and OW.CO_OPERATIONS_REAL == 0x15A8
      and OW.CO_SCIENTIST_POOL == 0xFF0
      and OW.INVASION_VT_SET_SOURCE == 0x2A85FA0
      and OW.INVASION_SIZE_SET_SOURCE == 0x60
      and OW.INVASION_VT_ADD_TARGET == 0x2A86120
      and OW.INTEL_VT_AGENCY == 0x29FE450
      and OW.INTEL_AG_UPGRADE_STRIDE == 0x10
      and OW.INTEL_VT_CREATE == 0x2AA6DA0
      and OW.INTEL_VT_UPGRADE_CMD == 0x2AA6F20
      and OW.PROJECT_VT_FACILITY == 0x29EE080
      and OW.PROJECT_VT_SCIENTIST == 0x29FB128
      and OW.PROJECT_CHAR_SCIENTIST_PTR == 0xC0
      and OW.PROJECT_VT_START == 0x2B07E08
      and OW.DIPLO_ACT_IMPROVE_RELATION_VT == 0x2A08940
      and OW.DIPLO_ACT_RETURN_EXPEDITIONARY_VT == 0x2A09720)

PROFILE_JSON = os.path.join(ROOT, "research", "windows", "profile_1.19.5.0.json")
if not os.path.isfile(PROFILE_JSON):
    print("[SKIP] profile anchors cross-check: profile_1.19.5.0.json 是本地 hoi4_recalc 构建产物（不入库），先运行 recalc scan 生成")
else:
    # 3. profile_1.19.5.0.json 全部 56 个 anchors 与 offsets_win 一一对应无冲突
    prof = json.loads(
        open(os.path.join(ROOT, "research", "windows", "profile_1.19.5.0.json"), encoding="utf-8").read()
    )
    anchors = prof["anchors"]
    ANCHOR_MAP = {
        "ALLOC_VTABLE": "ALLOC_VTABLE",
        "CMD_QUEUE_VT_PUSH": "CMD_QUEUE_VT_PUSH",
        "CO_DEPLOYMENT_STATUS": "CO_DEPLOYMENT_STATUS",
        "CO_FOCUS_TREE": "CO_FOCUS_TREE",
        "CO_POLITICAL_STATUS": "CO_POLITICAL_STATUS",
        "CO_PRODUCTION_STATUS": "CO_PRODUCTION_STATUS",
        "CO_TECHNOLOGY_STATUS": "CO_TECHNOLOGY_STATUS",
        "EQ_STORAGE_ADD": "EQ_STORAGE_ADD",
        "EQ_STORAGE_CTOR": "EQ_STORAGE_CTOR",
        "FN_AI_DISPATCH_MODULES": "AI_FN_DISPATCH_MODULES",
        "FN_COUNTRY_AI_GET_COUNTRY": "AI_FN_GET_COUNTRY",
        "FN_COUNTRY_AI_IS_DISABLED": "AI_FN_IS_DISABLED",
        "FN_DIPLO_VALIDATE": "CMD_FN_DIPLO_VALIDATE",
        "FN_GET_COUNTRY": "CMD_FN_GET_COUNTRY",
        "FN_NOOP_DTOR": "CMD_FN_NOOP_DTOR",
        "FN_POST": "CMD_FN_POST",
        "FN_RESOLVE_HANDLE": "CMD_FN_RESOLVE_HANDLE",
        "FN_SESSION_UPDATE": "CMD_FN_SESSION_UPDATE",
        "FN_SET_GAME_SPEED": "CMD_FN_SET_GAME_SPEED",
        "FN_VARIANT_CAN_PRODUCE": "CMD_FN_VARIANT_CAN_PRODUCE",
        "GS_COUNTRIES": "GS_COUNTRIES",
        "GS_DATE_TICK": "GS_DATE_TICK",
        "GS_GAME_SPEED": "GS_GAME_SPEED",
        "GS_INTERNATIONAL_MARKET": "GS_INTERNATIONAL_MARKET",
        "G_CONSOLE_MANAGER": "G_CONSOLE_MANAGER",
        "G_DEFAULT_ALLOC": "G_DEFAULT_ALLOC",
        "G_EQUIPMENT_DB": "G_EQUIPMENT_DB",
        "G_GAMESTATE": "G_GAMESTATE",
        "G_GAME_SPEED_SECONDS": "G_GAME_SPEED_SECONDS",
        "G_IDLER": "G_IDLER",
        "G_MODIFIER_DEFS": "G_MODIFIER_DEFS",
        "IDLER_PAUSED": "SESSION_IDLER_PAUSED",
        "IDLER_PAUSE_WRITE_SITE": "IDLER_PAUSE_WRITE_SITE",
        "MARKET_FN_CAN_MAKE_CONTRACT": "MARKET_FN_CAN_MAKE_CONTRACT",
        "MARKET_FN_MAKE_CONTRACT": "MARKET_FN_MAKE_CONTRACT",
        "MIO_VT_TRAIT_REF": "MIO_VT_TRAIT_REF",
        "OP_DELETE": "CMD_OP_DELETE",
        "OP_DELETE_SIZED": "CMD_OP_DELETE_SIZED",
        "OP_NEW": "CMD_OP_NEW",
        "ORDER_FN_ARMY_GROUP_CTOR": "ORDER_FN_ARMY_GROUP_CTOR",
        "ORDER_FN_CREATE_ARMY": "ORDER_FN_CREATE_ARMY",
        "ORDER_FN_DETACH_ALL": "ORDER_FN_DETACH_ALL",
        "ORDER_FN_FACTORY": "ORDER_FN_FACTORY",
        "ORDER_FN_FRONT_CTX": "ORDER_FN_FRONT_CTX",
        "ORDER_FN_NEW_OG": "ORDER_FN_NEW_OG",
        "ORDER_FN_PARADROP_SRC_VALID": "ORDER_FN_PARADROP_SRC_VALID",
        "ORDER_FN_PARADROP_TGT_VALID": "ORDER_FN_PARADROP_TGT_VALID",
        "ORDER_FN_SETPARENT": "ORDER_FN_SETPARENT",
        "ORDER_FN_SETPATH": "ORDER_FN_SETPATH",
        "ORDER_FN_SET_EXECUTING": "ORDER_FN_SET_EXECUTING",
        "PEACE_BUILD_ALL": "PEACE_BUILD_ALL",
        "PEACE_BUILD_CHANGE_GOV": "PEACE_BUILD_CHANGE_GOV",
        "PEACE_BUILD_LIBERATE": "PEACE_BUILD_LIBERATE",
        "PEACE_BUILD_NAVY": "PEACE_BUILD_NAVY",
        "PEACE_BUILD_PUPPET": "PEACE_BUILD_PUPPET",
        "PEACE_BUILD_STATES": "PEACE_BUILD_STATES",
        "PEACE_CANEXEC_DONE": "PEACE_CANEXEC_DONE",
        "PEACE_CANEXEC_PASS": "PEACE_CANEXEC_PASS",
        "PEACE_DONE_VT": "PEACE_DONE_VT",
        "PEACE_ENDTURN_VT": "PEACE_ENDTURN_VT",
        "PEACE_EXEC_DONE": "PEACE_EXEC_DONE",
        "PEACE_EXEC_ENDTURN": "PEACE_EXEC_ENDTURN",
        "PEACE_EXEC_PASS": "PEACE_EXEC_PASS",
        "PEACE_FN_INSTALL_TURN": "PEACE_FN_INSTALL_TURN",
        "PEACE_FN_PUSH_BACK": "PEACE_FN_PUSH_BACK",
        "PEACE_GET_CONF": "PEACE_GET_CONF",
        "PEACE_PASS_VT": "PEACE_PASS_VT",
        "PE_VAR_LABEL": "PE_VAR_LABEL",
        "PE_VAR_REGISTRY": "PE_VAR_REGISTRY",
        "SESSION_BUSY_FLAG": "CMD_SESSION_BUSY_FLAG",
        "SESSION_CMD_QUEUE": "CMD_SESSION_QUEUE",
        "SESSION_EXEC_BUSY_FLAG": "SESSION_EXEC_BUSY_FLAG",
        "SESSION_MACHINE_ID": "SESSION_MACHINE_ID",
        "SESSION_SP_BYPASS": "SESSION_SP_BYPASS",
        "TPL_FN_CREATE_COST": "TPL_FN_CREATE_COST",
        "TPL_FN_GET_ARMY_XP": "TPL_FN_GET_ARMY_XP",
        "TPL_FN_GET_COUNTRY": "TPL_FN_GET_COUNTRY",
        "TPL_FN_UPDATE_COST": "TPL_FN_UPDATE_COST",
        "TPL_NULL_SLOT_VT": "TPL_NULL_SLOT_VT",
        "VT_AIRWING": "AIR_VT_WING",
        "VT_AIRWINGPOOL": "AIR_VT_WINGPOOL",
        "VT_BUILDING_LINE": "VT_BUILDING_LINE",
        "VT_BUILDING_REF": "CMD_VT_BUILDING_REF",
        "VT_COUNTRY": "VT_COUNTRY",
        "VT_CURRENT_GAMESTATE": "VT_CURRENT_GAMESTATE",
        "VT_DECLARE_WAR": "CMD_VT_DECLARE_WAR",
        "VT_DIPLO_CMD": "CMD_VT_DIPLO_CMD",
        "VT_EVENT": "EVENT_EVT_VTS",
        "VT_EVENT_SCOPE": "EVENT_SCOPE_VT",
        "VT_EVENT_WINDOW": "EVENT_WND_VTS",
        "VT_FLEET": "NAVAL_FLEET_VTS",
        "VT_GAMESTATE": "VT_GAMESTATE",
        "VT_GENERATE_WARGOAL": "CMD_VT_GENERATE_WARGOAL",
        "VT_MIL_LINE": "VT_MIL_LINE",
        "VT_NAV_LINE": "VT_NAV_LINE",
        "VT_PEACE_CONFERENCE": "PEACE_VT_CONFERENCE",
        "VT_PEACE_TURN": "PEACE_VT_TURN",
        "VT_STATE": "VT_STATE",
        "VT_TASKFORCE": "NAVAL_TASKFORCE_VTS",
        "VT_WARGOAL": "VT_WARGOAL",
    }
    check("ANCHOR_MAP 覆盖 profile 全部 anchors", set(ANCHOR_MAP) == set(anchors),
          {"missing": sorted(set(anchors) - set(ANCHOR_MAP))})

    # 单值主虚表常量（保留 int 类型兼容 game.py，对应 profile values[0]）
    PRIMARY_VT_ANCHORS = {"VT_MIL_LINE", "VT_NAV_LINE"}
    # 绝对 VA 常量（PE_IMAGE_BASE + RVA）
    ABS_VA_ANCHORS = {"PEACE_FN_PUSH_BACK"}
    img_base = int((prof.get("pe") or {}).get("image_base") or 0x140000000)

    mismatches = []
    for ak, ow_name in sorted(ANCHOR_MAP.items()):
        entry = anchors[ak]
        want = tuple(entry["values"]) if "values" in entry else entry["value"]
        if ak in ABS_VA_ANCHORS and isinstance(want, int):
            want = img_base + want
        got = getattr(OW, ow_name, None)
        if ak in PRIMARY_VT_ANCHORS and isinstance(want, tuple):
            if got != want[0]:
                mismatches.append((ak, ow_name, want[0], got))
            continue
        if isinstance(got, list):
            got = tuple(got)
        if got != want:
            mismatches.append((ak, ow_name, want, got))
    check(f"profile 全部 {len(ANCHOR_MAP)} 个 anchors 与 offsets_win 数值完全一致", not mismatches, mismatches)

# 4. 跨 15 个核心业务模块扫描：无同名异值常量冲突，且无私自顶层十六进制硬编码回潮
TARGET_MODS = [
    "armyops_win", "events_win", "peacewin", "trade_win", "cmdwin",
    "legality", "airops_win", "navalops_win", "combat", "unitorders",
    "session", "game", "probe", "doctrine", "variant_win",
    "intel_win", "projects_win",
]
# 仅放行极少数历史未迁/派生表达式常量，其余顶层十六进制常量必须来自 offsets_win / offsets
ALLOW_LITERAL_HEX = {
    ("peacewin", "ACTION_SIZE"),
    ("peacewin", "ACTION_SIZE_CTOR"),
    ("unitorders", "ACT_TOKEN"),
    ("unitorders", "ACT_DIV_HANDLE"),
    ("unitorders", "ACT_PATH"),
}

mod_vals = {}
rogue_literals = []
for mname in TARGET_MODS:
    mod = __import__(mname)
    for k, v in vars(mod).items():
        if not k.isupper():
            continue
        if isinstance(v, int) and not isinstance(v, bool):
            mod_vals.setdefault(k, []).append((mname, v))
        elif isinstance(v, tuple) and v and all(isinstance(x, int) for x in v):
            mod_vals.setdefault(k, []).append((mname, v))
    src = open(os.path.join(ROOT, "calling", f"{mname}.py"), encoding="utf-8").read()
    lines = src.splitlines()
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            raw = lines[node.lineno - 1].split("#", 1)[0].strip()
            if ("0x" in raw or "0X" in raw) and not any(tok in raw for tok in ("_OW.", "O.", "_O.", "_offset_or_die(")):
                targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
                if len(node.targets) == 1 and isinstance(node.targets[0], ast.Tuple):
                    targets = [e.id for e in node.targets[0].elts if isinstance(e, ast.Name)]
                if any(t.isupper() and (mname, t) not in ALLOW_LITERAL_HEX for t in targets):
                    rogue_literals.append((mname, node.lineno, raw[:100]))

# 跨模块同名异值检测（排除语义本就不同的极少数短名，或要求全零冲突）
conflicts = []
for k, occs in sorted(mod_vals.items()):
    if len(occs) > 1:
        uniq = {v for _, v in occs}
        if len(uniq) > 1:
            conflicts.append((k, occs))

check("15 个核心模块间无同名异值偏移常量冲突", not conflicts, conflicts)
check("15 个核心模块无未收敛的顶层十六进制硬编码偏移", not rogue_literals, rogue_literals)
check("calling/probe.py ALLOC_OFF 已收敛至 PE G_DEFAULT_ALLOC",
      __import__("probe").ALLOC_OFF == OW.G_DEFAULT_ALLOC == 0x30FD000)

# 5. 全仓 AST 扫描：禁止通过 getattr(O/_O/_OW, "不存在的符号", ...) 静默落回或携带过时 Linux 默认值
OFFSET_ALIASES = {"O", "_O", "_OW", "_ow", "OW", "offsets", "offsets_win"}
OPTIONAL_NONE_ATTRS = {"CO_COUNTRY_INTEL"}
bad_getattrs = []
for rel_dir in ("calling", "mcp"):
    base_dir = os.path.join(ROOT, rel_dir)
    for cur_root, dirs, files in os.walk(base_dir):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for fn in sorted(files):
            if not fn.endswith(".py") or fn == "_peek_adj.py":
                continue
            fp = os.path.join(cur_root, fn)
            rel_fp = os.path.relpath(fp, ROOT).replace("\\", "/")
            src = open(fp, encoding="utf-8", errors="replace").read()
            tree = ast.parse(src)
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Name)
                        and node.func.id == "getattr"
                        and len(node.args) >= 2
                        and isinstance(node.args[0], ast.Name)
                        and node.args[0].id in OFFSET_ALIASES
                        and isinstance(node.args[1], ast.Constant)
                        and isinstance(node.args[1].value, str)):
                    sym = node.args[1].value
                    if not sym.isupper():
                        continue
                    if not hasattr(OW, sym):
                        if sym not in OPTIONAL_NONE_ATTRS:
                            bad_getattrs.append((f"{rel_fp}:{node.lineno}", sym, "MISSING_IN_OFFSETS_WIN"))
                        continue
                    if len(node.args) >= 3 and isinstance(node.args[2], ast.Constant) and isinstance(node.args[2].value, int):
                        real_val = getattr(OW, sym)
                        if isinstance(real_val, int) and node.args[2].value != real_val:
                            bad_getattrs.append(
                                (f"{rel_fp}:{node.lineno}", sym,
                                 f"stale_default={hex(node.args[2].value)} != real={hex(real_val)}")
                            )

check("全仓 getattr(offsets, ...) 无拼错符号且无过时 Linux 偏移默认值", not bad_getattrs, bad_getattrs)

# 6. 跨版本自动重算 RVA 100% 覆盖门禁：禁止新增未登记 abi_spec.json 推导规则的 PE RVA
spec_json = json.loads(
    open(os.path.join(ROOT, "engine_abi", "spec", "abi_spec.json"), encoding="utf-8").read()
)
defs_json = json.loads(
    open(os.path.join(ROOT, "engine_abi", "spec", "defaults_1.19.5.0.json"), encoding="utf-8").read()
)
spec_covered = set()
for _sec in ("anchor_bindings", "rtti_bindings", "cmd_bindings", "action_bindings", "fieldmap_bindings"):
    spec_covered.update((spec_json.get(_sec) or {}).keys())

# 非 PE RVA 数值常量（固定点刻度/日期基准/位掩码/超大结构体偏移/PE 镜像头信息）
NON_RVA_LARGE_INTS = {
    "AIR_AWDEF_PARADROP_BIT",
    "CMD_SCOPE_MAGIC",
    "CO_RESOURCE_ORIGINS",
    "CO_TRADE_ROUTES",
    "DATE_OFFSET",
    "DATE_ORIGIN",
    "DESIGN_XP_Q15_SCALE",
    "FIXED",
    "GS_CLOCK_OFF",
    "ML_EFFICIENCY_Q15_SCALE",
    "PE_IMAGE_BASE",
    "PE_SIZE_OF_IMAGE",
}
# 历史 0 引用遗留墓碑（不得新增）
LEGACY_UNUSED_RVAS = {
    "DESIGN_CTOR_CREATE",
    "FN_IDLER_GET_BY_ID",
    "ORDER_FN_OFFENSIVE_GATE",
    "ORDER_FN_UI_FRONTCTX_REFRESH",
}
uncovered_rvas = []
for _k, _v in sorted((defs_json.get("scalars") or {}).items()):
    if isinstance(_v, int) and _v >= 0x10000:
        if _k not in spec_covered and _k not in NON_RVA_LARGE_INTS and _k not in LEGACY_UNUSED_RVAS:
            uncovered_rvas.append((_k, hex(_v)))
check("全仓活跃 PE RVA 符号 100% 覆盖跨版本 abi_spec.json 自动重算", not uncovered_rvas, uncovered_rvas)

print(f"\n{ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
