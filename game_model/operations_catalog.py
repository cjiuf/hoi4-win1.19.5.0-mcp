# -*- coding: utf-8 -*-
"""秘密行动数据库（`COperationsDatabase`）只读目录枚举与行动名称→整型 ID 自动解析。

经 PE 1.19.5.0 静态反汇编实证（`0x16FBC0` / `0x13A7D0`）：
  - `COperationsDatabase` 单例由 `g.oi.singleton("COperationsDatabase")` 零硬编码定位；
  - `+0x48` (`INTEL_OPDB_BUCKETS`) 为 Robin Hood 哈希桶数组首址，
    `+0x50` count、`+0x54` mask、`+0x58` u8 max_psl；
  - 单桶 stride = `0x38`（`INTEL_OPDB_BUCKET_STRIDE`）：
    * `+0x04` u8 `psl`（> 0 表示有效占用桶）
    * `+0x08` i32 `operation_id`（即 `CCreateOperationCommand+0x2C` 期待的整型 token）
    * `+0x10` u64 `COperation*`
    * `+0x18` `std::string` `operation_key`（如 `"operation_collaboration_government"`）
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

from ._abi_offsets import find_game_dir, load_scalars, read_stdstring_safe

_OP_BLOCK_RE = re.compile(r"^([a-zA-Z0-9_]+)\s*=\s*\{", re.M)
_BUCKET_PSL_OFF = 0x04
_BUCKET_ID_OFF = 0x08
_BUCKET_PTR_OFF = 0x10
_BUCKET_KEY_OFF = 0x18


def _heap_ptr(addr: int) -> bool:
    return 0x10000 < int(addr or 0) < 0x7F0000000000


def _locate_op_db(game: Any) -> int:
    oi = getattr(game, "oi", None)
    if oi is not None and callable(getattr(oi, "singleton", None)):
        try:
            ptr = oi.singleton("COperationsDatabase")
            if _heap_ptr(ptr):
                return int(ptr)
        except (OSError, KeyError, RuntimeError, ValueError, TypeError):
            ptr = 0
    if hasattr(game, "win_scan_class"):
        try:
            hits = game.win_scan_class("COperationsDatabase") or ()
            if hits and _heap_ptr(hits[0]):
                return int(hits[0])
        except (OSError, KeyError, RuntimeError, ValueError, TypeError):
            return 0
    return 0


def read_live_operations_catalog(game: Any) -> List[Dict[str, Any]]:
    """0 注入读取活体 `COperationsDatabase` 哈希表中的全部秘密行动 `{id, key, ptr}`。"""
    proc = getattr(game, "p", None)
    if proc is None:
        return []
    db_ptr = _locate_op_db(game)
    if not _heap_ptr(db_ptr):
        return []

    sc = load_scalars(game)
    buckets_ptr = int(proc.u64(db_ptr + int(sc["INTEL_OPDB_BUCKETS"])))
    count = int(proc.i32(db_ptr + int(sc["INTEL_OPDB_COUNT"])))
    mask = int(proc.i32(db_ptr + int(sc["INTEL_OPDB_MASK"])))
    max_psl = int(proc.u8(db_ptr + int(sc["INTEL_OPDB_MAX_PSL"])))
    stride = int(sc["INTEL_OPDB_BUCKET_STRIDE"])
    if not _heap_ptr(buckets_ptr) or mask < 0 or count <= 0 or count > 2048:
        return []

    total_slots = min(mask + 1 + max(max_psl, 0) + 1, 4096)
    items: List[Dict[str, Any]] = []
    seen_ids = set()
    for i in range(total_slots):
        base = buckets_ptr + i * stride
        psl = int(proc.u8(base + _BUCKET_PSL_OFF))
        if psl == 0:
            continue
        op_id = int(proc.i32(base + _BUCKET_ID_OFF))
        if op_id in seen_ids:
            continue
        key = read_stdstring_safe(proc, base + _BUCKET_KEY_OFF).strip()
        if not key:
            continue
        seen_ids.add(op_id)
        op_ptr = int(proc.u64(base + _BUCKET_PTR_OFF))
        items.append({
            "id": op_id,
            "key": key,
            "ptr": hex(op_ptr) if _heap_ptr(op_ptr) else None,
        })
        if len(items) >= count:
            break
    items.sort(key=lambda r: (r["key"], r["id"]))
    return items


def list_static_operation_keys(game: Any = None) -> List[str]:
    """离线扫描 `common/operations/*.txt` 枚举已知行动键名（仅用于诊断提示）。"""
    gd = find_game_dir(game)
    if not gd:
        return []
    op_dir = os.path.join(gd, "common", "operations")
    if not os.path.isdir(op_dir):
        return []
    keys: List[str] = []
    seen = set()
    for fn in sorted(os.listdir(op_dir)):
        if not fn.endswith(".txt"):
            continue
        fp = os.path.join(op_dir, fn)
        try:
            with open(fp, "r", encoding="utf-8", errors="replace") as fh:
                for m in _OP_BLOCK_RE.finditer(fh.read()):
                    k = m.group(1)
                    if k not in seen:
                        seen.add(k)
                        keys.append(k)
        except OSError:
            continue
    return keys


def resolve_operation_id(
    game: Any,
    operation_spec: Any,
) -> Tuple[Optional[int], Optional[str], List[Dict[str, Any]], Optional[str]]:
    """把行动 ID 或名称解析为 `(operation_id, matched_key, catalog, error)`。

    匹配顺序：
      1. 整型或纯数字字符串 → 直接返回该整型 ID（若活体目录可读则附带反查 key）；
      2. 精确键名（不区分大小写，如 `operation_collaboration_government`）；
      3. 省略 `operation_` 前缀匹配（如 `collaboration_government` / `capture_cipher`）；
      4. 唯一子串匹配（仅在恰好命中 1 个行动时采纳，避免歧义误发）。
    """
    if isinstance(operation_spec, bool) or operation_spec is None:
        return None, None, [], "operation_id 不能为空"

    catalog = read_live_operations_catalog(game)
    id_to_key = {int(r["id"]): str(r["key"]) for r in catalog}

    if isinstance(operation_spec, int):
        return int(operation_spec), id_to_key.get(int(operation_spec)), catalog, None

    raw = str(operation_spec).strip()
    if not raw:
        return None, None, catalog, "operation_id 不能为空字符串"
    if raw.lstrip("+-").isdigit():
        oid = int(raw)
        return oid, id_to_key.get(oid), catalog, None

    if not catalog:
        return None, None, [], (
            "无法读取活内存 COperationsDatabase 将行动名称 %r 解析为整型 operation_id"
            % (raw,)
        )

    want = raw.lower()
    want_prefixed = want if want.startswith("operation_") else ("operation_" + want)
    by_lower = {str(r["key"]).lower(): r for r in catalog}

    for candidate in (want, want_prefixed):
        hit = by_lower.get(candidate)
        if hit is not None:
            return int(hit["id"]), str(hit["key"]), catalog, None

    sub_hits = [r for r in catalog if want in str(r["key"]).lower()]
    if len(sub_hits) == 1:
        return int(sub_hits[0]["id"]), str(sub_hits[0]["key"]), catalog, None
    if len(sub_hits) > 1:
        names = [str(r["key"]) for r in sub_hits[:8]]
        return None, None, catalog, (
            "行动名称 %r 存在多个模糊匹配: %s，请使用完整脚本键名" % (raw, ", ".join(names))
        )
    return None, None, catalog, (
        "在 COperationsDatabase (%d 项) 中未找到行动 %r" % (len(catalog), raw)
    )


def resolve_operation_or_error(
    game: Any,
    operation_spec: Any,
    fallback_known: Optional[List[str]] = None,
) -> Tuple[Optional[int], Optional[str], Optional[Dict[str, Any]]]:
    """解析行动 ID 或名称；失败时直接返回结构化错误 dict，供上层命令复用。"""
    oid, key, catalog, err = resolve_operation_id(game, operation_spec)
    if oid is not None:
        return oid, key, None
    return None, None, {
        "ok": False,
        "blocked_by": "operation_id_required",
        "error": err or ("请传入有效行动名或整型 operation_id: %r" % (operation_spec,)),
        "known_operations": [r["key"] for r in catalog] if catalog else list(fallback_known or ()),
    }
