# -*- coding: utf-8 -*-
"""国策静态脚本元数据、德国雪球/开局常量表与 `available` 触发摘要解析子模块。"""
from __future__ import annotations

import glob as _glob
import os as _os
import re as _re

GER_SNOWBALL = (
    "GER_anschluss",
    "GER_demand_sudetenland",
    "GER_end_of_czechoslovakia",
)

# (置顶分数, 最低师数, 最低年份, 是否要求和平)：
# 兵力门槛对应引擎原版门槛（吞奥约 500k/~54 师，苏台德约 725k/~74 师），
# 未达标时仅记入 `blocked` 而不会推荐。
GER_SNOWBALL_CHAIN = {
    "GER_anschluss": (2000, 54, 1937, True),
    "GER_demand_sudetenland": (1990, 74, 1938, True),
    "GER_first_vienna_award": (1985, 0, 1938, True),
    # 1.19.4.1 中脚本键名为 GER_fate_of_czechoslovakia，同时保留旧名兼容。
    "GER_fate_of_czechoslovakia": (1980, 0, 1938, True),
    "GER_end_of_czechoslovakia": (1980, 0, 1938, True),
    # GER_danzig_for_slovakia 与 GER_danzig_or_war 互斥，由黑名单拦截、不参与加分。
    # 1.19.4.1 梅梅尔/但泽宣称来自 GER_reassert_eastern_claims（前置仅 GER_anschluss）。
    "GER_reassert_eastern_claims": (1975, 0, 1939, True),
    "GER_molotov_ribbentrop_pact": (1965, 0, 1939, True),
    "GER_mol_rib_pact": (1965, 0, 1939, True),
    # has_army_manpower > 949999 约对应 100 个在编师。
    "GER_danzig_or_war": (1955, 100, 1939, True),
}

# 可重复填充类国策：避免在空档期挤占主线顺位。
GER_LOW_PRIORITY = {"GER_the_triumphant_will": -100}

# 德国开局核心工业与前置政治主线权重表（含吞奥前置国防军改组/外交路线）。
GER_OPENING_TOP = {
    "GER_remilitarize_the_rhineland": 1850,
    "GER_rhineland": 1850,
    "GER_reorganize_the_wehrmacht": 1880,
    "GER_heed_von_neuraths_concerns": 1875,
    "GER_the_four_year_plan": 1840,
    "GER_four_year_plan": 1840,
    "GER_autarky_efforts": 1830,
    "GER_construct_the_reichsautobahn": 1820,
    "GER_kdf_wagen_factories": 1810,
    "GER_extra_tech_slot": 1800,
}

_NEXT_FOCUS_RE = _re.compile(r"\bfocus\s*=\s*\{")
_AVAIL_BLOCK_RE = _re.compile(r"\bavailable\s*=\s*\{")


def load_focusplan_focuses():
    """安全加载 focusplan 中的国策静态元数据字典，失败时返回空字典。"""
    try:
        import focusplan
        return focusplan.load().get("focuses") or {}
    except Exception:
        return {}


def load_focus_meta(key):
    """查询指定国策在 focusplan 中的静态元数据，不存在或加载失败返回空字典。"""
    if not key:
        return {}
    return load_focusplan_focuses().get(key) or {}


def focus_cost_days(key):
    """读取国策所需耗时天数；空键返回 None，查不到正数耗时时回退 70.0 天。"""
    if not key:
        return None
    meta = load_focus_meta(key)
    days = meta.get("days")
    if days is None:
        return 70.0
    try:
        val = float(days)
    except (TypeError, ValueError):
        return 70.0
    return val if val > 0 else 70.0


def extract_prereq_groups(meta_entry):
    """从静态国策元数据中提取非空前置 OR 组列表（外层 AND、内层 OR）。"""
    return [g for g in ((meta_entry or {}).get("prereq_groups") or []) if g]


def unmet_prereq_groups(meta_entry, completed):
    """返回尚未被已完成集合满足的前置国策组列表。"""
    groups = extract_prereq_groups(meta_entry)
    return [grp for grp in groups if not any(g in completed for g in grp)]


def matched_mutex_keys(meta_entry, completed):
    """返回与已完成集合冲突的互斥国策键列表。"""
    return [x for x in ((meta_entry or {}).get("mutex") or []) if x in completed]


def _extract_braced_block(text, open_end):
    """从左大括号紧后位置起配对扫描对应的闭合大括号，返回块内原始文本。"""
    pos = open_end
    depth = 1
    n = len(text)
    while pos < n and depth > 0:
        ch = text[pos]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        pos += 1
    return text[open_end:max(open_end, pos - 1)]


def _flatten_script_snippet(raw, max_len=260):
    """清理脚本文本中的行内注释与多余空白，并按上限截断。"""
    lines = [ln.split("#", 1)[0].strip() for ln in raw.splitlines()]
    flat = " ".join(ln for ln in lines if ln)
    if not flat:
        return None
    if len(flat) > max_len:
        return flat[:max_len] + "..."
    return flat


def _extract_available_from_text(txt, id_pat):
    """在单份国策脚本文本内查找目标 id 及其 `available = { ... }` 摘要。

    返回 `(found_id, snippet)`：只要命中 `id = <key>` 就标记 `found_id=True`，
    即使该国策未声明 `available` 块也由调用方立即停止继续扫描后续文件。
    """
    m = id_pat.search(txt)
    if not m:
        return False, None
    chunk = txt[m.end():m.end() + 4000]
    next_foc = _NEXT_FOCUS_RE.search(chunk)
    if next_foc:
        chunk = chunk[:next_foc.start()]
    ma = _AVAIL_BLOCK_RE.search(chunk)
    if not ma:
        return True, None
    raw = _extract_braced_block(chunk, ma.end())
    return True, _flatten_script_snippet(raw)


def _read_text_file(path):
    """安全读取单份国策脚本文件，IO 异常时返回 None。"""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def _scan_available_snippet(key):
    """扫描游戏目录 `common/national_focus/*.txt` 提取指定国策的 available 摘要。"""
    try:
        import mapdata as _md
        fdir = _os.path.join(_md.GAME, "common", "national_focus")
        if not _os.path.isdir(fdir):
            return None
    except Exception:
        return None
    pat = _re.compile(r"\bid\s*=\s*" + _re.escape(key) + r"\b")
    for fn in sorted(_glob.glob(_os.path.join(fdir, "*.txt"))):
        txt = _read_text_file(fn)
        if txt is None:
            continue
        found, snippet = _extract_available_from_text(txt, pat)
        if found:
            return snippet
    return None


def focus_available_snippet(key, cache):
    """带缓存的只读查询：提取指定国策 `available = { ... }` 条件摘要。"""
    k = str(key or "").strip()
    if not k:
        return None
    if k in cache:
        return cache[k]
    snippet = _scan_available_snippet(k)
    cache[k] = snippet
    return snippet
