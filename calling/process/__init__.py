"""Process backend selection (Windows x64 PE 专用)."""
import os
import platform

if platform.system() != "Windows":
    raise NotImplementedError(
        "Linux process backend has been removed; SiliconOKW targets Windows x64 PE."
    )

from . import windows as backend            # noqa: E402,F401

Backend = backend.Backend
Injector = backend.Injector
CallError = backend.CallError


def find_pid(*args, **kwargs):
    """查找目标进程 PID；离线测试模式（HOI4_HERMETIC_NO_LIVE=1）下强制返回 None 防止误连活体游戏。"""
    if os.environ.get("HOI4_HERMETIC_NO_LIVE") == "1":
        return None
    return backend.find_pid(*args, **kwargs)
