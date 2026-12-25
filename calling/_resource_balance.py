# -*- coding: utf-8 -*-
"""战略资源实时账本读取辅助（从 CResourceManager 直读进口/可用/消耗/真实缺额）。"""
from __future__ import annotations

from typing import Any, Dict, Iterable, Optional

import offsets as O
import offsets_win as _OW


def read_resource_ledger(
    p: Any,
    res_mgr_ptr: int,
    resource_names: Iterable[str],
) -> Optional[Dict[str, Any]]:
    """O(1) 读取 CResourceManager 的实时进口、扣出口后可用、产线消耗与真实净结余。

    说明：
      - `RES_IMPORTS_ARRAY (+0x1C0)`: 实际到货的贸易进口量（含封锁折损）。
      - `RES_AVAILABLE_ARRAY (+0x270)`: 贸易法留用 + 到货进口后的真正可用总量。
      - `RES_CONSUMPTION_ARRAY (+0x3D0)`: 引擎存储为负值的产线/船坞消耗。
      - `balance = available - consumption`；`shortages` 仅包含 `balance < 0` 的缺额资源。
    若进程或假对象不支持对应偏移读取，返回 `None` 供上层优雅降级。
    """
    if not res_mgr_ptr:
        return None
    names = tuple(resource_names)
    stride = int(_OW.RES_STRIDE)
    fixed = float(O.FIXED)
    imp_off = int(_OW.RES_IMPORTS_ARRAY)
    avail_off = int(_OW.RES_AVAILABLE_ARRAY)
    cons_off = int(_OW.RES_CONSUMPTION_ARRAY)

    imports_live: Dict[str, float] = {}
    available: Dict[str, float] = {}
    consumption: Dict[str, float] = {}
    balance: Dict[str, float] = {}
    shortages: Dict[str, float] = {}

    try:
        for i, nm in enumerate(names):
            delta = i * stride
            imp_v = round(p.i64(res_mgr_ptr + imp_off + delta) / fixed, 2)
            av_v = round(p.i64(res_mgr_ptr + avail_off + delta) / fixed, 2)
            raw_c = p.i64(res_mgr_ptr + cons_off + delta) / fixed
            # 引擎存储消耗为非正数；异常正值视为伪造/未对齐布局，拒绝伪报缺额
            if raw_c > 0.01 or abs(av_v) > 1e7 or abs(raw_c) > 1e7 or abs(imp_v) > 1e7:
                return None
            co_v = round(-raw_c, 2) or 0.0
            bal_v = round(av_v - co_v, 2) or 0.0
            imports_live[nm] = imp_v
            available[nm] = av_v
            consumption[nm] = co_v
            balance[nm] = bal_v
            if bal_v < 0.0:
                shortages[nm] = bal_v
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None

    return {
        "imports_live": imports_live,
        "available": available,
        "consumption": consumption,
        "balance": balance,
        "shortages": shortages,
        "has_shortage": bool(shortages),
        "balance_source": "engine_resource_manager",
    }


def is_cg_bound_construction(cons_rows: Iterable[Dict[str, Any]], civ: int) -> bool:
    """判断建造低民工投入是否源于消费品受限，而非后期满槽/前置项卡死。

    引擎按自上而下每项上限 15 座贪心分配建造民工：
    - 若出现前置 0 厂/未满项后仍有项获得民工，或任一项标记 `stalled`，判定为异常卡死（False）；
    - 若全部队列均打满 15 厂，或恰好有 1 条未满 15 厂尾项吃干剩余可用民工，判定为消费品受限（True）；
    - 若可用民工恰为 15 整数倍（全满项后接 0 厂项），要求已投民工 >= 30、满厂项 >= 2 且占比 >= 25%，
      防止大后期 200+ 民工仅 2 项在建、后续大量满槽/受损项停摆时漏报 `CONSTRUCTION_STALLED`。
    """
    rows = list(cons_rows or ())
    if not rows:
        return False
    facs = [int(r.get("factories") or 0) for r in rows]
    assigned = sum(facs)
    if assigned <= 0 or any(bool(r.get("stalled")) for r in rows):
        return False
    seen_non_full = False
    partial_cnt = 0
    full_cnt = 0
    for f in facs:
        if seen_non_full and f > 0:
            return False
        if f >= 15:
            full_cnt += 1
        elif f > 0:
            partial_cnt += 1
            seen_non_full = True
        else:
            seen_non_full = True
    if full_cnt == len(facs) or partial_cnt == 1:
        return True
    return assigned >= 30 and full_cnt >= 2 and assigned * 4 >= int(civ)
