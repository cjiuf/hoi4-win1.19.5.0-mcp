# -*- coding: utf-8 -*-
"""空降与海狮突击状态机共享常量、状态文件路径解析、持久化读写与通用轻量辅助。"""
from __future__ import annotations

import json
import os
import threading
from typing import Any, Dict, Optional

import session_state as _SS
from session_state import make_facade_hook as _mk_facade_hook
psm_hook = _mk_facade_hook(("paradrop_sm", "calling.paradrop_sm"))
PARADROP_SM_PATH = _SS.state_path("paradrop_assault.json")
COASTAL_SM_PATH = _SS.state_path("coastal_assault.json")
DEFAULT_MIN_AIR_SUPERIORITY = 0.70
DEFAULT_MIN_TRANSPORT_PLANES = 50
DEFAULT_MIN_NAVAL_SUPREMACY = 0.50
_FIGHTER_KEYS = ("fighter", "heavy_fighter", "interceptor", "cv_fighter")
Tuple_Or_None = Optional[Dict[str, Any]]

_STATE_LOCK = threading.RLock()


def _path(state_path: Optional[str] = None) -> str:
    """解析空降突袭状态文件路径（支持门面覆写 PARADROP_SM_PATH）。"""
    return state_path or psm_hook("PARADROP_SM_PATH", PARADROP_SM_PATH)


def _coastal_path(state_path: Optional[str] = None) -> str:
    """解析海狮联合突击状态文件路径（支持门面覆写 COASTAL_SM_PATH）。"""
    return state_path or psm_hook("COASTAL_SM_PATH", COASTAL_SM_PATH)


def _tag_of(g: Any, tag: Optional[str] = None) -> str:
    """解析规范化国家 TAG，缺失时安全回落为 PLAYER。"""
    if tag:
        return str(tag).upper()
    if g is not None:
        try:
            t = g.player_tag()
            if t:
                return str(t).upper()
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('paradrop_sub.state_io._tag_of', _diag_e)
    return "PLAYER"


def _load_state(state_path: Optional[str] = None) -> Dict[str, Any]:
    """线程安全地从磁盘读取状态机 JSON 文件，异常或缺失时返回空任务表。"""
    p = psm_hook("_path", _path)(state_path)
    with _STATE_LOCK:
        try:
            if os.path.exists(p):
                with open(p, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                if isinstance(data, dict):
                    data.setdefault("tasks", {})
                    return data
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('paradrop_sub.state_io._load_state', _diag_e)
    return {"tasks": {}}


def _save_state(state: Dict[str, Any], state_path: Optional[str] = None) -> None:
    """线程安全地以临时文件 + os.replace 原子落盘写入状态机 JSON。"""
    p = psm_hook("_path", _path)(state_path)
    with _STATE_LOCK:
        _SS.ensure_parent(p)
        tmp = "%s.tmp.%d.%d" % (p, os.getpid(), threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, p)


def _has_armed_in_path(path: str, tag: Optional[str]) -> bool:
    """针对指定状态文件路径执行 O(1) 纯本地 ARMED 状态检测。"""
    if not os.path.exists(path):
        return False
    st = psm_hook("_load_state", _load_state)(path)
    tasks = st.get("tasks") or {}
    if tag:
        t = tasks.get(str(tag).upper())
        return bool(isinstance(t, dict) and t.get("status") == "ARMED")
    return any(isinstance(t, dict) and t.get("status") == "ARMED" for t in tasks.values())


def has_armed_task(tag: Optional[str] = None, *, state_path: Optional[str] = None) -> bool:
    """O(1) 快速纯本地检查是否存在 ARMED 待命空降任务（0 内存读）。"""
    p = psm_hook("_path", _path)(state_path)
    return _has_armed_in_path(p, tag)


def has_armed_coastal_task(tag: Optional[str] = None, *, state_path: Optional[str] = None) -> bool:
    """O(1) 快速纯本地检查是否存在 ARMED 待命海狮联合突击任务（0 内存读）。"""
    p = psm_hook("_coastal_path", _coastal_path)(state_path)
    return _has_armed_in_path(p, tag)


def _parse_orders_group_int(orders_group: Any) -> Optional[int]:
    """将十六进制字符串或整数形式的集团军指针解析为整数，失败返回 None。"""
    try:
        return int(orders_group, 16) if isinstance(orders_group, str) else int(orders_group)
    except Exception:
        return None


def _format_orders_group(orders_group: Any) -> str:
    """将集团军标识统一格式化为非空字符串（整数转十六进制文本）。"""
    return hex(orders_group) if isinstance(orders_group, int) else str(orders_group or "").strip()
