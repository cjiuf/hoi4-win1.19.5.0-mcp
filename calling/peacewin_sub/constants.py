# -*- coding: utf-8 -*-
"""和平会议偏移常量、动作类型表、种类校验、缓存容器注册与 Profile 同步。"""
from __future__ import annotations

import sys

import offsets_win as _OW
import session_state as _SS

# 和平会议生命周期命令虚表、构造函数与对象大小（全部源自 offsets_win 单一真源）
DONE_VT, DONE_CTOR, DONE_SIZE = _OW.PEACE_DONE_VT, _OW.PEACE_DONE_CTOR, _OW.PEACE_DONE_SIZE
ENDTURN_VT, ENDTURN_SIZE = _OW.PEACE_ENDTURN_VT, _OW.PEACE_ENDTURN_SIZE
PASS_VT, PASS_CTOR, PASS_SIZE = _OW.PEACE_PASS_VT, _OW.PEACE_PASS_CTOR, _OW.PEACE_PASS_SIZE
CANEXEC_DONE = _OW.PEACE_CANEXEC_DONE
CANEXEC_PASS = _OW.PEACE_CANEXEC_PASS

# CPeaceConference 内部回合 map 偏移与 CPeaceBiddingTurn 布局
CONF_TURN_MAP = _OW.PEACE_CONF_TURN_MAP
CONF_BID_MAP = _OW.PEACE_CONF_BID_MAP
CONF_SUBMIT_MAP = _OW.PEACE_CONF_SUBMIT_MAP
VT_TURN = _OW.PEACE_VT_TURN
TURN_SIZE = _OW.PEACE_TURN_SIZE
FN_INSTALL_TURN = _OW.PEACE_FN_INSTALL_TURN
FN_PUSH_BACK = _OW.PEACE_FN_PUSH_BACK

# 五类和会诉求构造器 RVA
BUILD_CHANGE_GOV = _OW.PEACE_BUILD_CHANGE_GOV
BUILD_LIBERATE = _OW.PEACE_BUILD_LIBERATE
BUILD_PUPPET = _OW.PEACE_BUILD_PUPPET
BUILD_NAVY = _OW.PEACE_BUILD_NAVY
BUILD_STATES = _OW.PEACE_BUILD_STATES
BUILD_ALL = _OW.PEACE_BUILD_ALL

BUILDERS = {
    "state": BUILD_STATES,
    "puppet": BUILD_PUPPET,
    "navy": BUILD_NAVY,
    "liberate": BUILD_LIBERATE,
    "gov": BUILD_CHANGE_GOV,
}
VALID_DEMAND_KINDS = tuple(BUILDERS.keys())

_KIND_SUGGESTIONS = {
    "annex": "state",
    "annex_all": "state",
    "take_state": "state",
    "take_states": "state",
    "states": "state",
    "change_gov": "gov",
    "change_government": "gov",
    "topple_government": "gov",
    "take_navy": "navy",
    "fleet": "navy",
}

# 动作对象大小与直接构造函数 RVA
ACTION_SIZE = {"state": 0x50, "puppet": 0x60}
PUPPET_CTOR = _OW.PEACE_PUPPET_CTOR
NAVY_CTOR = _OW.PEACE_NAVY_CTOR
ACTION_SIZE_CTOR = {"puppet": 0x60, "navy": 0x58}

# 仅允许确认可安全在注入线程调用的 builder；puppet/navy 的引擎 builder 依赖 UI 窗口上下文
SAFE_OPTION_KINDS = ("state",)

# 和会实例虚表、全局和会容器偏移与 CPeaceAction 字段常量
VT_PEACE_CONFERENCE = _OW.PEACE_VT_CONFERENCE
GET_CONF = _OW.PEACE_GET_CONF
# CCurrentGameState+GS_PEACE_CONF 为和平会议容器，+0x14 为活跃计数，+0x08 为指针数组 data*
GS_PEACE_CONF = _OW.PEACE_GS_CONF
ACT_COST = _OW.PEACE_ACT_COST
ACT_TYPE_TAKE_STATE = _OW.PEACE_ACT_TYPE_TAKE_STATE

EXEC = {
    "done": _OW.PEACE_EXEC_DONE,
    "endturn": _OW.PEACE_EXEC_ENDTURN,
    "pass": _OW.PEACE_EXEC_PASS,
}

# 跨会话缓存容器：精确注册至 session_state，切档/换进程时自动清空
_LAST_CONFERENCE = {}
_SS.register_cache("peacewin._LAST_CONFERENCE", container=_LAST_CONFERENCE)
_SUBMITTED_DEMANDS = {}
_SS.register_cache("peacewin._SUBMITTED_DEMANDS", container=_SUBMITTED_DEMANDS)

# Profile 热切换同步清单
_ANCHOR_OVERLAY = (
    ("DONE_VT", "PEACE_DONE_VT"),
    ("ENDTURN_VT", "PEACE_ENDTURN_VT"),
    ("PASS_VT", "PEACE_PASS_VT"),
    ("CANEXEC_DONE", "PEACE_CANEXEC_DONE"),
    ("CANEXEC_PASS", "PEACE_CANEXEC_PASS"),
    ("VT_TURN", "VT_PEACE_TURN"),
    ("VT_PEACE_CONFERENCE", "VT_PEACE_CONFERENCE"),
    ("FN_INSTALL_TURN", "PEACE_FN_INSTALL_TURN"),
    ("GET_CONF", "PEACE_GET_CONF"),
)
_CMD_OVERLAY = (
    ("DONE_CTOR", "CDonePeaceConferenceCommand", "ctor"),
    ("DONE_SIZE", "CDonePeaceConferenceCommand", "size"),
    ("ENDTURN_SIZE", "CEndTurnPeaceConferenceCommand", "size"),
    ("PASS_CTOR", "CPassPeaceConferenceCommand", "ctor"),
    ("PASS_SIZE", "CPassPeaceConferenceCommand", "size"),
)
_EXEC_OVERLAY = (
    ("done", "PEACE_EXEC_DONE"),
    ("endturn", "PEACE_EXEC_ENDTURN"),
    ("pass", "PEACE_EXEC_PASS"),
)


def validate_kinds(kinds):
    """校验并规范化 peace_demands 的 kinds 参数（D-17 根治，杜绝裸 KeyError）。"""
    if kinds is None:
        return ["state"]
    if isinstance(kinds, str):
        raw = [kinds]
    elif isinstance(kinds, (list, tuple)):
        raw = list(kinds)
    else:
        raise ValueError(
            "kinds must be a list of strings (valid: %s; default: ['state'])"
            % ", ".join(VALID_DEMAND_KINDS)
        )
    if not raw:
        raise ValueError(
            "kinds cannot be empty (valid: %s; omit kinds to use default ['state'])"
            % ", ".join(VALID_DEMAND_KINDS)
        )
    norm = []
    invalid = []
    hints = []
    for k in raw:
        ks = str(k or "").strip().lower()
        if ks in BUILDERS:
            if ks not in norm:
                norm.append(ks)
        else:
            invalid.append(k)
            sugg = _KIND_SUGGESTIONS.get(ks)
            if sugg:
                hints.append("%r -> use %r" % (k, sugg))
    if invalid:
        hint_s = ("; hint: " + ", ".join(hints)) if hints else ""
        raise ValueError(
            "invalid peace demand kind(s): %s. Valid kinds: %s (safe default: ['state']; "
            "omit `kinds` to take states)%s"
            % (invalid, ", ".join(VALID_DEMAND_KINDS), hint_s)
        )
    return norm


def _apply_profile():
    """第二期数据驱动覆盖：从 calling/profile.py 同步和会相关 RVA 并回写 peacewin 门面。"""
    try:
        import profile as _prof
        if not _prof.load():
            return
        g = globals()
        for sym, anc in _ANCHOR_OVERLAY:
            g[sym] = _prof.anchor(anc, g[sym])
        for sym, cls_name, field in _CMD_OVERLAY:
            g[sym] = _prof.command_field(cls_name, field, g[sym])
        for key, anc in _EXEC_OVERLAY:
            EXEC[key] = _prof.anchor(anc, EXEC[key])
        for mod_key in ("peacewin", "calling.peacewin"):
            facade = sys.modules.get(mod_key)
            if facade is not None:
                for sym, _ in _ANCHOR_OVERLAY:
                    setattr(facade, sym, g[sym])
                for sym, _, _ in _CMD_OVERLAY:
                    setattr(facade, sym, g[sym])
    except Exception as _e:
        import diag as _diag
        _diag.warn("peacewin.apply_profile", _e)


_apply_profile()
