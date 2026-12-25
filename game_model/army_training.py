# -*- coding: utf-8 -*-
"""陆军集团军演习/训练（COrderSetTrainingCommand）L1 纯净组合服务。

全部虚表与字段偏移由 `engine_abi/spec/abi_spec.json` 与 `defaults_1.19.5.0.json` 驱动，
零 `calling/` 依赖、零裸 RVA：
  - `COrderSetTrainingCommand`：
    * `+0x28` u64 `COrdersGroup` 句柄 `{type=53, id}`
    * `+0x30` u8  `enable`（`1`=开启演习，`0`=停止演习）
    * `+0x31` u8  `shift_stop_at_regular`（`1`=练至 Regular 自动停止；禁止 `enable=0 && shift=1`）
  - `COrdersGroup` 内部标志：
    * `+0x19D` u8 `training_enabled`
    * `+0x1A0` u8 `training_shift`（`enable & shift`）
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from engine_abi.command import dispatch_command

from ._abi_offsets import build_base_init_bytes, load_scalars, resolve_command_spec

OG_HANDLE_OFF = 0x08
OG_IS_ARMY_GROUP_OFF = 0x39


def _training_offsets(game: Any = None) -> Tuple[int, int]:
    sc = load_scalars(game)
    return int(sc["ARMY_OG_TRAINING_ENABLED"]), int(sc["ARMY_OG_TRAINING_SHIFT"])


def _unpack_handle(h: int) -> List[int]:
    v = int(h or 0)
    return [v & 0xFFFFFFFF, (v >> 32) & 0xFFFFFFFF]


def _parse_colon_handle(spec: Any) -> Optional[int]:
    if isinstance(spec, str) and ":" in spec:
        left, right = spec.split(":", 1)
        if left.strip().isdigit() and right.strip().isdigit():
            return ((int(right.strip()) & 0xFFFFFFFF) << 32) | (int(left.strip()) & 0xFFFFFFFF)
    return None


def _resolve_og(g: Any, spec: Any, tag: Optional[str] = None) -> Tuple[Optional[int], Optional[int], Optional[str]]:
    """把 `orders_group`（指针 hex / 索引 / 句柄 `[53, id]` 或 `'53:id'`）解析并校验归属当前国。"""
    p = getattr(g, "p", None)
    if p is None:
        return None, None, "no process handle"
    raw_ogs = g.order_groups(tag)
    groups = (raw_ogs.get("groups") or []) if isinstance(raw_ogs, dict) else list(raw_ogs or [])
    known_ptrs = {int(x["ptr"], 16) for x in groups if isinstance(x, dict) and x.get("ptr")}
    og_ptr: Optional[int] = None
    colon_h = _parse_colon_handle(spec)
    if isinstance(spec, bool):
        og_ptr = None
    elif colon_h is not None:
        match = next((x for x in groups if int(p.u64(int(x["ptr"], 16) + OG_HANDLE_OFF) or 0) == colon_h), None)
        og_ptr = int(match["ptr"], 16) if match else None
    elif isinstance(spec, str) and spec.strip().lower().startswith("0x"):
        try:
            want_ptr = int(spec.strip(), 16)
        except ValueError:
            want_ptr = 0
        og_ptr = want_ptr if (want_ptr > 0x10000 and want_ptr in known_ptrs) else None
    elif isinstance(spec, (list, tuple)) and len(spec) == 2:
        want_h = ((int(spec[1]) & 0xFFFFFFFF) << 32) | (int(spec[0]) & 0xFFFFFFFF)
        match = next((x for x in groups if int(p.u64(int(x["ptr"], 16) + OG_HANDLE_OFF) or 0) == want_h), None)
        og_ptr = int(match["ptr"], 16) if match else None
    elif isinstance(spec, int) and 0 <= spec < len(groups):
        og_ptr = int(groups[spec]["ptr"], 16)
    elif isinstance(spec, str) and spec.strip().isdigit() and 0 <= int(spec.strip()) < len(groups):
        og_ptr = int(groups[int(spec.strip())]["ptr"], 16)
    if not og_ptr:
        return None, None, "orders_group not found: %r" % (spec,)
    packed = int(p.u64(og_ptr + OG_HANDLE_OFF) or 0)
    if packed <= 0:
        return None, None, "orders_group %#x has empty handle" % og_ptr
    return og_ptr, packed, None


def get_training_status(g: Any, tag: Optional[str] = None) -> Dict[str, Any]:
    """0 注入读取本国全部 `COrdersGroup` 的演习状态。"""
    p = getattr(g, "p", None)
    if p is None:
        return {"ok": False, "error": "no process handle", "groups": []}
    en_off, sh_off = _training_offsets(g)
    raw_ogs = g.order_groups(tag)
    groups = (raw_ogs.get("groups") or []) if isinstance(raw_ogs, dict) else list(raw_ogs or [])
    out: List[Dict[str, Any]] = []
    for idx, og in enumerate(groups):
        og_ptr = int(og["ptr"], 16)
        packed = int(p.u64(og_ptr + OG_HANDLE_OFF) or 0)
        out.append({
            "index": idx,
            "ptr": hex(og_ptr),
            "handle": _unpack_handle(packed),
            "handle_str": "%d:%d" % (packed & 0xFFFFFFFF, (packed >> 32) & 0xFFFFFFFF),
            "divisions": og.get("divisions") or og.get("division_count"),
            "is_army_group": bool(p.read(og_ptr + OG_IS_ARMY_GROUP_OFF, 1)[0]),
            "training_enabled": bool(p.read(og_ptr + en_off, 1)[0]),
            "shift_stop_at_regular": bool(p.read(og_ptr + sh_off, 1)[0]),
        })
    return {"ok": True, "count": len(out), "groups": out}


def set_army_training(
    g: Any,
    orders_group: Any,
    enabled: bool = True,
    stop_at_regular: bool = True,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """开关指定集团军/军群的演习（默认 `stop_at_regular=True`，即 Shift-演习）。"""
    en = 1 if enabled else 0
    sh = 1 if (en and stop_at_regular) else 0
    og_ptr, packed, err = _resolve_og(g, orders_group, tag=tag)
    if err or og_ptr is None or packed is None:
        return {"ok": False, "error": err or "invalid orders_group"}

    p = g.p
    en_off, sh_off = _training_offsets(g)
    before_en = bool(p.read(og_ptr + en_off, 1)[0])
    before_sh = bool(p.read(og_ptr + sh_off, 1)[0])
    spec = resolve_command_spec(g, "COrderSetTrainingCommand", "ARMY_SET_TRAINING")
    fields = ((0x28, "<Q", packed), (0x30, "<B", en), (0x31, "<B", sh))
    if dry_run:
        return dispatch_command(
            g, spec, field_writes=fields, dry_run=True,
            extra_meta={
                "orders_group": hex(og_ptr), "handle": _unpack_handle(packed),
                "before": {"enabled": before_en, "shift": before_sh},
                "requested": {"enabled": bool(en), "shift": bool(sh)},
            },
        )

    res = dispatch_command(
        g, spec, field_writes=fields, base_init=build_base_init_bytes(spec.size), backend=backend,
    )
    after_en = bool(p.read(og_ptr + en_off, 1)[0])
    after_sh = bool(p.read(og_ptr + sh_off, 1)[0])
    matched = (after_en == bool(en)) and (after_sh == bool(sh))
    res.update(
        orders_group=hex(og_ptr),
        handle=_unpack_handle(packed),
        before={"enabled": before_en, "shift": before_sh},
        after={"enabled": after_en, "shift": after_sh},
        readback_match=matched,
    )
    if res.get("ok") and not matched:
        res["ok"] = False
        res["error"] = "COrderSetTrainingCommand readback mismatch"
    return res
