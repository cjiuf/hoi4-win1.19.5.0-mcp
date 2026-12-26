# -*- coding: utf-8 -*-
"""装备脚本解析与科技解锁映射纯辅助模块（拆自 equipmeta.py）。"""
from __future__ import annotations

import glob
import os
import re

from pdx_parser import (
    iter_container_blocks as _pdx_iter_container_blocks,
    iter_named_blocks as _iter_named_blocks,
    skip_braces as _skip_braces,
    strip_comments as _pdx_strip_comments,
    to_float as _parse_float,
)

CACHE_VERSION = 1

STAT_LABELS = (
    ("soft_attack", "软攻"),
    ("hard_attack", "硬攻"),
    ("breakthrough", "突破"),
    ("defense", "防御"),
    ("ap_attack", "穿甲"),
    ("armor_value", "装甲"),
    ("air_attack", "对空"),
    ("air_defence", "空防"),
    ("air_agility", "机动"),
    ("air_ground_attack", "对地"),
    ("air_bombing", "轰炸"),
    ("naval_strike_attack", "对海"),
    ("maximum_speed", "速度"),
    ("reliability", "可靠性"),
)

NUM_FIELDS = {k for k, _ in STAT_LABELS} | {
    "year", "visual_level", "priority", "build_cost_ic",
}


def fallback_family(name: str):
    """'artillery_equipment_2' -> ('artillery_equipment', 2)；无后缀返回 (name, -1)。"""
    s = str(name or "")
    m = re.match(r"^(.*)_(\d+)$", s)
    if m:
        return m.group(1), int(m.group(2))
    return s, -1


def strip_comments(text: str) -> str:
    return _pdx_strip_comments(text, compact=True)


def iter_top_blocks(body: str, container_key: str):
    return _pdx_iter_container_blocks(body, container_key, first_only=True)


def _flush_kv_line(buf, kv):
    line = "".join(buf).strip()
    if "=" in line:
        for m in re.finditer(r"\b([A-Za-z0-9_.\-]+)\s*=\s*([^\s={}]+)", line):
            kv[m.group(1)] = m.group(2).strip('"')


def top_level_kv(block: str):
    """提取块内顶层（大括号深度 0）的简单 key = value 键值对与简单单层列表。"""
    kv = {}
    lists = {}
    depth = 0
    i, n = 0, len(block)
    buf = []
    while i < n:
        ch = block[i]
        if ch == "{":
            if depth == 0:
                prefix = "".join(buf).strip()
                buf = []
                lm = re.search(r"([A-Za-z0-9_.\-]+)\s*=\s*$", prefix)
                lkey = lm.group(1) if lm else None
                b_start = i + 1
                j, _ = _skip_braces(block, b_start)
                inner = block[b_start:j - 1]
                if lkey and "{" not in inner and "=" not in inner:
                    items = [x for x in inner.split() if x]
                    if items:
                        lists[lkey] = items
                i = j
                continue
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        elif depth == 0:
            if ch == "\n":
                _flush_kv_line(buf, kv)
                buf = []
            else:
                buf.append(ch)
        i += 1
    if buf:
        _flush_kv_line(buf, kv)
    return kv, lists


def _skip_quoted(block: str, start: int) -> int:
    j, n = start + 1, len(block)
    while j < n and block[j] != '"':
        j += 2 if (block[j] == "\\" and j + 1 < n) else 1
    return j + 1


def _skip_assigned_rhs(block: str, eq_pos: int) -> int:
    q, n = eq_pos + 1, len(block)
    while q < n and block[q].isspace():
        q += 1
    if q < n and block[q] == "{":
        nxt, _ = _skip_braces(block, q + 1)
        return nxt
    if q < n and block[q] == '"':
        return _skip_quoted(block, q)
    r = q
    while r < n and not block[r].isspace() and block[r] not in "{}":
        r += 1
    return r


def extract_bare_tokens(block: str):
    """提取 enable_equipments = { ... } 中顶层裸装备名，跳过 limit = { ... } 等子块。"""
    out = []
    i, n = 0, len(block)
    while i < n:
        ch = block[i]
        if ch.isspace() or ch == "}":
            i += 1
            continue
        if ch == "{":
            i, _ = _skip_braces(block, i + 1)
            continue
        if ch == '"':
            i = _skip_quoted(block, i)
            continue
        if ch.isalnum() or ch in "_.-":
            j = i
            while j < n and (block[j].isalnum() or block[j] in "_.-"):
                j += 1
            tok = block[i:j]
            k = j
            while k < n and block[k].isspace():
                k += 1
            if k < n and block[k] == "=":
                i = _skip_assigned_rhs(block, k)
                continue
            if tok and tok not in out:
                out.append(tok)
            i = j
            continue
        i += 1
    return out


def _parse_equipment_files(game_dir: str):
    raw_eq = {}
    eq_glob = os.path.join(game_dir, "common", "units", "equipment", "*.txt")
    for fn in sorted(glob.glob(eq_glob)):
        try:
            with open(fn, encoding="utf-8-sig", errors="replace") as fh:
                txt = fh.read()
        except OSError:
            continue
        cleaned = strip_comments(txt)
        for key, blk in iter_top_blocks(cleaned, "equipments"):
            kv, lists = top_level_kv(blk)
            rec = {
                "key": key,
                "file": os.path.basename(fn),
                "is_archetype": kv.get("is_archetype", "").lower() == "yes",
                "is_buildable": kv.get("is_buildable", "yes").lower() != "no",
                "archetype": kv.get("archetype"),
                "parent": kv.get("parent"),
                "interface_category": kv.get("interface_category"),
                "types": list(lists.get("type") or ([kv["type"]] if "type" in kv else [])),
                "stats": {},
            }
            for nf in NUM_FIELDS:
                fv = _parse_float(kv[nf]) if nf in kv else None
                if fv is None:
                    continue
                if nf in ("year", "visual_level", "priority"):
                    rec[nf] = int(round(fv))
                else:
                    rec["stats"][nf] = fv
            raw_eq[key] = rec
    return raw_eq


def _resolve_inheritance_chains(raw_eq: dict):
    equipments = {}
    for key, rec in raw_eq.items():
        chain, seen, cur_k = [], set(), key
        while cur_k and cur_k not in seen and cur_k in raw_eq:
            seen.add(cur_k)
            node = raw_eq[cur_k]
            chain.append(node)
            nxt = node.get("parent")
            if not nxt:
                arch = node.get("archetype")
                if arch and arch not in seen:
                    nxt = arch
            cur_k = nxt
        chain.reverse()
        merged_stats, merged_year, merged_cat, merged_types = {}, None, None, []
        merged_arch = rec.get("archetype") or (key if rec.get("is_archetype") else None)
        for node in chain:
            merged_stats.update(node.get("stats") or {})
            if node.get("year") is not None:
                merged_year = node["year"]
            if node.get("interface_category"):
                merged_cat = node["interface_category"]
            if node.get("types"):
                merged_types = list(node["types"])
            if not merged_arch:
                merged_arch = node.get("archetype") or (node["key"] if node.get("is_archetype") else None)
        equipments[key] = {
            "key": key,
            "file": rec["file"],
            "is_archetype": rec["is_archetype"],
            "is_buildable": rec["is_buildable"],
            "archetype": merged_arch or fallback_family(key)[0],
            "parent": rec.get("parent"),
            "year": merged_year,
            "visual_level": rec.get("visual_level"),
            "priority": rec.get("priority"),
            "interface_category": merged_cat,
            "types": merged_types,
            "stats": merged_stats,
        }
    return equipments


def _parse_tech_unlocks(game_dir: str):
    tech_to_eq = {}
    eq_to_tech = {}
    tech_glob = os.path.join(game_dir, "common", "technologies", "*.txt")
    for fn in sorted(glob.glob(tech_glob)):
        try:
            with open(fn, encoding="utf-8-sig", errors="replace") as fh:
                txt = fh.read()
        except OSError:
            continue
        cleaned = strip_comments(txt)
        for tkey, blk in iter_top_blocks(cleaned, "technologies"):
            found = []
            for eblk in _iter_named_blocks(blk, "enable_equipments"):
                for tok in extract_bare_tokens(eblk):
                    if tok not in found:
                        found.append(tok)
            if found:
                tech_to_eq[tkey] = found
                for eq in found:
                    eq_to_tech.setdefault(eq, tkey)
    return tech_to_eq, eq_to_tech


def parse_all(game_dir: str):
    """解析全部装备定义与科技 enable_equipments 映射。"""
    raw_eq = _parse_equipment_files(game_dir)
    equipments = _resolve_inheritance_chains(raw_eq)
    tech_to_eq, eq_to_tech = _parse_tech_unlocks(game_dir)
    return {
        "version": CACHE_VERSION,
        "equipments": equipments,
        "tech_to_eq": tech_to_eq,
        "eq_to_tech": eq_to_tech,
    }
