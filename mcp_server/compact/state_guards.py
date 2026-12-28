# -*- coding: utf-8 -*-
"""回合状态持久化、安全守卫与通用格式化小工具。"""
from __future__ import annotations

import json
import os
import sys
import time

import session_state as _SS

from .specs import MAX_MEMO_CHARS

STATE_PATH = _SS.state_path(_SS.TURN_STATE_NAME)


def _runner_attr(name, default):
    """支持测试对 turnengine.<attr> 做原位猴补丁，优先读取门面模块属性。"""
    runner = sys.modules.get("mcp_server.compact.runner")
    if runner is not None and hasattr(runner, name):
        return getattr(runner, name)
    return default


def _effective_state_path(path):
    if path is not None:
        return path
    return _runner_attr("STATE_PATH", STATE_PATH)


# ===================================================================== 状态持久化
def _empty_turn_state():
    return {
        "turn": 0,
        "pid": None,
        "proc_start": 0,
        "tag": None,
        "date_raw": None,
        "memo": "",
        "last_receipt": "",
    }


def _proc_start_ticks(pid):
    """获取进程创建时间指纹，防止重启后同 PID 被系统复用导致旧局状态串味。"""
    if not pid:
        return 0
    if sys.platform == "win32":
        try:
            import ctypes
            import ctypes.wintypes as wt
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            h = k32.OpenProcess(0x1000, False, int(pid))
            if not h:
                return 0
            try:
                ct, et, kt, ut = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
                if k32.GetProcessTimes(
                    h, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)
                ):
                    return (ct.dwHighDateTime << 32) | ct.dwLowDateTime
            finally:
                k32.CloseHandle(h)
        except (OSError, AttributeError, ValueError):
            return 0
        return 0
    try:
        with open("/proc/%d/stat" % int(pid)) as f:
            return int(f.read().rsplit(")", 1)[1].split()[19])
    except Exception:
        return 0


def _state_belongs_to_session(data, pid=None, proc_start=None, tag=None, date_raw=None):
    """校验持久化状态是否仍属于当前对局（防换进程 / 换国家 / 读旧档 / 换剧本串味）。"""
    if pid is not None and data.get("pid") != pid:
        return False
    if proc_start and data.get("proc_start"):
        if int(data["proc_start"]) != int(proc_start):
            return False
    if tag is not None and data.get("tag") not in (None, tag):
        return False
    if date_raw is not None and data.get("date_raw") is not None:
        prev = int(data["date_raw"])
        cur = int(date_raw)
        # 日期倒退（读取旧档）或骤跳超过 365 游戏日（切换不同年份剧本）视为新局
        if cur < prev or (cur - prev) > 365 * 24:
            return False
    return True


def load_turn_state(path=None, pid=None, proc_start=None, tag=None, date_raw=None):
    """读取跨回合覆写式状态（memo、last_receipt、turn），自动隔离不同进程与存档。"""
    eff_path = _effective_state_path(path)
    try:
        with open(eff_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            if _state_belongs_to_session(
                data, pid=pid, proc_start=proc_start, tag=tag, date_raw=date_raw
            ):
                return data
            return _empty_turn_state()
    except FileNotFoundError:
        return _empty_turn_state()
    except Exception as _e:
        import diag as _diag
        _diag.warn("turnengine.load_turn_state", _e, detail=str(eff_path))
    return _empty_turn_state()


def reset_turn_state(path=None):
    """清空持久化回合状态（测试收尾或手动新开一局时使用）。"""
    eff_path = _effective_state_path(path)
    try:
        if os.path.exists(eff_path):
            os.remove(eff_path)
    except Exception as _e:
        import diag as _diag
        _diag.warn("turnengine.reset_turn_state", _e, detail=str(eff_path))
    return _empty_turn_state()


def save_turn_state(state, path=None):
    """原子覆写回合状态文件。"""
    eff_path = _effective_state_path(path)
    _SS.ensure_parent(eff_path)
    tmp = eff_path + ".tmp"
    clean = dict(state or {})
    memo = str(clean.get("memo") or "")
    if len(memo) > MAX_MEMO_CHARS:
        clean["memo"] = memo[:MAX_MEMO_CHARS]
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(clean, f, ensure_ascii=False, indent=2)
        os.replace(tmp, eff_path)
    except Exception as _e:
        import diag as _diag
        _diag.warn("turnengine.save_turn_state", _e, detail=str(eff_path))


# ===================================================================== 工具与守卫
def _estimate_tokens(text):
    """区分 ASCII 与非 ASCII（中文）估算 token 数，更贴近现代 BPE 分词器。"""
    if not text:
        return 0
    ascii_n = sum(1 for ch in text if ord(ch) < 128)
    non_ascii_n = len(text) - ascii_n
    return max(1, int(round(ascii_n / 4.0 + non_ascii_n * 0.7)))


def _safe_call(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def _fmt_num(v, digits=1):
    if v is None:
        return "?"
    try:
        f = float(v)
        if abs(f - round(f)) < 1e-6:
            return str(int(round(f)))
        return ("%." + str(digits) + "f") % f
    except Exception:
        return str(v)


def _process_alive(g):
    """最轻量的进程存活探测（读 PE 头 4 字节，0 注入）。"""
    try:
        data = g.p.read(g.p.base, 4)
        return bool(data and len(data) == 4)
    except Exception:
        return False


def _window_guard(g):
    """检查 Windows 游戏窗口状态；仅拦截最小化窗口（时钟冻结），不再强制前台焦点。"""
    if sys.platform != "win32":
        return True, None, {"platform": sys.platform}
    try:
        import windowstate
        ws = windowstate.state(getattr(g.p, "pid", None))
    except Exception as e:
        return True, None, {"error": repr(e)}
    if ws.get("minimized"):
        return False, "window_minimized", ws
    from engine_abi.transport import TRANSPORT_DLL, select_transport_mode
    if ws.get("visible") is False and select_transport_mode() != TRANSPORT_DLL:
        return False, "window_hidden", ws
    require_focus = os.environ.get("HOI4_REQUIRE_FOREGROUND_FOCUS", "0").strip().lower() in (
        "1", "true", "yes", "on"
    )
    if require_focus and ws.get("focused") is False:
        return False, "window_not_foreground", ws
    return True, None, ws


def _version_guard(g):
    """确认当前进程的内存布局与 PE 精确指纹匹配（防止游戏升级后误写）。"""
    if sys.platform != "win32":
        return True, None
    try:
        import win_pipeline as _wp
        _wp.ensure_live_version(g, only_if_live=True)
    except Exception as e:
        return False, str(e)
    try:
        import offsets_win
        gs_rva = getattr(offsets_win, "G_GAMESTATE", None)
        if gs_rva:
            gs = g.p.u64(g.p.base + gs_rva)
            if not (0x10000 < gs < 0x7FFFFFFFFFFF):
                return False, "G_GAMESTATE 指针异常 (%#x)，疑似游戏版本与偏移表失配" % gs
    except Exception as e:
        return False, "版本/偏移自检失败: %r" % (e,)
    return True, None


def _has_empty_orders(g, tag=None):
    """纯只读检查是否存在 0 师前线订单（硬约束 #6，防 0xB2E62E 崩溃）。"""
    try:
        groups = g.order_groups(tag)
        rows = (
            groups.get("groups") or groups.get("order_groups") or []
            if isinstance(groups, dict)
            else (groups or [])
        )
        empty = []
        for og in rows:
            ptr = og.get("ptr") if isinstance(og, dict) else og
            if isinstance(ptr, str):
                ptr = int(ptr, 16) if ptr.startswith("0x") else int(ptr)
            if not ptr:
                continue
            for o in (g.orders_of(ptr) or []):
                if int(o.get("assigned_divisions") or 0) == 0:
                    empty.append(o.get("id"))
        return empty
    except Exception:
        return []


def _quiesce_after_pause(g, tag=None, max_wait_s=0.25):
    """暂停刚落地后的极短只读稳定等待（最多 0.25s），避免引擎当前 tick 收尾导致简报撕裂。"""
    p = getattr(g, "p", None)
    if p is None or not hasattr(p, "u64") or not hasattr(g, "_c"):
        return
    try:
        from domains._shared import CO_ARMIES as _CO_ARMIES_Q, _count as _cnt_q
        import session as _sess_q
        c = g._c(tag)
        gs = p.u64(p.base + _sess_q.G_GAMESTATE) if getattr(p, "base", None) else 0
    except Exception:
        return

    def _sample():
        nd = _safe_call(lambda: int(_cnt_q(p, c.ptr, _CO_ARMIES_Q)), None)
        tk = _safe_call(lambda: int(p.i32(gs + _sess_q.GS_TICK)) if gs else None, None)
        return (nd, tk)

    prev_s = _sample()
    deadline = time.monotonic() + max(0.0, float(max_wait_s))
    while time.monotonic() < deadline:
        time.sleep(0.06)
        cur_s = _sample()
        if cur_s == prev_s:
            return
        prev_s = cur_s
