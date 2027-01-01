# -*- coding: utf-8 -*-
"""前线战区指令 JSON 持久化与时钟辅助函数（底层共享模块，打破 micro 三角循环）。"""
from __future__ import annotations

import json as _json
import os as _os
import sys
import threading as _threading
import time

import session_state as _SS

FRONT_STATE_PATH = _SS.state_path(_SS.FRONT_DIRECTIVES_NAME)
FRONT_STANCES = ("prepare", "hold", "balanced_attack", "blitzkrieg")
TICK_HOURS = 24
_STATE_LOCK = _threading.RLock()


def _front_state_path() -> str:
    """优先使用 movemicro 门面上可能被测试覆写的 FRONT_STATE_PATH。"""
    mod = sys.modules.get("movemicro")
    return getattr(mod, "FRONT_STATE_PATH", FRONT_STATE_PATH) if mod is not None else FRONT_STATE_PATH


def _load_front_state():
    with _STATE_LOCK:
        try:
            with open(_front_state_path(), encoding="utf-8") as fh:
                st = _json.load(fh)
            if isinstance(st, dict) and isinstance(st.get("directives"), dict):
                return st
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('micro.state_io._load_front_state', _diag_e)
        return {"directives": {}}


def _save_front_state(st):
    with _STATE_LOCK:
        path = _front_state_path()
        _SS.ensure_parent(path)
        tmp = "%s.%d.%d.tmp" % (path, _os.getpid(), _threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as fh:
            _json.dump(st, fh, ensure_ascii=False, indent=1)
        for _attempt in range(3):
            try:
                _os.replace(tmp, path)
                break
            except PermissionError:
                time.sleep(0.05)


def _merge_save_front_state(updated_directives):
    """将运行期 tick 更新合并写回磁盘上的 front_directives.json，避免并发写丢失。"""
    with _STATE_LOCK:
        path = _front_state_path()
        cur = {"directives": {}}
        if _os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    d = _json.load(fh)
                    if isinstance(d, dict) and isinstance(d.get("directives"), dict):
                        cur = d
            except Exception as _diag_e:
                import diag as _diag; _diag.warn('micro.state_io._merge_save_front_state', _diag_e)
        for k, upd in updated_directives.items():
            if k in cur["directives"]:
                cur["directives"][k].update(upd)
        _SS.ensure_parent(path)
        tmp = "%s.%d.%d.tmp" % (path, _os.getpid(), _threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as fh:
            _json.dump(cur, fh, ensure_ascii=False, indent=1)
        for _attempt in range(3):
            try:
                _os.replace(tmp, path)
                break
            except PermissionError:
                time.sleep(0.05)


def _now_text():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _game_date(g):
    try:
        return g.date()
    except Exception:
        return {}


def _date_raw(g):
    try:
        return int(g.date_raw())
    except Exception:
        return None
