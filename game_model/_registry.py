# -*- coding: utf-8 -*-
"""统一操作注册表（Single Operation Registry）。

设计目标：
  - 写一次 `@operation(...)`，同时服务 Compact（`hoi4_run_plan` / `hoi4_inspect`）与
    Full（`hoi4_*` 细粒度工具）双模式，消除 5 处重复胶水；
  - 内置 `capability` / `tier` 声明，与 `engine_abi.CapabilityRegistry` 联动实现 Fail-Closed；
  - 为后续补充未完成功能（如跨海海运 `CTransportUnitCommand`、MIO 政策加点、DLC 外交）
    提供零侵入单文件扩展插槽。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class OperationSpec:
    """单个操作（Action / Inspect Topic / Full Tool）的统一元数据。"""

    handler: Callable[..., Any]
    action: Optional[str] = None          # Compact `hoi4_run_plan` 动词名
    topic: Optional[str] = None           # Compact `hoi4_inspect` 主题名
    tool: Optional[str] = None            # Full 模式 `hoi4_*` 工具名
    capability: str = "session"           # 关联 L0 能力域，供熔断门禁检查
    tier: int = 0                         # 0=核心环, 1=扩展环
    write: bool = False                   # True 表示触发引擎写命令通道
    description: str = ""
    properties: Dict[str, Any] = field(default_factory=dict)
    required: Tuple[str, ...] = ()
    aliases: Dict[str, str] = field(default_factory=dict)  # 参数别名自动归一化

    def json_schema(self) -> Dict[str, Any]:
        schema: Dict[str, Any] = {"type": "object", "properties": dict(self.properties)}
        if self.required:
            schema["required"] = list(self.required)
        return schema


def _type_matches(value: Any, expected: Any) -> bool:
    if value is None:
        return True
    if isinstance(expected, dict):
        expected = expected.get("type")
    if isinstance(expected, (list, tuple)):
        return any(_type_matches(value, item) for item in expected)
    if not expected:
        return True
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return True


class OperationRegistry:
    """集中管理所有 Action、Inspect Topic 与 Full MCP 工具的声明式注册表。"""

    def __init__(self) -> None:
        self._actions: Dict[str, OperationSpec] = {}
        self._topics: Dict[str, OperationSpec] = {}
        self._tools: Dict[str, OperationSpec] = {}

    def register(self, spec: OperationSpec) -> OperationSpec:
        if spec.action:
            self._actions[spec.action] = spec
        if spec.topic:
            self._topics[spec.topic] = spec
        if spec.tool:
            self._tools[spec.tool] = spec
        return spec

    def action_spec(self, name: str) -> Optional[OperationSpec]:
        return self._actions.get(name)

    def topic_spec(self, name: str) -> Optional[OperationSpec]:
        return self._topics.get(name)

    def tool_spec(self, name: str) -> Optional[OperationSpec]:
        return self._tools.get(name)

    def action_names(self) -> List[str]:
        return sorted(self._actions)

    def topic_names(self) -> List[str]:
        return sorted(self._topics)

    def tool_names(self) -> List[str]:
        return sorted(self._tools)

    def validate_args(self, spec: OperationSpec, raw_args: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[str]]:
        """剥离内部保留键、归一化参数别名并按 schema 校验必填项与基础类型。"""
        args = {k: v for k, v in (raw_args or {}).items() if not str(k).startswith("_")}
        for old_k, new_k in spec.aliases.items():
            if old_k in args and new_k not in args:
                args[new_k] = args.pop(old_k)
        for req_k in spec.required:
            if req_k not in args or args[req_k] is None:
                return args, f"缺少必填参数: {req_k}"
        for k, val in args.items():
            prop = spec.properties.get(k)
            if prop is not None and not _type_matches(val, prop):
                return args, f"参数 {k!r} 类型不匹配，期望 {prop.get('type') if isinstance(prop, dict) else prop}"
        return args, None

    def dispatch_action(
        self,
        game: Any,
        action_name: str,
        raw_args: Dict[str, Any],
        *,
        capabilities: Any = None,
        backend: Any = None,
    ) -> Dict[str, Any]:
        """按注册表分发单条 Compact Plan DSL 动作，自动执行能力门禁与参数校验。"""
        spec = self._actions.get(action_name)
        if spec is None:
            return {"ok": False, "error": f"未知动作: {action_name}"}
        if capabilities is not None and not capabilities.is_available(spec.capability):
            return {"ok": False, "error": f"能力域 {spec.capability!r} 在当前游戏版本已熔断"}
        args, err = self.validate_args(spec, raw_args)
        if err:
            return {"ok": False, "error": err, "action": action_name}
        if spec.write and backend is not None:
            args["_backend"] = backend
        return spec.handler(game, args)

    def dispatch_tool(
        self,
        game: Any,
        tool_name: str,
        raw_args: Dict[str, Any],
        *,
        capabilities: Any = None,
        backend: Any = None,
    ) -> Dict[str, Any]:
        """按注册表分发单条 Full 模式 MCP 工具调用，自动隔离内部控制参数并校验 schema。"""
        spec = self._tools.get(tool_name)
        if spec is None:
            return {"ok": False, "error": f"unregistered L1 tool: {tool_name}"}
        if capabilities is not None and not capabilities.is_available(spec.capability):
            return {"ok": False, "error": f"能力域 {spec.capability!r} 在当前游戏版本已熔断", "tool": tool_name}
        args, err = self.validate_args(spec, raw_args)
        if err:
            return {"ok": False, "error": err, "tool": tool_name}
        if spec.write and backend is not None:
            args["_backend"] = backend
        return spec.handler(game, args)

    def dispatch_topic(
        self,
        game: Any,
        topic_name: str,
        query: Dict[str, Any],
        *,
        capabilities: Any = None,
    ) -> Any:
        """按注册表分发单条 Compact `hoi4_inspect` 主题查询。"""
        spec = self._topics.get(topic_name)
        if spec is None:
            return {"ok": False, "error": f"未知深查主题: {topic_name}"}
        if capabilities is not None and not capabilities.is_available(spec.capability):
            return {"ok": False, "error": f"能力域 {spec.capability!r} 在当前游戏版本已熔断"}
        args, err = self.validate_args(spec, query)
        if err:
            return {"ok": False, "error": err, "topic": topic_name}
        return spec.handler(game, args)

    def export_full_tools(self, *, capabilities: Any = None) -> List[Dict[str, Any]]:
        """导出 Full 模式 MCP `tools/list` 描述清单（自动过滤已熔断能力域）。"""
        out: List[Dict[str, Any]] = []
        for name, spec in sorted(self._tools.items()):
            if capabilities is not None and not capabilities.is_available(spec.capability):
                continue
            out.append({
                "name": name,
                "description": spec.description or f"HOI4 operation {name}",
                "inputSchema": spec.json_schema(),
            })
        return out


REGISTRY = OperationRegistry()


def operation(
    *,
    action: Optional[str] = None,
    topic: Optional[str] = None,
    tool: Optional[str] = None,
    capability: str = "session",
    tier: int = 0,
    write: bool = False,
    description: str = "",
    properties: Optional[Dict[str, Any]] = None,
    required: Sequence[str] = (),
    aliases: Optional[Dict[str, str]] = None,
    registry: OperationRegistry = REGISTRY,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """统一操作注册装饰器：一次声明同时接入 Compact 与 Full 双模式。"""

    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        doc_clean = (fn.__doc__ or "").strip()
        desc = description or (doc_clean.splitlines()[0] if doc_clean else "")
        registry.register(
            OperationSpec(
                handler=fn,
                action=action,
                topic=topic,
                tool=tool,
                capability=capability,
                tier=tier,
                write=write,
                description=desc,
                properties=dict(properties or {}),
                required=tuple(required),
                aliases=dict(aliases or {}),
            )
        )
        return fn

    return deco
