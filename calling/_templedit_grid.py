"""HOI4 编制网格（列优先 `col * rows + row`）兵种组归列与团级支援连辅助模块。

PE 1.19.5.0 活档实证：
  - `CDivisionTemplateData + 0x48` (`live + 0x60`) 为作战营列优先数组，索引 = `col * rows + row`。
  - `CDivisionTemplateData + 0x68` (`live + 0x80`) 为师级支援连数组 (`dims=(1, 5)`)。
  - `CDivisionTemplateData + 0x88` (`live + 0xA0`, `cmd + 0xB0`) 为团级支援连数组 (`dims=(5, 1)`)。
  - `CSubUnitDefinition + 0x5A4` 为 `group` token ID（如 `infantry=10113`、`mobile=29151`、
    `combat_support=29161`、`mobile_combat_support=29167`、`armor=12165`、
    `armor_combat_support=29312`、`support=12188`）。
  - 引擎 `CUpdateDivisionTemplateCommand::CanExecute` 不拦截跨兵种组混列、锁定槽写入与
    团级支援连超过 5 槽的溢出，因此工具侧必须在发令前严格校验。
"""
from __future__ import annotations

import gzip
import json
import os
import struct
from typing import Any, Dict, List, Optional, Tuple

SUBUNIT_GROUP_TOKEN_OFF = 0x5A4
SUPPORT_GROUP_TOKEN = 12188
DEFAULT_SAFE_ROWS = 3

PE_DATA_OFF = 0x28
PE_LIVE_REG_SUPP = 0xA8
PE_REG_SUPP_OBJ = PE_DATA_OFF + 0x88  # 0xB0

_RESOLVED_SUPPORT_TOKEN: Optional[int] = None


def resolve_support_group_token() -> int:
    """优先从 `calling/tokens.json.gz` 动态解析 `'support'` token ID，缺失时回退默认值。"""
    global _RESOLVED_SUPPORT_TOKEN
    if _RESOLVED_SUPPORT_TOKEN is not None:
        return _RESOLVED_SUPPORT_TOKEN
    tok_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tokens.json.gz")
    if os.path.isfile(tok_path):
        try:
            with gzip.open(tok_path, "rt", encoding="utf-8") as fh:
                data = json.load(fh)
            mapping = data.get("v") if isinstance(data, dict) and isinstance(data.get("v"), dict) else data
            if isinstance(mapping, dict):
                for k, v in mapping.items():
                    if v == "support" and str(k).isdigit():
                        _RESOLVED_SUPPORT_TOKEN = int(k)
                        return _RESOLVED_SUPPORT_TOKEN
        except (OSError, ValueError, TypeError):
            pass
    _RESOLVED_SUPPORT_TOKEN = SUPPORT_GROUP_TOKEN
    return _RESOLVED_SUPPORT_TOKEN


def subunit_group(p: Any, ptr: int) -> Optional[int]:
    """读取 `CSubUnitDefinition+0x5A4` 的兵种组 token；离线 mock 或异常时返回 None。"""
    if p is None or not ptr or ptr <= 0x10000:
        return None
    try:
        v = int(p.i32(int(ptr) + SUBUNIT_GROUP_TOKEN_OFF))
        return v if v > 0 else None
    except Exception:
        return None


def _col_group(p: Any, slots: List[int], names: List[str], col: int, rows: int) -> Optional[int]:
    """返回该列首个非空营的兵种组 token；空列返回 -1；无法识别返回 None。"""
    base = col * rows
    end = min(len(slots), base + rows)
    for idx in range(base, end):
        if names[idx]:
            return subunit_group(p, slots[idx])
    return -1


def _ensure_slot_len(slots: List[int], names: List[str], target_idx: int, max_len: int, null_ptr: int) -> bool:
    if target_idx >= max_len or (len(slots) < target_idx and not null_ptr):
        return False
    while len(slots) <= target_idx:
        slots.append(null_ptr)
        names.append("")
    return True


def _place_pass(
    p: Any,
    slots: List[int],
    names: List[str],
    ptr: int,
    nm: str,
    left: int,
    null_ptr: int,
    want_grp: int,
    cols: int,
    rows: int,
    col_match: str,
    row_lo: int,
    row_hi: int,
) -> int:
    max_len = cols * rows
    for c in range(cols):
        if left <= 0:
            break
        cg = _col_group(p, slots, names, c, rows)
        if col_match == "same" and cg != want_grp:
            continue
        if col_match == "empty" and cg != -1:
            continue
        for r in range(row_lo, row_hi):
            if left <= 0:
                break
            idx = c * rows + r
            if idx < len(names) and names[idx]:
                continue
            if idx >= len(names) and not _ensure_slot_len(slots, names, idx, max_len, null_ptr):
                break
            slots[idx], names[idx] = ptr, nm
            left -= 1
    return left


def _place_without_group(
    slots: List[int],
    names: List[str],
    ptr: int,
    nm: str,
    need: int,
    cols: int,
    rows: int,
) -> Tuple[List[int], List[str]]:
    max_len = cols * rows
    free = [i for i, n in enumerate(names) if not n]
    for i in free[:need]:
        slots[i], names[i] = ptr, nm
    rem = need - len(free[:need])
    if rem > 0:
        if len(slots) + rem > max_len:
            raise ValueError("line battalion slots full (%dx%d=%d, cannot add %d %r)" % (cols, rows, max_len, rem, nm))
        slots.extend([ptr] * rem)
        names.extend([nm] * rem)
    return slots, names


def place_line_battalions(
    p: Any,
    slots: List[int],
    names: List[str],
    ptr: int,
    nm: str,
    need: int,
    null_ptr: int,
    dims: Tuple[int, int] = (5, 5),
) -> Tuple[List[int], List[str]]:
    """按列优先与 `group` 同组归列规则插入 `need` 个 `line` 作战营，满格或禁混列时抛 ValueError。"""
    if need <= 0:
        return slots, names
    cols = max(1, int(dims[0] or 5))
    rows = max(1, int(dims[1] or 5))
    want_grp = subunit_group(p, ptr)
    if want_grp is None:
        return _place_without_group(slots, names, ptr, nm, need, cols, rows)

    safe_rows = min(rows, DEFAULT_SAFE_ROWS)
    for cm, rlo, rhi in (
        ("same", 0, safe_rows),
        ("empty", 0, safe_rows),
        ("same", safe_rows, rows),
        ("empty", safe_rows, rows),
    ):
        need = _place_pass(p, slots, names, ptr, nm, need, null_ptr, want_grp, cols, rows, cm, rlo, rhi)
        if need <= 0:
            break
    if need > 0:
        if not null_ptr:
            raise ValueError("cannot place %d %r without null_ptr placeholder (would mix subunit groups)" % (need, nm))
        raise ValueError("line battalion slots full (%dx%d=%d, %d %r unplaced)" % (cols, rows, cols * rows, need, nm))
    while names and not names[-1]:
        slots.pop()
        names.pop()
    return slots, names


def place_line_battalions_checked(
    p: Any,
    slots: List[int],
    names: List[str],
    ptr: int,
    nm: str,
    need: int,
    null_ptr: int,
    dims: Tuple[int, int] = (5, 5),
) -> Tuple[Optional[List[int]], Optional[List[str]], Optional[str]]:
    """带错误返回的 `place_line_battalions` 包装，供 `_pe_plan` 零异常分支直接校验。"""
    try:
        out_s, out_n = place_line_battalions(p, slots, names, ptr, nm, need, null_ptr, dims)
        return out_s, out_n, None
    except ValueError as exc:
        return None, None, str(exc)


def apply_slot_addition(
    g: Any,
    label: str,
    arr: Dict[str, Any],
    slots: List[int],
    names: List[str],
    ptr: int,
    nm: str,
    need: int,
    null_ptr: int,
    max_supp_slots: int,
) -> Tuple[Optional[List[int]], Optional[List[str]], Optional[str]]:
    """为编制编辑执行单个兵种的新增槽位填充与容量校验，返回 `(slots, names, err)`。"""
    if label == "support":
        non_empty = sum(1 for n in names if n)
        if non_empty + need > max_supp_slots:
            return None, None, (
                "support company slots full (%d/%d, cannot add %d %r): "
                "remove an existing support company first (e.g. pass '<existing>': 0 in the same edit)"
                % (non_empty, max_supp_slots, need, nm)
            )
        free = [i for i, n in enumerate(names) if not n]
        for i in free[:need]:
            slots[i], names[i] = ptr, nm
        if need > len(free):
            slots.extend([ptr] * (need - len(free)))
            names.extend([nm] * (need - len(free)))
        return slots, names, None
    return place_line_battalions_checked(
        getattr(g, "p", None), slots, names, ptr, nm, need, null_ptr, arr.get("dims") or (5, 5),
    )


def read_regimental_array(p: Any, t: int, name_fn: Any) -> Dict[str, Any]:
    """读取活体模板 `live+0xA0` (`data+0x88`) 的团级支援连网格；不可读时返回空结构。"""
    try:
        dims = struct.unpack("<HH", p.read(t + PE_LIVE_REG_SUPP - 8, 4))
        data, cap, size = struct.unpack("<Qii", p.read(t + PE_LIVE_REG_SUPP, 16))
        if not (data > 0x10000 and 0 <= size <= 20):
            return {"data": 0, "cap": 0, "size": 0, "dims": dims, "ptrs": [], "names": []}
        ptrs = [p.u64(data + 8 * k) for k in range(size)]
        return {
            "data": data, "cap": cap, "size": size, "dims": dims,
            "ptrs": ptrs, "names": [name_fn(p, e) for e in ptrs],
        }
    except Exception:
        return {"data": 0, "cap": 0, "size": 0, "dims": (0, 0), "ptrs": [], "names": []}


def _apply_reg_removals(slots: List[int], names: List[str], want: Dict[str, int], null_ptr: int) -> None:
    """按逆序或空占位符移除多余的团级支援连，为满槽替换释放空位。"""
    for nm, w in want.items():
        cur = [i for i, n in enumerate(names) if n == nm]
        to_drop = cur[w:]
        if not to_drop:
            continue
        if not null_ptr:
            for i in reversed(to_drop):
                slots.pop(i)
                names.pop(i)
        else:
            for i in to_drop:
                slots[i] = null_ptr
                names[i] = ""


def plan_regimental_support(
    p: Any,
    arr: Dict[str, Any],
    counts: Optional[Dict[str, int]],
    pool: Dict[str, int],
    tag: Optional[str] = None,
) -> Tuple[Optional[List[int]], Any]:
    """规划团级支援连增量修改，强校验网格容量 (`dims[0]*dims[1]`) 与支援组。"""
    if not counts:
        return None, None
    dims = arr.get("dims") or (5, 1)
    max_slots = int(dims[0] or 0) * int(dims[1] or 0)
    if max_slots <= 0:
        return None, "template has no regimental support slots (dims=%r)" % (dims,)
    max_slots = min(max_slots, 5) if max_slots > 10 else max_slots

    by_name = {nm: e for e, nm in zip(arr.get("ptrs") or (), arr.get("names") or ()) if nm}
    null_ptr = next((e for e, nm in zip(arr.get("ptrs") or (), arr.get("names") or ()) if not nm), 0)
    slots = list(arr.get("ptrs") or ())
    names = list(arr.get("names") or ())

    want: Dict[str, int] = {}
    for nm, cnt in counts.items():
        try:
            c = int(cnt)
        except (TypeError, ValueError):
            return None, "count for %r is not a number" % nm
        if not (0 <= c <= max_slots):
            return None, "count for %r out of range (0..%d)" % (nm, max_slots)
        want[nm] = c

    _apply_reg_removals(slots, names, want, null_ptr)

    for nm, w in want.items():
        need = w - names.count(nm)
        if need <= 0:
            continue
        ptr = by_name.get(nm) or pool.get(nm)
        if not ptr:
            return None, "regimental support %r not unlocked by %s" % (nm, tag or "player")
        grp = subunit_group(p, ptr)
        supp_tok = resolve_support_group_token()
        if grp is not None and grp != supp_tok:
            return None, "subunit %r is not in support group (group_token=%d, expected=%d)" % (nm, grp, supp_tok)
        non_empty = sum(1 for n in names if n)
        if non_empty + need > max_slots:
            return None, "regimental support slots full (%d/%d, cannot add %d %r)" % (non_empty, max_slots, need, nm)
        free = [i for i, n in enumerate(names) if not n]
        for i in free[:need]:
            slots[i], names[i] = ptr, nm
        rem = need - len(free[:need])
        if rem > 0:
            slots.extend([ptr] * rem)
            names.extend([nm] * rem)

    info = {
        "before": list(arr.get("names") or ()), "after": names,
        "size": len(slots), "before_size": int(arr.get("size") or 0),
        "counts": want, "max_slots": max_slots,
    }
    return slots, info


def apply_regimental_to_blob(g: Any, cmdwin: Any, blob: bytearray, reg_slots: Optional[List[int]]) -> None:
    """将规划好的团级支援连指针数组写入 `CUpdateDivisionTemplateCommand + 0xB0`。"""
    if reg_slots is None:
        return
    p = g.p
    buf = cmdwin.alloc(g, 8 * len(reg_slots) + 16)
    p.write(buf, b"".join(struct.pack("<Q", int(e)) for e in reg_slots))
    struct.pack_into("<Qii", blob, PE_REG_SUPP_OBJ + 8, buf, len(reg_slots), len(reg_slots))
