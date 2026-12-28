"""Process backend selection (Windows x64 PE 专用，非 Windows 延迟到运行时抛错以支持跨平台离线导入)."""
import os
import platform

_NON_WIN_MSG = "Linux process backend has been removed; SiliconOKW targets Windows x64 PE."

if platform.system() == "Windows":
    from . import windows as backend            # noqa: E402,F401

    Backend = backend.Backend
    Injector = backend.Injector
    CallError = backend.CallError
else:
    backend = None

    class CallError(RuntimeError):
        """远程调用失败异常（非 Windows 平台离线占位类型）。"""

    class Backend:
        """非 Windows 平台延迟失败占位后端，避免模块 import 期阻断离线契约与纯逻辑测试。"""

        def __init__(self, *args, **kwargs):
            raise NotImplementedError(_NON_WIN_MSG)

    class Injector:
        """非 Windows 平台延迟失败占位注入器。"""

        def __init__(self, *args, **kwargs):
            raise NotImplementedError(_NON_WIN_MSG)


def find_pid(*args, **kwargs):
    """查找目标进程 PID；离线测试模式（HOI4_HERMETIC_NO_LIVE=1）下强制返回 None 防止误连活体游戏。"""
    if os.environ.get("HOI4_HERMETIC_NO_LIVE") == "1":
        return None
    if backend is None:
        raise NotImplementedError(_NON_WIN_MSG)
    return backend.find_pid(*args, **kwargs)
