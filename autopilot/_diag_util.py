"""autopilot 层统一异常诊断记录工具（替代静默 except Exception: pass）。"""
from __future__ import annotations


def warn_exc(where: str, exc: BaseException) -> None:
    """将容错分支捕获的异常写入结构化诊断日志，避免静默吞错。"""
    try:
        import diag as _diag
        _diag.warn(where, exc)
    except (ImportError, OSError, RuntimeError, AttributeError):
        return
