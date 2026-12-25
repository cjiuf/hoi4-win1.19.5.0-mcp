# -*- coding: utf-8 -*-
"""专项计划（Special Projects）游戏脚本元数据解析（纯标准库，零进程依赖）。"""
from __future__ import annotations

import glob
import os
import re
from typing import Dict, List, Optional

from ._abi_offsets import find_game_dir

_TOP_SP_RE = re.compile(r"^(sp_\w+)\s*=\s*\{", re.M)
_FAC_RE = re.compile(r"facility\s*=\s*([a-z_]+_facility)")
_SP_CACHE: Dict[str, List[Dict[str, str]]] = {}

_PREFIX_TO_FAC = (
    ("sp_naval_", "naval_facility"),
    ("sp_land_", "land_facility"),
    ("sp_air_", "air_facility"),
    ("sp_nuclear_", "nuclear_facility"),
    ("sp_rockets_", "air_facility"),
)


def _extract_block(text: str, start: int) -> str:
    depth = 0
    for idx in range(start, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]
    return text[start:]


def load_special_project_defs(game: object = None, game_dir: Optional[str] = None) -> List[Dict[str, str]]:
    """按游戏文件加载顺序读取 49 个 `sp_*` 专项计划键名及所需实验设施类型。"""
    eff_dir = game_dir or find_game_dir(game)
    if not eff_dir:
        return []
    cached = _SP_CACHE.get(eff_dir)
    if cached is not None:
        return [dict(item) for item in cached]
    sp_dir = os.path.join(eff_dir, "common", "special_projects", "projects")
    if not os.path.isdir(sp_dir):
        return []
    rows: List[Dict[str, str]] = []
    for path in sorted(glob.glob(os.path.join(sp_dir, "*.txt"))):
        with open(path, encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
        text = "\n".join(line.split("#", 1)[0] for line in raw.splitlines())
        for match in _TOP_SP_RE.finditer(text):
            key = match.group(1)
            block = _extract_block(text, match.end() - 1)
            fm = _FAC_RE.search(block)
            fac = fm.group(1) if fm else next((f for pfx, f in _PREFIX_TO_FAC if key.startswith(pfx)), "unknown")
            rows.append({"key": key, "facility_type": fac, "file": os.path.basename(path)})
    _SP_CACHE[eff_dir] = rows
    return [dict(item) for item in rows]
