# -*- coding: utf-8 -*-
"""L0 引擎跨版本 ABI 层（`engine_abi`）。

职责边界（严格 L0，严禁 import `game_model` / `autopilot` / `mcp_server`）：
  - `profile`: PE 指纹与 `hoi4_recalc` Profile v2（RTTI / Commands / Actions / Fieldmaps）
  - `fieldmap_win`: Windows Token 链提取与序列化器语义字段偏移查询
  - `rtti_probe`: 活体 RTTI 1ms 子对象指针与 `CPdxArray<T*>` 自动探测器
  - `capabilities`: Tier-0 / Tier-1 Fail-Closed 能力注册与熔断门禁
  - `command`: 统一合规命令发令管线（`CommandRunner`）
  - `resolver`: 声明式 `abi_spec.json` + Profile v2 + 活体探测统一解析入口
"""
from __future__ import annotations

from .capabilities import (
    CapabilityReport,
    CapabilityRegistry,
    CapabilityUnavailable,
    DEFAULT_CAPABILITY_SPECS,
)
from .command import (
    CommandRunner,
    CommandSpec,
    dispatch_command,
    register_default_backend,
    register_default_backend_loader,
)
from .fieldmap_win import TokenTable, extract_tokens_from_image, resolve_fieldmap
from .pipeline import CommandPipeline, CommandResult
from .rtti_probe import LivePtrRule, probe_live_object
from .transport import (
    AdaptiveTransportBackend,
    DllBridgeCommandBackend,
    describe_transport_status,
    select_transport_mode,
)

__all__ = [
    "AdaptiveTransportBackend",
    "CapabilityReport",
    "CapabilityRegistry",
    "CapabilityUnavailable",
    "CommandPipeline",
    "CommandResult",
    "CommandRunner",
    "CommandSpec",
    "DEFAULT_CAPABILITY_SPECS",
    "DllBridgeCommandBackend",
    "LivePtrRule",
    "TokenTable",
    "describe_transport_status",
    "dispatch_command",
    "extract_tokens_from_image",
    "probe_live_object",
    "register_default_backend",
    "register_default_backend_loader",
    "resolve_fieldmap",
    "select_transport_mode",
]
