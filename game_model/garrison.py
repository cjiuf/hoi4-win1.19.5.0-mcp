# -*- coding: utf-8 -*-
"""占领驻军法案（Occupation Law）读写与合规命令服务（L1 独立组合模块）。

支持三类引擎原生命令（全部复用 `engine_abi.command.dispatch_command`）：
  - `set_default_occupation_policy`: 修改本国默认驻军法案（`CSetDefaultCountryOccupationPolicyCommand`）
  - `set_target_occupation_policy`: 修改对特定被占领国的驻军法案（`CSetOccupationPolicyCommand`）
  - `set_state_occupation_policy`: 修改单个州的驻军法案覆写（`CSetStateOverrideOccupationPolicyCommand`）
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

from engine_abi.command import dispatch_command

from ._abi_offsets import (
    build_base_init_bytes,
    find_game_dir,
    load_scalars,
    read_stdstring_safe,
    resolve_command_spec,
    resolve_country,
)

_TOP_LAW_RE = re.compile(r"^([a-zA-Z0-9_]+)\s*=\s*\{", re.M)
_MOD_NUM_RE = re.compile(r"^\s*(resistance_target|required_garrison_factor|compliance_gain|local_factories|local_manpower|local_resources)\s*=\s*(-?\d+(?:\.\d+)?)", re.M)

_LAWS_CACHE: Dict[str, List[Dict[str, Any]]] = {}


def _extract_brace_block(text: str, start_brace: int) -> str:
    depth = 0
    for idx in range(start_brace, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start_brace : idx + 1]
    return text[start_brace:]


def parse_occupation_laws_file(game_dir: Optional[str]) -> List[Dict[str, Any]]:
    """扫描 `common/occupation_laws/*.txt` 获取全部合法驻军法案定义（兼容 MOD/DLC 扩展文件）。"""
    if not game_dir:
        return []
    cached = _LAWS_CACHE.get(game_dir)
    if cached is not None:
        return [dict(item) for item in cached]
    occ_dir = os.path.join(game_dir, "common", "occupation_laws")
    if not os.path.isdir(occ_dir):
        return []
    txt_files = sorted(
        name for name in os.listdir(occ_dir)
        if name.lower().endswith(".txt") and os.path.isfile(os.path.join(occ_dir, name))
    )
    # 保证原版 occupation_laws.txt 优先解析，再按文件名顺序合并其余 MOD/DLC 定义
    if "occupation_laws.txt" in txt_files:
        txt_files.remove("occupation_laws.txt")
        txt_files.insert(0, "occupation_laws.txt")
    laws_by_key: Dict[str, Dict[str, Any]] = {}
    for fname in txt_files:
        with open(os.path.join(occ_dir, fname), encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
        # 剥离单行 # 注释，避免误匹配示例注释块
        text = "\n".join(line.split("#", 1)[0] for line in raw.splitlines())
        for match in _TOP_LAW_RE.finditer(text):
            key = match.group(1)
            block = _extract_brace_block(text, match.end() - 1)
            if "missing_garrison_law = yes" in block:
                continue
            mods = {m.group(1): float(m.group(2)) for m in _MOD_NUM_RE.finditer(block)}
            laws_by_key[key] = {"key": key, "modifiers": mods}
    laws = list(laws_by_key.values())
    _LAWS_CACHE[game_dir] = laws
    return [dict(item) for item in laws]


def read_default_occupation_law(game: Any, country: Any, sc: Dict[str, int]) -> Optional[str]:
    """从 `CCountry + CO_OCCUPATION_STATUS -> +0x118 -> +0x10` 直读当前默认驻军法案键名。"""
    p = game.p
    occ_ptr = p.u64(country.ptr + sc["CO_OCCUPATION_STATUS"])
    if not occ_ptr:
        return None
    law_ptr = p.u64(occ_ptr + sc["OCC_STATUS_DEFAULT_LAW"])
    if not law_ptr:
        return None
    key = read_stdstring_safe(p, law_ptr + sc["OCC_LAW_KEY"])
    return key or None


def list_occupation_laws(game: Any, tag: Optional[str] = None) -> Dict[str, Any]:
    """返回指定国家当前默认驻军法案及全部可选法案列表。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    current = read_default_occupation_law(game, country, sc)
    laws = parse_occupation_laws_file(find_game_dir(game))
    return {
        "ok": True,
        "tag": eff_tag,
        "current_default_law": current,
        "count": len(laws),
        "laws": laws,
    }


def _validate_law_key(game: Any, law_key: str) -> str:
    key = str(law_key or "").strip()
    if not key:
        return ""
    laws = parse_occupation_laws_file(find_game_dir(game))
    if laws and key not in {row["key"] for row in laws}:
        sample = [row["key"] for row in laws[:10]]
        raise ValueError(f"未知驻军法案 {key!r}，可选示例: {sample}")
    return key


def set_default_occupation_policy(
    game: Any,
    law_key: str,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """修改本国默认驻军法案（`CSetDefaultCountryOccupationPolicyCommand`）。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    key = _validate_law_key(game, law_key)
    if not key:
        raise ValueError("默认驻军法案不能为空")
    before = read_default_occupation_law(game, country, sc)
    spec = resolve_command_spec(game, "CSetDefaultCountryOccupationPolicyCommand", "OCC_SET_DEFAULT", sc)
    writes = [(0x28, "<i", int(country.tag_id))]
    def _verify_default() -> Dict[str, Any]:
        after = read_default_occupation_law(game, country, sc)
        return {"default_law": after, "matched": after == key}

    return dispatch_command(
        game, spec,
        field_writes=writes,
        string_fields=[(0x30, key)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        verify=_verify_default,
        extra_meta={"tag": eff_tag, "before_law": before, "target_law": key},
    )


def set_target_occupation_policy(
    game: Any,
    target_tag: str,
    law_key: str,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """修改对指定被占领国的驻军法案覆写（`law_key=""` 表示清除覆写回到国家默认）。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    tgt_country, tgt_upper = resolve_country(game, target_tag)
    key = _validate_law_key(game, law_key)
    spec = resolve_command_spec(game, "CSetOccupationPolicyCommand", "OCC_SET_TARGET", sc)
    writes = [
        (0x28, "<i", int(country.tag_id)),
        (0x2C, "<i", int(tgt_country.tag_id)),
    ]
    return dispatch_command(
        game, spec,
        field_writes=writes,
        string_fields=[(0x30, key)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "target_tag": tgt_upper, "target_law": key},
    )


def set_state_occupation_policy(
    game: Any,
    state_id: int,
    law_key: str,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """修改单个州的驻军法案覆写（`law_key=""` 表示清除覆写回到上级默认）。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    sid = int(state_id)
    if sid <= 0:
        raise ValueError(f"state_id 必须为正整数: {state_id!r}")
    key = _validate_law_key(game, law_key)
    spec = resolve_command_spec(game, "CSetStateOverrideOccupationPolicyCommand", "OCC_SET_STATE", sc)
    writes = [
        (0x28, "<i", int(country.tag_id)),
        (0x2C, "<i", sid),
    ]
    return dispatch_command(
        game, spec,
        field_writes=writes,
        string_fields=[(0x30, key)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "state_id": sid, "target_law": key},
    )
