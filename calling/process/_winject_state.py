# -*- coding: utf-8 -*-
"""Windows 注入器纯状态层：脏 PID 锁、冻结日志持久化、调用统计与 W^X 权限校验。

本模块严格零 Win32/ctypes 依赖，并保证所有模块级状态容器与 `winject.py`
门面共享同一对象引用，同时动态透传测试对 `winject.FROZEN_FILE` 的修改。
"""
import json
import os
import sys
import tempfile
import time

# 严格 W^X 代码页允许保护值（绝不定义或允许同时可写可执行保护值）
PAGE_READWRITE = 0x04
PAGE_EXECUTE_READ = 0x20
WX_ALLOWED_CODE_PROTS = frozenset({PAGE_READWRITE, PAGE_EXECUTE_READ})
# 禁止的“同时可写+可执行”页保护码（0x40=RWX, 0x80=ExecuteWriteCopy）
WX_FORBIDDEN_PROTS = frozenset({0x40, 0x80})

# 处于超时未退出状态的脏 PID 集合及原因映射（与 winject 门面共享同一对象引用）
_DIRTY_PIDS = set()
_DIRTY_REASONS = {}

# 进程级累计注入计数与按调用方归因统计（仅统计当前 Python 进程）
_CALL_COUNTS = {}
_CALL_BREAKDOWN = {}
_SKIP_CALLER_FILES = frozenset({
    "winject.py",
    "_winject_state.py",
    "_winject_asm.py",
    "_winject_win32.py",
    "windows.py",
    "mem.py",
    "api.py",
    "cmdwin.py",
})

_FACADE_MODULE_NAMES = ("process.winject", "calling.process.winject", "winject")


# --------------------------------------------------------------- W^X 权限辅助
def validate_wx_prot(prot):
    """校验代码页目标保护属性满足 W^X（禁止同时可写可执行，仅放行 RW / RX）。"""
    val = int(prot)
    if val in WX_FORBIDDEN_PROTS:
        raise ValueError("违反 W^X 策略：禁止可写可执行页保护 %#x" % val)
    if val not in WX_ALLOWED_CODE_PROTS:
        raise ValueError("不支持的代码页保护属性: %#x（仅允许 RW=0x04 或 RX=0x20）" % val)
    return val


def wx_code_write_steps(current_prot):
    """计算写入代码页（Page 0）前后的 W^X 页保护切换序列 `(pre_prots, post_prot)`。

    - 若当前不为 RW（例如处于 RX 或未知状态），写前需先切到 `PAGE_READWRITE`；
    - 写入完毕后一律切到 `PAGE_EXECUTE_READ` 执行；
    - 全程禁止同时具备写与执行权限。
    """
    if current_prot is not None:
        validate_wx_prot(current_prot)
    pre_prots = () if current_prot == PAGE_READWRITE else (PAGE_READWRITE,)
    return pre_prots, PAGE_EXECUTE_READ


# --------------------------------------------------------------- 冻结线程持久化
def _default_frozen_file():
    """将孤儿线程恢复日志放在用户可写目录，避免源码目录只读时静默失效。"""
    try:
        import session_state as _ss
        return _ss.state_path(_ss.WINJECT_FROZEN_NAME)
    except (ImportError, AttributeError, OSError):
        override = os.environ.get("HOI4_STATE_DIR")
        if override:
            base = override
        else:
            local_app = os.environ.get("LOCALAPPDATA")
            base = os.path.join(local_app, "SiliconOKW") if local_app else tempfile.gettempdir()
        return os.path.join(base, "winject_frozen.json")


FROZEN_FILE = _default_frozen_file()
_INITIAL_FROZEN_FILE = FROZEN_FILE


def resolve_frozen_file(path=None):
    """解析当前生效的冻结日志路径，自动透传测试对 `winject.FROZEN_FILE` 的覆盖。"""
    if path is not None:
        return path
    for mod_name in _FACADE_MODULE_NAMES:
        mod = sys.modules.get(mod_name)
        if mod is None:
            continue
        facade_path = getattr(mod, "FROZEN_FILE", None)
        if facade_path and facade_path != _INITIAL_FROZEN_FILE:
            return facade_path
    return FROZEN_FILE


def _emit_diag(tag, exc, detail=""):
    """安全上报诊断告警；若诊断模块不可用则明确返回 False（绝不静默吞异常）。"""
    try:
        import diag as _diag
        _diag.warn(tag, exc, detail=detail)
        return True
    except (ImportError, AttributeError, OSError, RuntimeError):
        return False


def write_frozen(pid, tids, start_time=None, path=None):
    """原子写入当前挂起线程日志（临时文件 + `os.replace`），供进程崩溃后恢复孤儿线程。"""
    target = resolve_frozen_file(path)
    try:
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
        data = {
            "pid": int(pid),
            "start": start_time,
            "tids": sorted({int(t) for t in tids}),
            "ts": time.time(),
        }
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, target)
        return True
    except (OSError, TypeError, ValueError) as exc:
        _emit_diag("winject.write_frozen", exc, detail=str(target))
        return False


def clear_frozen(path=None):
    """删除冻结线程持久化文件，已删除返回 True，不存在或失败返回 False。"""
    target = resolve_frozen_file(path)
    try:
        os.remove(target)
        return True
    except OSError:
        return False


def read_frozen(path=None):
    """读取冻结线程持久化记录；文件缺失或 JSON 损坏时返回 None。"""
    target = resolve_frozen_file(path)
    try:
        with open(target, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError, TypeError):
        return None


def evaluate_orphan_record(rec, pid, current_start_time=None, tolerance=2.0):
    """纯逻辑校验孤儿挂起记录是否适用于目标 `pid`。

    返回 `(report, tids_to_resume)`：
    - 无记录：`({"found": False}, None)`；
    - PID 不匹配或发生 PID 复用：`(report_with_skipped, None)`（调用方应清理日志并跳过）；
    - 校验通过：`(report, [tid, ...])`。
    """
    if not rec:
        return {"found": False}, None
    report = {"found": True, "pid": rec.get("pid"), "tids": rec.get("tids")}
    if int(rec.get("pid") or 0) != int(pid):
        report["skipped"] = "different pid"
        return report, None
    rec_start = rec.get("start")
    if rec_start and current_start_time and abs(float(rec_start) - float(current_start_time)) > float(tolerance):
        report["skipped"] = "pid reused (creation time differs)"
        return report, None
    return report, [int(t) for t in (rec.get("tids") or [])]


# --------------------------------------------------------------- 脏 PID 锁管理
def mark_dirty(pid, reason=""):
    """标记目标进程为脏状态（存在未退出的劫持线程），并记录原因。"""
    pid_i = int(pid)
    _DIRTY_PIDS.add(pid_i)
    text = str(reason or "").strip()
    _DIRTY_REASONS[pid_i] = text or "timed out inside target code"
    return pid_i


def is_dirty(pid=None):
    """查询指定 PID（或任意进程）是否处于脏锁状态。"""
    if pid is None:
        return bool(_DIRTY_PIDS)
    try:
        return int(pid) in _DIRTY_PIDS
    except (TypeError, ValueError):
        return False


def dirty_reason(pid):
    """查询指定 PID 的标脏原因；若未标脏返回 None。"""
    try:
        pid_i = int(pid)
    except (TypeError, ValueError):
        return None
    if pid_i not in _DIRTY_PIDS:
        return None
    return _DIRTY_REASONS.get(pid_i) or "marked dirty"


def clear_dirty(pid=None):
    """清除指定 `pid`（或全部进程）的脏锁记录，返回被清理的有序 PID 列表。"""
    if pid is None:
        cleared = sorted(_DIRTY_PIDS)
        _DIRTY_PIDS.clear()
        _DIRTY_REASONS.clear()
        return cleared
    pid_i = int(pid)
    was = pid_i in _DIRTY_PIDS
    _DIRTY_PIDS.discard(pid_i)
    _DIRTY_REASONS.pop(pid_i, None)
    return [pid_i] if was else []


def dirty_status(pid=None):
    """只读检查脏 PID 集合与目标进程是否处于脏状态。"""
    pids = sorted(_DIRTY_PIDS)
    return {
        "dirty_pids": pids,
        "is_dirty": (int(pid) in _DIRTY_PIDS) if pid is not None else bool(pids),
    }


# --------------------------------------------------------------- 注入计数与归因
def _infer_caller(skip_frames=2):
    """沿调用栈跳过底层注入/IPC 包装帧，提取首个业务调用者 `<module>.<func>`。"""
    try:
        frame = sys._getframe(int(skip_frames))
    except (AttributeError, ValueError):
        return "<direct>"
    while frame is not None:
        code = frame.f_code
        filename = os.path.basename(code.co_filename or "")
        if filename and filename not in _SKIP_CALLER_FILES and not filename.startswith("<"):
            return "%s.%s" % (os.path.splitext(filename)[0], code.co_name)
        frame = frame.f_back
    return "<direct>"


def record_call(pid, caller=None):
    """登记一次成功注入调用，累计进程总次数与按调用方归因统计。"""
    try:
        pid_i = int(pid)
    except (TypeError, ValueError):
        return 0, "<invalid>"
    count = _CALL_COUNTS.get(pid_i, 0) + 1
    _CALL_COUNTS[pid_i] = count
    label = str(caller) if caller else _infer_caller()
    breakdown = _CALL_BREAKDOWN.setdefault(pid_i, {})
    breakdown[label] = breakdown.get(label, 0) + 1
    return count, label


def call_count(pid=None):
    """返回指定 pid（或全进程总计）在当前 Python 进程内完成的真实线程劫持注入次数。"""
    if pid is None:
        return sum(_CALL_COUNTS.values())
    try:
        return int(_CALL_COUNTS.get(int(pid), 0))
    except (TypeError, ValueError):
        return 0


def call_breakdown(pid=None, top=12):
    """返回当前 Python 进程内按调用方统计的函数注入次数排行 `{caller: count}`。"""
    merged = {}
    if pid is None:
        for per_pid in _CALL_BREAKDOWN.values():
            for caller, cnt in per_pid.items():
                merged[caller] = merged.get(caller, 0) + int(cnt or 0)
    else:
        try:
            src = _CALL_BREAKDOWN.get(int(pid)) or {}
            merged = {caller: int(cnt or 0) for caller, cnt in src.items()}
        except (TypeError, ValueError):
            merged = {}
    items = sorted(merged.items(), key=lambda kv: (-kv[1], kv[0]))
    if top is not None and int(top) > 0:
        items = items[:int(top)]
    return dict(items)


def reset_call_count(pid=None):
    """重置累计注入计数与调用方分布（供单测或进程重建使用）。"""
    if pid is None:
        _CALL_COUNTS.clear()
        _CALL_BREAKDOWN.clear()
        return
    try:
        pid_i = int(pid)
    except (TypeError, ValueError):
        return
    _CALL_COUNTS.pop(pid_i, None)
    _CALL_BREAKDOWN.pop(pid_i, None)
