# -*- coding: utf-8 -*-
"""战区微操共享基础层：门面猴补丁透传、止损缓存容器注册与通用小工具。"""
from __future__ import annotations

import sys
from typing import Any

import session_state as _SS

from ._path_graph import (
    _alloc_errbuf as _orig_alloc_errbuf,
    _reset_errbuf as _orig_reset_errbuf,
)

# 跨 tick 战损记录缓存（与 session_state 同对象绑定，切换存档/进程时自动清空）
_DMG_HISTORY = {}          # (pid, division ptr) -> (org_damage, raw_date)
_ENEMY_DMG_HISTORY = {}    # (pid, province) -> (enemy org_damage, raw_date)
_SS.register_cache("movemicro._DMG_HISTORY", container=_DMG_HISTORY)
_SS.register_cache("movemicro._ENEMY_DMG_HISTORY", container=_ENEMY_DMG_HISTORY)


def _tac_hook(name: str, default: Any) -> Any:
    """优先从已加载的 micro.tactics 门面模块读取符号，兼容双路径导入并透传 monkey-patch。"""
    for mod_name in (
        f"{__package__}.tactics",
        "micro.tactics",
        "calling.micro.tactics",
    ):
        mod = sys.modules.get(mod_name)
        val = getattr(mod, name, default) if mod is not None else default
        if val is not default:
            return val
    return default


def _prepare_errbuf(g, dry_run: bool, reset: bool = True):
    """按干跑开关分配并按需重置移动发令错误缓冲区。"""
    if dry_run:
        return None
    alloc_fn = _tac_hook("_alloc_errbuf", _orig_alloc_errbuf)
    errbuf = alloc_fn(g)
    if reset and errbuf is not None:
        reset_fn = _tac_hook("_reset_errbuf", _orig_reset_errbuf)
        reset_fn(g.p, errbuf)
    return errbuf


def _div_strength_score(row: dict) -> float:
    """按组织度 60% + 编制 40% 生成升序排序键（值越小战力越强）。"""
    return -(row["org_pct"] * 0.6 + row["str_pct"] * 0.4)


def _effective_tile_count(st: dict, prov: int) -> int:
    """计算省份当前有效守军数：至少有 1 师在位/在途时才计入正向外进攻的师。"""
    stay_in = st["staying"].get(prov, 0) + st["incoming"].get(prov, 0)
    atk_out = st.get("attacking_from", {}).get(prov, 0)
    return (stay_in + atk_out) if stay_in >= 1 else stay_in
