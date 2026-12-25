# -*- coding: utf-8 -*-
"""全量游戏 localisation/*.yml 懒加载缓存（L1 纯叶节点，供 events_sub 与 statemeta 共用）。"""
from __future__ import annotations

import os
import re

import session_state as _SS

_LOC_LINE_RE = re.compile(r'^\s*([A-Za-z0-9_.\-]+):\d*\s*"((?:[^"\\]|\\.)*)"\s*(?:#.*)?$')

# 进程内全量本地化键表（与原 events_win._FULL_LOC_CACHE 保持同一字典对象引用）
_FULL_LOC_CACHE = {}
_SS.register_cache("events_win._FULL_LOC_CACHE", container=_FULL_LOC_CACHE)


def scan_loc_dir(sub, idx):
    """扫描单个 localisation 目录中的 `.yml` 文件并写入键值表。"""
    if not os.path.isdir(sub):
        return
    for fn in sorted(os.listdir(sub)):
        if not fn.lower().endswith(".yml"):
            continue
        try:
            with open(os.path.join(sub, fn), encoding="utf-8-sig", errors="replace") as fh:
                for ln in fh:
                    m = _LOC_LINE_RE.match(ln)
                    if m:
                        idx[m.group(1)] = m.group(2).replace('\\"', '"')
        except OSError:
            continue


def load_full_loc(lg):
    """懒加载游戏目录 localisation/<lang>/*.yml 全量本地化键表（首次约 0.25s，内存常驻）。"""
    if lg in _FULL_LOC_CACHE:
        return _FULL_LOC_CACHE[lg]
    idx = {}
    try:
        import config as _cfg
        gd = _cfg.game_dir(required=False)
        if gd:
            lsub = "simp_chinese" if lg == "zh" else "english"
            ldir = os.path.join(gd, "localisation", lsub)
            for sub in (ldir, os.path.join(ldir, "replace")):
                scan_loc_dir(sub, idx)
    except Exception:
        idx = {}
    _FULL_LOC_CACHE[lg] = idx
    return idx
