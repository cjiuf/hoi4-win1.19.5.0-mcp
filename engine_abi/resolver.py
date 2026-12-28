# -*- coding: utf-8 -*-
"""声明式跨版本 ABI 解析引擎（`engine_abi/resolver.py`）。

按 4 级瀑布将 `abi_spec.json` 声明绑定解析为运行时偏移字典：
  Level 1：PE Profile v2（`anchors` / `vtables` / `commands` / `actions`）自动推导；
  Level 2：Windows PE 序列化器（`profile["fieldmaps"]` + `TokenTable`）按 Paradox 键名推导；
  Level 3：活体 RTTI 指针探测（`rtti_probe.probe_live_object`，连接进程后 1ms 补齐）；
  Level 4：版本手工覆盖表（`spec/overrides/<version>.json`），仅兜底极少数纯运行时标量。
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from .capabilities import CapabilityRegistry, DEFAULT_CAPABILITY_SPECS
from .command import CommandSpec
from .fieldmap_win import TokenTable, resolve_fieldmap
from .rtti_probe import LivePtrRule, probe_live_object

_HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SPEC_PATH = os.path.join(_HERE, "spec", "abi_spec.json")


def load_spec(path: Optional[str] = None) -> Dict[str, Any]:
    target = path or DEFAULT_SPEC_PATH
    if not os.path.isfile(target):
        return {}
    with open(target, encoding="utf-8") as fh:
        return json.load(fh)


def _resolve_rtti_bindings(
    bindings: Dict[str, Any],
    vtables: Dict[str, List[int]],
) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for const_name, rule in bindings.items():
        if isinstance(rule, str):
            vts = vtables.get(rule)
            if vts:
                out[const_name] = int(vts[0])
        elif isinstance(rule, dict):
            mode = rule.get("mode", "first")
            classes = rule.get("classes")
            if isinstance(classes, list):
                merged: List[int] = []
                for cname in classes:
                    for x in (vtables.get(str(cname)) or ()):
                        iv = int(x)
                        if iv not in merged:
                            merged.append(iv)
                if merged:
                    out[const_name] = tuple(merged) if mode == "tuple" else merged
                continue
            cls = rule.get("class")
            vts = vtables.get(cls or "")
            if not vts:
                continue
            if mode == "tuple":
                out[const_name] = tuple(int(x) for x in vts)
            elif mode == "list":
                out[const_name] = [int(x) for x in vts]
            elif mode == "index":
                idx = int(rule.get("index", 0))
                if 0 <= idx < len(vts):
                    out[const_name] = int(vts[idx])
            else:
                out[const_name] = int(vts[0])
    return out


def _resolve_member_bindings(
    bindings: Dict[str, Any],
    catalogue: Dict[str, Dict[str, Any]],
) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for const_name, rule in bindings.items():
        if not isinstance(rule, dict):
            continue
        item = catalogue.get(rule.get("class") or "")
        if not isinstance(item, dict):
            continue
        val = item.get(rule.get("slot") or "")
        if val is not None and int(val) != 0:
            out[const_name] = int(val)
    return out


def _resolve_fieldmap_bindings(
    bindings: Dict[str, Any],
    profile: Dict[str, Any],
    tokens: TokenTable,
) -> Dict[str, int]:
    out: Dict[str, int] = {}
    cache: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for const_name, rule in bindings.items():
        if not isinstance(rule, dict):
            continue
        cls = rule.get("class") or ""
        key = rule.get("key") or ""
        if cls not in cache:
            cache[cls] = resolve_fieldmap(profile, tokens, cls)
        hit = cache[cls].get(key)
        if hit is not None:
            out[const_name] = int(hit["offset"]) + int(rule.get("delta", 0))
    return out


class ABIContext:
    """运行期跨版本 ABI 上下文：统一暴露符号解析、命令规格查询、活体探测与能力熔断。"""

    def __init__(
        self,
        profile: Optional[Dict[str, Any]] = None,
        spec: Optional[Dict[str, Any]] = None,
        tokens: Optional[TokenTable] = None,
    ):
        self.profile: Dict[str, Any] = profile or {}
        self.spec: Dict[str, Any] = spec if spec is not None else load_spec()
        self.tokens: TokenTable = tokens if tokens is not None else TokenTable()
        self.resolved: Dict[str, Any] = {}
        self.capabilities = CapabilityRegistry(DEFAULT_CAPABILITY_SPECS)
        self.refresh()

    def refresh(self) -> Dict[str, Any]:
        """重新从 Profile v2 + `abi_spec.json` 推导全量静态符号并刷新能力熔断状态。"""
        out: Dict[str, Any] = {}
        prof = self.profile
        spec = self.spec

        # Level 1a: Profile anchors
        anchors = prof.get("anchors") or {}
        image_base = int((prof.get("pe") or {}).get("image_base") or 0x140000000)
        for const_name, anchor_rule in (spec.get("anchor_bindings") or {}).items():
            if isinstance(anchor_rule, dict):
                anchor_key = str(anchor_rule.get("anchor") or "")
                add_ib = bool(anchor_rule.get("add_image_base", False))
            else:
                anchor_key = str(anchor_rule)
                add_ib = False
            ent = anchors.get(anchor_key)
            if isinstance(ent, dict):
                if ent.get("value") is not None:
                    val = int(ent["value"])
                    out[const_name] = (image_base + val) if add_ib else val
                elif ent.get("values"):
                    out[const_name] = tuple(
                        (image_base + int(x)) if add_ib else int(x)
                        for x in ent["values"]
                    )

        # Level 1b: 全量 RTTI 虚表绑定
        out.update(_resolve_rtti_bindings(spec.get("rtti_bindings") or {}, prof.get("vtables") or {}))

        # Level 1c: 全部 C*Command 与 C*Action 成员（vt / ctor / can_execute / execute / size）
        out.update(_resolve_member_bindings(spec.get("cmd_bindings") or {}, prof.get("commands") or {}))
        out.update(_resolve_member_bindings(spec.get("action_bindings") or {}, prof.get("actions") or {}))

        # Level 2: Windows PE Serializer fieldmap 绑定
        if len(self.tokens) > 0:
            out.update(_resolve_fieldmap_bindings(spec.get("fieldmap_bindings") or {}, prof, self.tokens))

        self.resolved = out
        self.capabilities.evaluate(prof, out)
        return out

    def probe_live(self, proc: Any, owner_class: str, obj_addr: int) -> Dict[str, int]:
        """Level 3：按 `abi_spec.json` 的 `live_ptr_rules` 对活体对象执行 1ms RTTI 指针探测。"""
        raw_rules = [
            LivePtrRule(
                name=r["name"],
                owner_class=r["owner_class"],
                target_class=r["target_class"],
                kind=r.get("kind", "ptr"),
                scan_end=int(r.get("scan_end", 0x1800)),
                occurrence=int(r.get("occurrence", 0)),
            )
            for r in (self.spec.get("live_ptr_rules") or [])
            if r.get("owner_class") == owner_class
        ]
        if not raw_rules:
            return {}
        found = probe_live_object(proc, obj_addr, raw_rules, self.profile.get("vtables") or {})
        if found:
            self.resolved.update(found)
            self.capabilities.evaluate(self.profile, self.resolved)
        return found

    def command_spec(self, cmd_class: str) -> Optional[CommandSpec]:
        return CommandSpec.from_profile(self.profile, cmd_class)

    def get(self, name: str, default: Any = None) -> Any:
        return self.resolved.get(name, default)
