# -*- coding: utf-8 -*-
"""Windows (PE) 统一发令管道与精确版本门禁兼容出口（单一真源已收口至 L0 `engine_abi`）。

`CommandResult` 与 `WinCommandPipeline` 直接别名自 `engine_abi.pipeline`，
版本门禁符号直接别名自 `engine_abi.version_gate`，全仓仅保留单轨发令实现。
"""
from __future__ import annotations

import engine_abi.command as _CMD
import engine_abi.pipeline as _PL
import engine_abi.version_gate as _VG

_ALLOW_OVERRIDE_ENV = _VG._ALLOW_OVERRIDE_ENV
_OVERRIDE_WARNED = _VG._OVERRIDE_WARNED
VersionMismatchError = _VG.VersionMismatchError
_env_override_enabled = _VG._env_override_enabled
_extract_proc = _VG._extract_proc
_format_mismatch_message = _VG._format_mismatch_message
clear_version_cache = _VG.clear_version_cache
ensure_live_version = _VG.ensure_live_version
is_live_proc = _VG.is_live_proc

CommandResult = _PL.CommandResult
WinCommandPipeline = _PL.CommandPipeline


def _lazy_load_cmdwin():
    """在未提前 `import cmdwin` 时惰性解析默认 Windows 命令通道，保持旧接口向后兼容。"""
    import cmdwin
    return cmdwin


_CMD.register_default_backend_loader(_lazy_load_cmdwin)

__all__ = [
    "CommandResult",
    "VersionMismatchError",
    "WinCommandPipeline",
    "clear_version_cache",
    "ensure_live_version",
    "is_live_proc",
]
