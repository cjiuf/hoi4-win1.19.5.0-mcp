# -*- coding: utf-8 -*-
"""L2 0-Token 快脑意图翻译与落令器（`FastIntentExecutor`）。

在最新一帧状态下消费 `IntentBlackboard`，将高层耐过期意图翻译为合规 `CCommand`，
并通过 L0 `BridgeClient`（单帧原子微批）落令；支持任意假 dispatcher 注入做离线单测。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from autopilot.intent import IntentBlackboard, StrategicIntent
from autopilot.standing_policies import (
    StandingPolicyStore,
    plan_factory_overflow,
    plan_research_assignments,
)
from engine_abi.command import CommandSpec
from game_model._abi_offsets import load_scalars, read_array_ptrs, resolve_country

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
            entry = bmap[key]
            bid = entry.get("id") if isinstance(entry, dict) else entry
            if bid is not None:
                return int(bid)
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
            rest = [s for s in reversed(owned_ids) if s != req][:15]
            return [req] + rest
    return list(reversed(owned_ids))[:16]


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
        policy_store: Optional[StandingPolicyStore] = None,
        auto_standing_policies: bool = True,
    ) -> None:
        self.game = game
        self.bridge = bridge_client
        self.profile = profile
        self.dry_run = bool(dry_run)
        self.policy_store = policy_store or StandingPolicyStore()
        self.auto_standing_policies = bool(auto_standing_policies)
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
        ui_speed = int(intent.params.get("speed", 3))
        if not (1 <= ui_speed <= 5):
            return "failed", {"reason": f"invalid_speed:{ui_speed}"}
        # 引擎内部速度索引为 0..4（对应 UI 1..5 格）
        engine_speed = ui_speed - 1
        spec = _resolve_command_spec(self.profile, "CSetGameSpeedCommand")
        res = self.bridge.dispatch_command_spec(
            spec,
            fn_post_rva=self.fn_post_rva,
            ctor_args=[("imm", engine_speed)],
            dry_run=self.dry_run,
        )
        if res.get("ok"):
            return "executed", {"speed": ui_speed, "engine_speed": engine_speed, **res}
        return "retry", {"reason": res.get("aborted_reason") or res.get("error") or "rejected", **res}

    def _resolve_line_handle(self, tag: str, line_index: int) -> Optional[int]:
        """按 ABI 偏移只读获取产线句柄（兼容真实活体内存与离线假对象）。"""
        handle_fn = getattr(self.game, "production_line_handle", None)
        if callable(handle_fn):
            h_val = handle_fn(tag, line_index)
            if h_val:
                return int(h_val)
        proc = getattr(self.game, "p", None)
        hof = getattr(self.game, "handle_of", None)
        if proc is None or not callable(hof):
            return None
        co, _ = resolve_country(self.game, tag)
        sc = load_scalars(self.game)
        co_prod = sc.get("CO_PRODUCTION_STATUS") or sc.get("CO_PRODUCTION")
        ps_lines = sc.get("PS_MIL_LINES")
        if not co_prod or not ps_lines:
            return None
        prod_ptr = int(proc.u64(int(co.ptr) + int(co_prod)))
        if not prod_ptr:
            return None
        line_ptrs = read_array_ptrs(proc, prod_ptr, int(ps_lines))
        if not (0 <= line_index < len(line_ptrs)):
            return None
        h = hof(line_ptrs[line_index])
        if not isinstance(h, dict) or h.get("type") not in (56, 57, 71):
            return None
        return ((int(h["id"]) & 0xFFFFFFFF) << 32) | (int(h["type"]) & 0xFFFFFFFF)

    def _resolve_tech_ptr(self, tech_key: str) -> int:
        lookup = getattr(self.game, "tech_template_ptr", None)
        if callable(lookup):
            return int(lookup(tech_key) or 0)
        by_name = getattr(self.game, "_tech_by_name", None)
        if isinstance(by_name, dict) and tech_key in by_name:
            return int(by_name[tech_key] or 0)
        return 0

    def _read_resource_shortages(self, tag: str) -> Dict[str, Any]:
        res_fn = getattr(self.game, "resources", None)
        if not callable(res_fn):
            return {}
        try:
            res_raw = res_fn(tag, include_trade=False, include_ledger=True)
        except TypeError:
            res_raw = res_fn(tag)
        return (res_raw.get("shortages") or {}) if isinstance(res_raw, dict) else {}

    def _dispatch_factory_steps(
        self, spec: CommandSpec, tag: str, item: Dict[str, Any], packed: int
    ) -> List[Dict[str, Any]]:
        """分步加厂（步长 5 遇拒自动缩步为 1，适配海军单舰 5/10/15 船坞硬上限）。"""
        reports: List[Dict[str, Any]] = []
        rem = int(item["delta"])
        max_step = 5
        while rem > 0:
            step = min(max_step, rem)
            res = self.bridge.dispatch_command_spec(
                spec,
                fn_post_rva=self.fn_post_rva,
                field_writes=[(0x28, "<Q", packed), (0x30, "<i", step)],
                dry_run=self.dry_run,
            )
            if not res.get("ok") and step > 1:
                max_step = 1
                continue
            reports.append({
                "intent_id": f"{tag}:auto_factory:{item['line_index']}",
                "tag": tag,
                "kind": "auto_factory_overflow",
                "status": "executed" if res.get("ok") else "failed",
                "detail": {
                    "line_index": item["line_index"],
                    "equipment": item.get("equipment"),
                    "delta": step,
                    "policy_tier": item["reason"],
                    **res,
                },
            })
            if not res.get("ok"):
                break
            rem -= step
        return reports

    def apply_factory_overflow_for(self, tag: str) -> List[Dict[str, Any]]:
        """0-Token 自动将指定国家全部空闲军工/船坞按 3 层优先级分配至产线。"""
        alloc_fn = getattr(self.game, "factory_allocation", None)
        lines_fn = getattr(self.game, "production_lines", None)
        if not (callable(alloc_fn) and callable(lines_fn)):
            return []
        alloc = alloc_fn(tag) or {}
        if not isinstance(alloc, dict):
            return []
        mil_idle = int(alloc.get("military_idle") or 0)
        dock_idle = int(alloc.get("naval_idle") or 0)
        if mil_idle <= 0 and dock_idle <= 0:
            return []
        spec = CommandSpec.from_profile(self.profile, "CAddProductionLineFactoriesCommand")
        if spec is None:
            return []

        lines = lines_fn(tag) or []
        stock_fn = getattr(self.game, "equipment_stockpile", None)
        stock_raw = stock_fn(tag) if callable(stock_fn) else {}
        stock_totals = (stock_raw.get("totals_by_equipment") or {}) if isinstance(stock_raw, dict) else {}
        shortages = self._read_resource_shortages(tag)

        pol = self.policy_store.get_factory_policy(tag)
        plans = plan_factory_overflow(
            lines, mil_idle, is_naval=False, policy=pol, stockpile_totals=stock_totals, resource_shortages=shortages
        ) + plan_factory_overflow(
            lines, dock_idle, is_naval=True, policy=pol, resource_shortages=shortages
        )
        reports: List[Dict[str, Any]] = []
        for item in plans:
            packed = self._resolve_line_handle(tag, int(item["line_index"]))
            if packed:
                reports.extend(self._dispatch_factory_steps(spec, tag, item, packed))
        return reports

    def apply_research_auto_for(self, tag: str) -> List[Dict[str, Any]]:
        """0-Token 自动将指定国家的全部空科研槽按 3 层优先级填满（含已研/在研 XOR 互斥防违规）。"""
        slots_fn = getattr(self.game, "research_slots", None)
        avail_fn = getattr(self.game, "available_research_detailed", None)
        if not (callable(slots_fn) and callable(avail_fn)):
            return []
        if getattr(self.game, "_tech_scan_pending", False):
            return []
        slots = slots_fn(tag) or []
        if not any(isinstance(s, dict) and not s.get("slot_busy") for s in slots):
            return []
        spec = CommandSpec.from_profile(self.profile, "CSetResearchCommand")
        if spec is None:
            return []

        co, _ = resolve_country(self.game, tag)
        tag_id = int(getattr(co, "tag_id", 0) or 0)
        if tag_id <= 0:
            return []
        avail = avail_fn(tag) or []
        res_fn = getattr(self.game, "researched", None)
        researched_now = (res_fn(tag) or ()) if callable(res_fn) else ()
        pol = self.policy_store.get_research_policy(tag)
        picks = plan_research_assignments(slots, avail, pol, existing_techs=researched_now)
        reports: List[Dict[str, Any]] = []
        for item in picks:
            tech_ptr = self._resolve_tech_ptr(item["tech_key"])
            if not tech_ptr:
                continue
            res = self.bridge.dispatch_command_spec(
                spec,
                fn_post_rva=self.fn_post_rva,
                field_writes=[
                    (0x28, "<i", tag_id),
                    (0x30, "<Q", tech_ptr),
                    (0x38, "<i", int(item["slot"])),
                    (0x3C, "<B", 0),
                    (0x3D, "<B", 0),
                    (0x3E, "<B", 0),
                ],
                dry_run=self.dry_run,
            )
            reports.append({
                "intent_id": f"{tag}:auto_research:{item['slot']}",
                "tag": tag,
                "kind": "auto_research",
                "status": "executed" if res.get("ok") else "failed",
                "detail": {"slot": item["slot"], "tech_key": item["tech_key"], "policy_tier": item["reason"], **res},
            })
        return reports

    def execute_one(self, intent: StrategicIntent) -> Tuple[str, Dict[str, Any]]:
        if intent.kind == "set_game_speed":
            return self._exec_set_game_speed(intent)
        if intent.kind == "set_factory_policy":
            pol = self.policy_store.set_factory_policy(
                intent.tag, intent.params, date_raw=intent.issued_date_raw
            )
            return "executed", {"max_per_line": pol.max_per_line, "mil_weights": pol.mil_weights}
        if intent.kind == "set_research_policy":
            pol = self.policy_store.set_research_policy(
                intent.tag, intent.params, date_raw=intent.issued_date_raw
            )
            return "executed", {"tracks": list(pol.tracks), "queue_len": len(pol.queue)}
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
        """消费指定国家黑板中全部到期意图，并在启用持久策略时自动兜底溢出产能与空科研槽。"""
        due = board.drain_due(current_date_raw, limit=limit)
        reports: List[Dict[str, Any]] = []
        for item in due:
            try:
                status, detail = self.execute_one(item)
            except (ValueError, KeyError, TypeError, RuntimeError, OSError) as exc:
                status, detail = "failed", {"reason": str(exc)}
            board.mark_outcome(item, status=status, reason=str(detail.get("reason") or status))
            reports.append({
                "intent_id": item.intent_id,
                "tag": item.tag,
                "kind": item.kind,
                "status": status,
                "detail": detail,
            })
        if self.auto_standing_policies:
            for runner_fn in (self.apply_factory_overflow_for, self.apply_research_auto_for):
                try:
                    reports.extend(runner_fn(board.tag))
                except (ValueError, KeyError, RuntimeError, OSError) as exc:
                    reports.append({
                        "intent_id": f"{board.tag}:standing_policy_err",
                        "tag": board.tag,
                        "kind": "standing_policy",
                        "status": "failed",
                        "detail": {"reason": str(exc)},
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
