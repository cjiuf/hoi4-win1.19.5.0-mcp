# -*- coding: utf-8 -*-
"""MIO 政策脚本解析、句柄规范化与组织/特质/政策匹配辅助（拆自 mio.py）。"""
from __future__ import annotations

import glob
import os
import re
from typing import Any, Dict, List, Optional, Tuple

_POLICY_DEF_RE = re.compile(r"^(mio_policy_\w+)\s*=\s*\{", re.M)
_COUNTRY_TAG_POLICY_RE = re.compile(r"^mio_policy_([A-Z]{3})_")
_SCRIPT_POLICIES_CACHE: Dict[str, List[str]] = {}


def load_all_script_policy_keys(game_dir: Optional[str]) -> List[str]:
    """按游戏脚本加载顺序读取全部 `mio_policy_*` 键名（保留原序，含国家专属政策）。"""
    if not game_dir:
        return []
    cached = _SCRIPT_POLICIES_CACHE.get(game_dir)
    if cached is not None:
        return list(cached)
    pol_dir = os.path.join(game_dir, "common", "military_industrial_organization", "policies")
    if not os.path.isdir(pol_dir):
        return []
    keys: List[str] = []
    for path in sorted(glob.glob(os.path.join(pol_dir, "*.txt"))):
        with open(path, encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
        clean = "\n".join(line.split("#", 1)[0] for line in raw.splitlines())
        for match in _POLICY_DEF_RE.finditer(clean):
            keys.append(match.group(1))
    _SCRIPT_POLICIES_CACHE[game_dir] = keys
    return list(keys)


def select_script_policy_keys(
    game_dir: Optional[str],
    expected_count: int,
    country_tag: Optional[str] = None,
) -> Optional[List[str]]:
    """按国家归属与槽位总数匹配最契合的政策键列表（兼容通用国、NOR/RAJ 与 MOD/DLC）。"""
    all_keys = load_all_script_policy_keys(game_dir)
    if not all_keys:
        return None
    tag_u = str(country_tag or "").upper()
    # 1. 优先保留通用政策 + 本国专属政策（如 NOR/RAJ 游玩自身时包含本国政策）
    for_country = [
        k for k in all_keys
        if not _COUNTRY_TAG_POLICY_RE.match(k)
        or _COUNTRY_TAG_POLICY_RE.match(k).group(1) == tag_u  # type: ignore[union-attr]
    ]
    if len(for_country) == expected_count:
        return for_country
    # 2. 若引擎池为纯通用政策列表
    generic = [k for k in all_keys if not _COUNTRY_TAG_POLICY_RE.match(k)]
    if len(generic) == expected_count:
        return generic
    # 3. 若引擎池包含全部脚本政策（含所有国家专属项）
    if len(all_keys) == expected_count:
        return all_keys
    return None


def parse_handle(ref: Any) -> Optional[Tuple[int, int]]:
    """尝试将引用解析为 `(type, id)` 句柄元组（支持 `[t, id]`、`'t:id'`、`{"type","id"}`、`'0x...'`）。"""
    if isinstance(ref, bool) or ref is None:
        return None
    if isinstance(ref, (list, tuple)) and len(ref) == 2:
        if isinstance(ref[0], bool) or isinstance(ref[1], bool):
            return None
        return int(ref[0]), int(ref[1])
    if isinstance(ref, dict) and "type" in ref and "id" in ref:
        return int(ref["type"]), int(ref["id"])
    if isinstance(ref, int) and ref >= (1 << 32):
        return ref & 0xFFFFFFFF, (ref >> 32) & 0xFFFFFFFF
    if isinstance(ref, str):
        s = ref.strip()
        if ":" in s:
            left, right = s.split(":", 1)
            if left.strip().isdigit() and right.strip().isdigit():
                return int(left.strip()), int(right.strip())
        if s.lower().startswith("0x"):
            try:
                val = int(s, 16)
            except ValueError:
                return None
            if val > 0:
                return val & 0xFFFFFFFF, (val >> 32) & 0xFFFFFFFF
    return None


def pack_handle_u64(h: Tuple[int, int]) -> int:
    """将 `(type, id)` 句柄元组打包为 u64。"""
    return ((int(h[1]) & 0xFFFFFFFF) << 32) | (int(h[0]) & 0xFFFFFFFF)


def match_org(rows: List[Dict[str, Any]], org_ref: Any) -> Dict[str, Any]:
    """按句柄、精确键/图标或唯一子串匹配 MIO 记录。"""
    parsed = parse_handle(org_ref)
    if parsed is not None:
        for row in rows:
            if tuple(row["handle"]) == parsed:
                return row
        raise ValueError(f"未找到 handle={parsed} 对应的 MIO")
    needle = str(org_ref or "").strip().lower()
    if not needle:
        raise ValueError("必须提供 org（句柄如 '79:33' 或名称子串如 'cammell_laird'）")
    exact = [r for r in rows if r["key"].lower() == needle or r["icon"].lower() == needle or r["name"].lower() == needle]
    if exact:
        return exact[0]
    hits = [r for r in rows if needle in r["key"].lower() or needle in r["icon"].lower() or needle in r["name"].lower()]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise ValueError(f"未匹配到 MIO: {org_ref!r}")
    cands = [f"{r['key']}({r['handle_str']})" for r in hits[:6]]
    raise ValueError(f"MIO 名称 {org_ref!r} 存在多个匹配: {cands}")


def _is_int_token(val: Any) -> bool:
    return (isinstance(val, int) and not isinstance(val, bool)) or (
        isinstance(val, str) and val.strip().isdigit()
    )


def match_trait(org_row: Dict[str, Any], trait_ref: Any) -> Dict[str, Any]:
    """按 `token_id`、精确键名或唯一子串匹配 MIO 模板特质。"""
    traits = org_row.get("traits") or []
    if _is_int_token(trait_ref):
        tid = int(trait_ref)
        for tr in traits:
            if tr["token_id"] == tid:
                return tr
        raise ValueError(f"MIO {org_row['key']} 中未找到 trait token_id={tid}")
    needle = str(trait_ref or "").strip().lower()
    exact = [tr for tr in traits if tr["key"].lower() == needle]
    if exact:
        return exact[0]
    hits = [tr for tr in traits if needle in tr["key"].lower()]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise ValueError(f"MIO {org_row['key']} 中未找到特质 {trait_ref!r}")
    raise ValueError(f"特质 {trait_ref!r} 匹配不唯一: {[t['key'] for t in hits[:6]]}")


def match_policy(org_row: Dict[str, Any], policy_catalog: List[Dict[str, Any]], policy_ref: Any) -> Dict[str, Any]:
    """按 `token_id`、精确键名或唯一子串匹配 MIO 可选政策。"""
    allowed = org_row.get("allowed_policies") or []
    pool = allowed if allowed else policy_catalog
    if _is_int_token(policy_ref):
        tid = int(policy_ref)
        for pol in pool:
            if pol["token_id"] == tid:
                return pol
        raise ValueError(f"MIO {org_row['key']} 不允许政策 token_id={tid}")
    needle = str(policy_ref or "").strip().lower()
    exact = [pol for pol in pool if pol["key"].lower() == needle]
    if exact:
        return exact[0]
    hits = [pol for pol in pool if needle in pol["key"].lower()]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise ValueError(f"MIO {org_row['key']} 未找到可选政策 {policy_ref!r}")
    raise ValueError(f"政策 {policy_ref!r} 匹配不唯一: {[p['key'] for p in hits[:6]]}")
