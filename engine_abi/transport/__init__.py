# -*- coding: utf-8 -*-
"""L0 引擎传输抽象层：进程内极简 Rust DLL（Named Pipe 单帧微批）与存量 winject 回退切换。"""
from __future__ import annotations

import os

from engine_abi.transport.batch import (
    SESSION_SLOT,
    FrameBatchBuilder,
    arg_imm,
    arg_slot,
    arg_slot_offset,
    build_command_batch,
    build_ctor_command_batch,
    build_raw_call_batch,
)
from engine_abi.transport.dll_bridge import (
    MINISTER_ALL,
    MINISTER_FOREIGN,
    MINISTER_INTERIOR,
    MINISTER_MILITARY,
    MINISTER_POLITICAL,
    BridgeClient,
    BridgeError,
    attach_dll,
    build_handshake_payload,
    default_dll_path,
    default_pipe_name,
)

TRANSPORT_DLL = "dll"
TRANSPORT_WINJECT = "winject"


def select_transport_mode(override: str | None = None) -> str:
    """读取 `HOI4_TRANSPORT`（`dll` | `winject`），默认保留 `winject` 兼容回退。"""
    raw = (override if override is not None else os.environ.get("HOI4_TRANSPORT", "")).strip().lower()
    if raw in (TRANSPORT_DLL, "bridge", "dll_bridge"):
        return TRANSPORT_DLL
    return TRANSPORT_WINJECT


__all__ = [
    "SESSION_SLOT",
    "MINISTER_MILITARY",
    "MINISTER_INTERIOR",
    "MINISTER_POLITICAL",
    "MINISTER_FOREIGN",
    "MINISTER_ALL",
    "TRANSPORT_DLL",
    "TRANSPORT_WINJECT",
    "FrameBatchBuilder",
    "arg_imm",
    "arg_slot",
    "arg_slot_offset",
    "build_command_batch",
    "build_ctor_command_batch",
    "build_raw_call_batch",
    "BridgeClient",
    "BridgeError",
    "attach_dll",
    "build_handshake_payload",
    "default_dll_path",
    "default_pipe_name",
    "select_transport_mode",
]
