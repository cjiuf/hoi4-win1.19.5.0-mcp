# -*- coding: utf-8 -*-
"""活体 RTTI 运行时指针探测器（1ms 免疫结构体字段增删漂移）。

原理：
  对单个运行中的宿主对象（如 `CCountry` / `CGameState`）按 8 字节步长纯只读扫描：
    - `kind="ptr"`：若 `*(obj + off)` 指向堆对象且其首 8 字节 vptr 命中目标 RTTI 类，自动锁定偏移；
    - `kind="array"`：若 `(obj + off)` 构成合法 `CPdxArray<T*>`（`0 < size <= cap`），且首元素
      指针的 vptr 命中目标 RTTI 类，自动锁定数组偏移；
    - `kind="inline"`：若 `(obj + off)` 自身即匹配目标 RTTI 类 vptr（内嵌子对象，如 `CCountryManpower`）。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

_MIN_HEAP_PTR = 0x10000
_MAX_USER_PTR = 0x7FFFFFFFFFFF


@dataclass(frozen=True)
class LivePtrRule:
    """单条活体 RTTI 指针探测声明。"""

    name: str
    owner_class: str
    target_class: str
    kind: str = "ptr"  # "ptr" | "array" | "inline"
    scan_end: int = 0x1800
    occurrence: int = 0  # 若同类型出现多次，取第几个命中（0 起算）


def _is_user_ptr(val: int) -> bool:
    return _MIN_HEAP_PTR <= val <= _MAX_USER_PTR


def _build_vt_index(
    vtables: Dict[str, List[int]],
    image_base: int,
    wanted_classes: Set[str],
) -> Dict[int, str]:
    """构建绝对 vtable 地址 -> 类名 的 O(1) 查表字典。"""
    vt_abs_to_cls: Dict[int, str] = {}
    for cls in wanted_classes:
        for rva in vtables.get(cls, ()):
            vt_abs_to_cls[image_base + int(rva)] = cls
    return vt_abs_to_cls


def _read_u64_safe(proc: Any, addr: int) -> Optional[int]:
    try:
        return int(proc.u64(addr))
    except Exception:
        return None


def _probe_single_slot(
    proc: Any,
    buf: bytes,
    off: int,
    vt_abs_to_cls: Dict[int, str],
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """探测单个 8 字节槽位：返回 (inline_cls, ptr_cls, array_cls)。"""
    val = struct.unpack_from("<Q", buf, off)[0]
    inline_cls = vt_abs_to_cls.get(val)
    if not _is_user_ptr(val):
        return inline_cls, None, None

    # 1. 尝试按直接对象指针解引用 vptr
    vptr = _read_u64_safe(proc, val)
    ptr_cls = vt_abs_to_cls.get(vptr) if vptr is not None else None

    # 2. 尝试按 CPdxArray<T*> 解析（+0x00 data, +0x08 cap, +0x0C size）
    array_cls: Optional[str] = None
    if off + 0x10 <= len(buf):
        cap, size = struct.unpack_from("<ii", buf, off + 0x08)
        if 0 < size <= cap <= 200000:
            elem0 = _read_u64_safe(proc, val)
            if elem0 is not None and _is_user_ptr(elem0):
                evptr = _read_u64_safe(proc, elem0)
                if evptr is not None:
                    array_cls = vt_abs_to_cls.get(evptr)
    return inline_cls, ptr_cls, array_cls


def probe_live_object(
    proc: Any,
    obj_addr: int,
    rules: Iterable[LivePtrRule],
    vtables: Dict[str, List[int]],
    image_base: Optional[int] = None,
) -> Dict[str, int]:
    """对单个活体对象批量执行 RTTI 指针/数组探测，返回 {常量名: 偏移量}。"""
    rule_list = list(rules)
    if not rule_list or not _is_user_ptr(obj_addr):
        return {}

    base = int(proc.base if image_base is None else image_base)
    max_end = max(r.scan_end for r in rule_list)
    try:
        buf = proc.read(obj_addr, max_end)
    except Exception:
        return {}

    wanted = {r.target_class for r in rule_list}
    vt_idx = _build_vt_index(vtables, base, wanted)
    if not vt_idx:
        return {}

    # 单趟扫表，按 (kind, target_class) 收集全部命中的偏移列表
    hits: Dict[Tuple[str, str], List[int]] = {}
    for off in range(0, len(buf) - 7, 8):
        inl, ptr, arr = _probe_single_slot(proc, buf, off, vt_idx)
        if inl:
            hits.setdefault(("inline", inl), []).append(off)
        if ptr:
            hits.setdefault(("ptr", ptr), []).append(off)
        if arr:
            hits.setdefault(("array", arr), []).append(off)

    resolved: Dict[str, int] = {}
    for rule in rule_list:
        cands = [o for o in hits.get((rule.kind, rule.target_class), ()) if o < rule.scan_end]
        if rule.occurrence < len(cands):
            resolved[rule.name] = cands[rule.occurrence]
    return resolved
