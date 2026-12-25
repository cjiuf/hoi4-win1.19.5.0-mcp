# -*- coding: utf-8 -*-
"""前线战区指令共享基础层：缓存容器注册、门面猴补丁透传钩子与通用辅助。"""
from __future__ import annotations

import gc
import sys
from typing import Any

import session_state as _SS

# 周期性 GC 计数器与纯矛头模式节流状态（原位注册至 session_state，确保切档/重启时统一清空）
_TICK_COUNT = {"n": 0}
_SPEARHEAD_TICK_STATE = {}  # (pid, enemy_tag) -> {"raw": int|None, "wall_ts": float}
_SS.register_cache("directives._SPEARHEAD_TICK_STATE", container=_SPEARHEAD_TICK_STATE)


def _dir_hook(name: str, default: Any) -> Any:
    """优先从已加载的 directives / movemicro 门面读取符号，确保测试 monkey-patch 自动透传。"""
    for mod_name in (
        f"{__package__}.directives",
        "micro.directives",
        "calling.micro.directives",
        "movemicro",
        "calling.movemicro",
    ):
        mod = sys.modules.get(mod_name)
        val = getattr(mod, name, default) if mod is not None else default
        if val is not default:
            return val
    return default


def _bump_tick_gc() -> None:
    """每完成 10 次前线 tick 执行一次完整 GC，防止长跑中省份大字典堆积导致内存膨胀。"""
    _TICK_COUNT["n"] = _TICK_COUNT.get("n", 0) + 1
    if _TICK_COUNT["n"] % 10 == 0:
        gc.collect()


def _game_pid(g) -> Any:
    """安全读取 Game 实例当前绑定的游戏进程 PID（缺失时返回 None）。"""
    return getattr(getattr(g, "p", None), "pid", None)


def _err_text(exc: Exception) -> str:
    """将异常格式化为统一的 `异常类名: 消息` 诊断文本。"""
    return "%s: %s" % (type(exc).__name__, exc)


def _is_game_paused(g, default: bool = False) -> bool:
    """查询游戏是否处于暂停态；若 session 探测异常则返回指定默认值。"""
    try:
        import session as _sess
        return bool(_sess.is_paused(g))
    except Exception:
        return default
