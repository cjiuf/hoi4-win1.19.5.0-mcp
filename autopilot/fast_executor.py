# -*- coding: utf-8 -*-
"""L2 0-Token 快脑意图翻译与落令器（`FastIntentExecutor`）。

在最新一帧状态下消费 `IntentBlackboard`，将高层耐过期意图翻译为合规 `CCommand`，
并通过 L0 `BridgeClient`（单帧原子微批）落令；支持任意假 dispatcher 注入做离线单测。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from autopilot.intent import IntentBlackboard, StrategicIntent
from engine_abi.command import CommandSpec
from game_model._abi_offsets import load_scalars, resolve_country

_BUILDING_NAME_TO_ID = {
    "infrastructure": 12203,
    "arms_factory": 20002,
    "industrial_complex": 20013,
    "dockyard": 19446,
}

_DIPLO_DECISION_MAP = {
    "decline": 1,
    "reject": 1,
    "refuse": 1,
    "accept": 2,
    "approve": 2,
}


def _resolve_building_type_id(game: Any, raw: Any) -> int:
    if isinstance(raw, int):
        return int(raw)
    key = str(raw or "").strip().lower()
    if key in _BUILDING_NAME_TO_ID:
        return _BUILDING_NAME_TO_ID[key]
    btypes_fn = getattr(game, "building_types", None)
    if callable(btypes_fn):
        bmap = btypes_fn() or {}
        if isinstance(bmap, dict) and key in bmap:
            return int(bmap[key])
    raise ValueError(f"无法解析建筑类型: {raw!r}")


def _pick_construction_state(game: Any, tag: str, requested_state: Optional[int]) -> List[int]:
    """返回候选州 ID 列表：若指定州仍归本国所有则优先，否则自动降级至本国最新后方州。"""
    owned_ids: List[int] = []
    states_fn = getattr(game, "states", None)
    if callable(states_fn):
        for st in states_fn(tag) or []:
            sid = st.get("id") if isinstance(st, dict) else getattr(st, "id", None)
            if sid:
                owned_ids.append(int(sid))
    if requested_state is not None:
        req = int(requested_state)
        if not owned_ids or req in owned_ids:
            rest = [s for s in reversed(owned_ids) if s != req][:6]
            return [req] + rest
    return list(reversed(owned_ids))[:8]


def _resolve_command_spec(profile: Dict[str, Any], cmd_class: str) -> CommandSpec:
    spec = CommandSpec.from_profile(profile, cmd_class)
    if spec is None:
        raise ValueError(f"Profile 缺少命令定义: {cmd_class}")
    return spec


class FastIntentExecutor:
    """将多国黑板中的战略意图按最新帧实时翻译并经 L0 BridgeClient 单帧原子落令。"""

    def __init__(
        self,
        game: Any,
        bridge_client: Any,
        profile: Dict[str, Any],
        *,
        dry_run: bool = False,
    ) -> None:
        self.game = game
        self.bridge = bridge_client
        self.profile = profile
        self.dry_run = bool(dry_run)
        anchors = profile.get("anchors") or {}
        self.fn_post_rva = int((anchors.get("FN_POST") or {}).get("value") or 0)
        self.vt_bref_rva = int((anchors.get("VT_BUILDING_REF") or {}).get("value") or 0)
        if not self.fn_post_rva:
            sc = load_scalars(game)
            self.fn_post_rva = int(sc.get("CMD_FN_POST") or 0)
            self.vt_bref_rva = int(sc.get("CMD_VT_BUILDING_REF") or 0)

    def _exec_queue_construction(self, intent: StrategicIntent, tag_id: int) -> Tuple[str, Dict[str, Any]]:
        btype_id = _resolve_building_type_id(self.game, intent.params.get("building", "infrastructure"))
        level = max(1, int(intent.params.get("level", 1)))
        priority = int(intent.params.get("priority", 2)) & 0xFF
        req_state = intent.params.get("state_id")
        candidates = _pick_construction_state(self.game, intent.tag, req_state)
        if not candidates:
            return "failed", {"reason": "no_owned_states"}

        spec = _resolve_command_spec(self.profile, "CAddConstructionCommand")
        base_va = int(getattr(self.bridge, "image_base", 0) or 0)
        last_res: Dict[str, Any] = {}
        for sid in candidates:
            fields = [
                (0x28, "<i", int(tag_id)),
                (0x30, "<Q", base_va + self.vt_bref_rva),
                (0x38, "<i", int(sid)),
                (0x3C, "<i", btype_id),
                (0x40, "<i", 0),
                (0x48, "<i", level),
                (0x4C, "<B", priority),
            ]
            res = self.bridge.dispatch_command_spec(
                spec,
                fn_post_rva=self.fn_post_rva,
                field_writes=fields,
                dry_run=self.dry_run,
            )
            last_res = res
            if res.get("ok"):
                return "executed", {"state_id": sid, "building_type_id": btype_id, **res}
        return "retry", {"reason": last_res.get("aborted_reason") or last_res.get("error") or "rejected", **last_res}

    def _exec_reply_diplomacy(self, intent: StrategicIntent, tag_id: int) -> Tuple[str, Dict[str, Any]]:
        raw_dec = intent.params.get("decision", "decline")
        dec_code = int(raw_dec) if isinstance(raw_dec, int) else _DIPLO_DECISION_MAP.get(str(raw_dec).lower(), 0)
        if dec_code not in (1, 2):
            return "failed", {"reason": f"invalid_decision:{raw_dec}"}

        handle = intent.params.get("handle_int")
        if handle is None and intent.params.get("handle"):
            raw_h = str(intent.params["handle"])
            handle = int(raw_h, 16) if raw_h.lower().startswith("0x") else int(raw_h)
        if not handle:
            return "failed", {"reason": "missing_diplomacy_handle"}

        spec = _resolve_command_spec(self.profile, "CIncomingDiplomaticActionActingCommand")
        fields = [
            (0x28, "<i", int(tag_id)),
            (0x2C, "<Q", int(handle) & 0xFFFFFFFFFFFFFFFF),
            (0x34, "<i", dec_code),
            (0x38, "<B", 0),
        ]
        res = self.bridge.dispatch_command_spec(
            spec,
            fn_post_rva=self.fn_post_rva,
            field_writes=fields,
            dry_run=self.dry_run,
        )
        if res.get("ok"):
            return "executed", {"decision": dec_code, "handle": hex(int(handle)), **res}
        return "retry", {"reason": res.get("aborted_reason") or res.get("error") or "rejected", **res}

    def _exec_set_focus(self, intent: StrategicIntent, tag_id: int) -> Tuple[str, Dict[str, Any]]:
        focus_ptr = intent.params.get("focus_ptr")
        if not focus_ptr:
            return "failed", {"reason": "missing_focus_ptr"}
        spec = _resolve_command_spec(self.profile, "CSetNationalFocusCommand")
        res = self.bridge.dispatch_command_spec(
            spec,
            fn_post_rva=self.fn_post_rva,
            ctor_args=[("i32_ptr", int(tag_id)), ("imm", int(focus_ptr))],
            dry_run=self.dry_run,
        )
        if res.get("ok"):
            return "executed", {"focus_ptr": hex(int(focus_ptr)), **res}
        return "retry", {"reason": res.get("aborted_reason") or res.get("error") or "rejected", **res}

    def _exec_set_game_speed(self, intent: StrategicIntent) -> Tuple[str, Dict[str, Any]]:
        speed = int(intent.params.get("speed", 3))
        if not (1 <= speed <= 5):
            return "failed", {"reason": f"invalid_speed:{speed}"}
        spec = _resolve_command_spec(self.profile, "CSetGameSpeedCommand")
        res = self.bridge.dispatch_command_spec(
            spec,
            fn_post_rva=self.fn_post_rva,
            ctor_args=[("imm", speed)],
            dry_run=self.dry_run,
        )
        if res.get("ok"):
            return "executed", {"speed": speed, **res}
        return "retry", {"reason": res.get("aborted_reason") or res.get("error") or "rejected", **res}

    def execute_one(self, intent: StrategicIntent) -> Tuple[str, Dict[str, Any]]:
        if intent.kind == "set_game_speed":
            return self._exec_set_game_speed(intent)
        co, _ = resolve_country(self.game, intent.tag)
        tag_id = int(getattr(co, "tag_id", 0) or 0)
        if tag_id <= 0:
            return "failed", {"reason": f"invalid_tag_id:{intent.tag}"}
        if intent.kind == "queue_construction":
            return self._exec_queue_construction(intent, tag_id)
        if intent.kind == "reply_diplomacy":
            return self._exec_reply_diplomacy(intent, tag_id)
        if intent.kind == "set_focus":
            return self._exec_set_focus(intent, tag_id)
        return "failed", {"reason": f"unhandled_intent_kind:{intent.kind}"}

    def flush_blackboard(
        self,
        board: IntentBlackboard,
        current_date_raw: Optional[int],
        *,
        limit: int = 8,
    ) -> List[Dict[str, Any]]:
        """消费指定国家黑板中全部到期意图并记录执行明细。"""
        due = board.drain_due(current_date_raw, limit=limit)
        reports: List[Dict[str, Any]] = []
        for item in due:
            try:
                status, detail = self.execute_one(item)
            except (ValueError, KeyError, RuntimeError, OSError) as exc:
                status, detail = "failed", {"reason": str(exc)}
            board.mark_outcome(item, status=status, reason=str(detail.get("reason") or status))
            reports.append({
                "intent_id": item.intent_id,
                "tag": item.tag,
                "kind": item.kind,
                "status": status,
                "detail": detail,
            })
        return reports

    def flush_all(
        self,
        boards: Sequence[IntentBlackboard],
        current_date_raw: Optional[int],
        *,
        per_country_limit: int = 8,
    ) -> Dict[str, List[Dict[str, Any]]]:
        return {
            b.tag: self.flush_blackboard(b, current_date_raw, limit=per_country_limit)
            for b in boards
        }
