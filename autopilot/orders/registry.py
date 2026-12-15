# -*- coding: utf-8 -*-
"""Standing Orders 常量定义、策略注册表加载与猴补丁透传工具。"""
from __future__ import annotations

import copy
import json
import os
import sys

DEFAULT_MAX_AUTOPILOT_DAYS = 180
MIN_MAX_AUTOPILOT_DAYS = 7
MAX_MAX_AUTOPILOT_DAYS = 365

DEFAULT_HEARTBEAT_DAYS = 90
MIN_HEARTBEAT_DAYS = 7
MAX_HEARTBEAT_DAYS = 180

DEFAULT_NO_PROGRESS_LIMIT = 3
MIN_NO_PROGRESS_LIMIT = 2
MAX_NO_PROGRESS_LIMIT = 10

MAX_JOURNAL_ENTRIES = 80

KERNEL_FLOOR_RULES = (
    "wargoal_or_cb",
    "war_or_peace",
    "decisive_event",
    "pp_reserve_breach",
    "external_law_or_regime_change",
    "max_autopilot_days",
    "heartbeat_days",
    "no_progress",
)

IRREVERSIBLE_FOCUS_KEYWORDS = (
    "oppose_hitler", "civil_war", "abdicate", "surrender",
    "capitulate", "concede_", "abandon_",
)

CORE_LAW_SLOTS = frozenset({"economy", "mobilization_laws", "trade_laws"})

DEFAULT_FOCUS_TIER_PREFERENCE = ("S0_playbook", "S0_snowball", "S0_opening", "S_historical")
_VALID_FOCUS_TIERS = frozenset({
    "S0_playbook", "S0_snowball", "S0_opening", "S_historical",
    "A_research_slot", "A_annex", "B_industry", "C_air_naval", "D_other", "Z_filler",
})

_DOCTRINE_SERVICE = {
    "new_mobile_warfare": "army", "mobile_warfare": "army",
    "superior_firepower": "army", "grand_battleplan": "army",
    "mass_assault": "army", "special_forces_quantity": "army",
    "special_forces_quality": "army", "fleet_in_being": "navy",
    "convoy_raiding": "navy", "base_strike": "navy",
    "battlefield_support": "air", "operational_integrity": "air",
    "strategic_destruction": "air",
}

_STAGE_PROFILE_KEYS = frozenset({
    "focus", "research", "construction", "production",
    "pp_policy", "xp_policy", "divisions", "events", "fuel", "interrupts_extra",
})

_TOP_LEVEL_KEYS = frozenset({
    "name", "tag", "description", "version",
    "kernel_floor", "defaults", "phases",
}) | _STAGE_PROFILE_KEYS

_KERNEL_FLOOR_ALLOWED_KEYS = frozenset({
    "max_autopilot_days", "heartbeat_days", "no_progress_limit",
}) | frozenset(KERNEL_FLOOR_RULES)

_INTERRUPTS_EXTRA_ALLOWED_KEYS = frozenset({
    "on_phase_change", "on_focus_queue_empty", "on_research_queue_empty",
    "on_construction_queue_empty", "on_construction_queue_below",
    "on_pp_near_cap", "on_manpower_below", "custom_when",
}) | frozenset(KERNEL_FLOOR_RULES)

_FOCUS_ALLOWED_KEYS = frozenset({
    "enabled", "must", "queue", "avoid", "on_blocked",
    "fallback", "tier_preference", "allow_exclusive_focus", "allow_skip_snowball",
})
_RESEARCH_ALLOWED_KEYS = frozenset({"enabled", "queue", "never", "max_ahead_years", "fallback_strategy"})
_CONSTRUCTION_ALLOWED_KEYS = frozenset({
    "enabled", "target_queue_len", "state_strategy", "queue", "rules", "count_existing_in_queue",
})
_CONSTRUCTION_QUEUE_ITEM_KEYS = frozenset({"id", "building", "count", "state", "when", "until"})
_CONSTRUCTION_RULE_KEYS = frozenset({"building", "when", "until", "max_in_queue"})
_PRODUCTION_ALLOWED_KEYS = frozenset({"enabled", "strategy", "upgrade_strategy"})
_PP_POLICY_ALLOWED_KEYS = frozenset({
    "enabled", "reserve_pp", "strategy", "agenda", "auto_fallback_ideas", "on_agenda_done",
})
_PP_AGENDA_ITEM_KEYS = frozenset({"kind", "key", "slot", "cost", "when"})
_XP_POLICY_ALLOWED_KEYS = frozenset({
    "enabled", "army_template_upgrades", "doctrines", "wake_on_weak_template_xp", "wake_on_xp_cap",
})
_XP_TEMPLATE_ITEM_KEYS = frozenset({"preset", "template", "min_xp", "auto_rebalance", "when"})
_XP_DOCTRINE_ITEM_KEYS = frozenset({"doctrine", "min_xp", "when"})
_DIVISIONS_ALLOWED_KEYS = frozenset({"enabled", "auto_deploy", "assign_strategy", "general_strategy"})
_EVENTS_ALLOWED_KEYS = frozenset({"strategy"})
_FUEL_ALLOWED_KEYS = frozenset({"peacetime_mode", "critical_threshold", "wake_on_critical"})

_REG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "strategy_registry.json")
with open(_REG_FILE, "r", encoding="utf-8") as _fh:
    STRATEGY_REGISTRY = json.load(_fh)


def hook(name, default):
    """透传门面模块 `autopilot.orders.engine` 上的测试猴补丁属性。"""
    eng = sys.modules.get("autopilot.orders.engine")
    if eng is not None and hasattr(eng, name):
        return getattr(eng, name)
    return default


def _check_unknown_keys(raw_dict, allowed, path, errors, skip=()):
    """拒绝任何未登记字段，杜绝拼写错误或废弃键被静默忽略。"""
    unknown = sorted(set(raw_dict.keys()) - set(allowed) - set(skip))
    if unknown:
        errors.append(
            "%s 含未知键 %s（允许键: %s）"
            % (path, ", ".join(repr(k) for k in unknown), ", ".join(sorted(allowed)))
        )


def _is_irreversible_focus(key):
    kl = str(key or "").lower()
    return any(kw in kl for kw in IRREVERSIBLE_FOCUS_KEYWORDS)


def _expect_list(raw, key, path, errors):
    """严格校验配置字段必须是 JSON 列表。"""
    val = raw.get(key)
    if val is None:
        return []
    if isinstance(val, list):
        return list(val)
    errors.append("%s 必须是 JSON 数组（收到 %s: %r）" % (path, type(val).__name__, val))
    return []


def strategy_catalog(domain=None):
    """返回所有已注册策略的语义、公式与参数规范（供 hoi4_inspect(strategy_catalog) 调用）。"""
    if domain:
        d = str(domain).strip().lower()
        if d not in STRATEGY_REGISTRY:
            return {
                "ok": False,
                "error": "未知策略域 %r（可用域: %s）" % (domain, ", ".join(sorted(STRATEGY_REGISTRY))),
                "domains": sorted(STRATEGY_REGISTRY),
            }
        return {"ok": True, "domain": d, "strategies": copy.deepcopy(STRATEGY_REGISTRY[d])}
    return {
        "ok": True,
        "domains": sorted(STRATEGY_REGISTRY),
        "kernel_floor": list(KERNEL_FLOOR_RULES),
        "strategies": copy.deepcopy(STRATEGY_REGISTRY),
    }
