# -*- coding: utf-8 -*-
"""events_win 全部偏移常量、静态映射表与进程内缓存容器（统一派生自 calling/offsets_win.py）。"""
from __future__ import annotations

import os

import offsets_win as _OW
import session_state as _SS

# 保持与原 calling/events_win.py 相同的目录基准（HERE = calling/, ROOT = 仓库根目录）
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(HERE)

# ------------------------------------------------------------- 事件与窗口偏移
EVT_VTS = _OW.EVENT_EVT_VTS              # CEvent 主/次虚表
WND_VTS = _OW.EVENT_WND_VTS              # CEventWindow 四个虚表
WND_OFF_EVENT = _OW.EVENT_WND_OFF_EVENT  # CEventWindow -> CEvent*
EVT_OFF_ID = _OW.EVENT_OFF_ID            # CEvent -> std::string id
EVT_OFF_OPTS = _OW.EVENT_OFF_OPTS        # CEvent -> CPdxArray<CEventOption*>
EVT_OFF_COUNT = _OW.EVENT_OFF_COUNT      # u32 选项数量

# ------------------------------------------------------------- 待决事件队列偏移
GS_HANDLE_RVA = _OW.G_GAMESTATE
GS_PENDING = _OW.EVENT_GS_PENDING
GS_PENDING_N = _OW.EVENT_GS_PENDING_N
PEND_STRIDE = _OW.EVENT_PEND_STRIDE
# CEventScope 的 FROM 链偏移未反汇编，保守扫描长度上限。
SCOPE_SCAN_LEN = 0x40

# ------------------------------------------------------------- 选事件选项命令偏移
SEL_VT = _OW.EVENT_SEL_VT                # CSelectEventOptionCommand
SEL_SIZE = _OW.EVENT_SEL_SIZE
SEL_CTOR = _OW.EVENT_SEL_CTOR
SEL_CANEXEC = _OW.EVENT_SEL_CANEXEC
SEL_EXECUTE = _OW.EVENT_SEL_EXECUTE
SEL_SCOPE_OFF = _OW.EVENT_SEL_SCOPE_OFF
SEL_SCOPE_SIZE = _OW.EVENT_SEL_SCOPE_SIZE
SCOPE_VT = _OW.EVENT_SCOPE_VT            # CEventScope 虚表（RVA）

# 第二期数据驱动覆盖：从 calling/profile.py 读取事件虚表与选事件命令 RVA
try:
    import profile as _prof
    if _prof.load():
        EVT_VTS = _prof.anchor_list("VT_EVENT", EVT_VTS)
        WND_VTS = _prof.anchor_list("VT_EVENT_WINDOW", WND_VTS)
        GS_HANDLE_RVA = _prof.anchor("G_GAMESTATE", GS_HANDLE_RVA)
        SCOPE_VT = _prof.anchor("VT_EVENT_SCOPE", SCOPE_VT)
        SEL_VT = _prof.command_field("CSelectEventOptionCommand", "vt", SEL_VT)
        SEL_SIZE = _prof.command_field("CSelectEventOptionCommand", "size", SEL_SIZE)
        SEL_CANEXEC = _prof.command_field("CSelectEventOptionCommand", "can_execute", SEL_CANEXEC)
        SEL_EXECUTE = _prof.command_field("CSelectEventOptionCommand", "execute", SEL_EXECUTE)
except Exception as _e:
    import diag as _diag
    _diag.warn("events_win.apply_profile", _e)

# ------------------------------------------------------------- 本地化缓存容器
_EXTRA_LOC_CACHE = {}
_FULL_LOC_CACHE = {}
_SCRIPTED_LOC_CACHE = {}
_SS.register_cache("events_win._EXTRA_LOC_CACHE", container=_EXTRA_LOC_CACHE)
_SS.register_cache("events_win._FULL_LOC_CACHE", container=_FULL_LOC_CACHE)
_SS.register_cache("events_win._SCRIPTED_LOC_CACHE", container=_SCRIPTED_LOC_CACHE)

# ------------------------------------------------------------- 本地化与触发器静态表
# 德国核心圈 7 位顾问 ID -> (脚本键, 中文名, 英文名)
# （来源: common/scripted_localisation/WUW_GER_scripted_loc.txt）
_GER_INNER_CIRCLE_MAP = {
    1: ("GER_fritz_todt", "弗里茨·托特", "Fritz Todt"),
    2: ("GER_albert_speer", "阿尔伯特·施佩尔", "Albert Speer"),
    3: ("GER_hermann_goring", "赫尔曼·戈林", "Hermann Göring"),
    4: ("GER_heinrich_himmler", "海因里希·希姆莱", "Heinrich Himmler"),
    5: ("GER_joseph_goebbels", "约瑟夫·戈培尔", "Joseph Goebbels"),
    6: ("GER_rudolf_hess", "鲁道夫·赫斯", "Rudolf Hess"),
    7: ("GER_martin_bormann", "马丁·鲍曼", "Martin Bormann"),
}

# 离线无游戏目录/无活内存时的常见国家中英文显示名兜底
_BUILTIN_COUNTRY_NAMES = {
    "GER": ("德国", "德国的", "Germany", "German"),
    "SOV": ("苏联", "苏联的", "the Soviet Union", "Soviet"),
    "JAP": ("日本", "日本的", "Japan", "Japanese"),
    "USA": ("美国", "美国的", "the United States", "American"),
    "ENG": ("英国", "英国的", "the United Kingdom", "British"),
    "FRA": ("法国", "法国的", "France", "French"),
    "ITA": ("意大利", "意大利的", "Italy", "Italian"),
    "POL": ("波兰", "波兰的", "Poland", "Polish"),
    "SWI": ("瑞士", "瑞士的", "Switzerland", "Swiss"),
    "PER": ("伊朗", "伊朗的", "Iran", "Iranian"),
    "VEN": ("委内瑞拉", "委内瑞拉的", "Venezuela", "Venezuelan"),
    "CHI": ("中国", "中国的", "China", "Chinese"),
    "ROM": ("罗马尼亚", "罗马尼亚的", "Romania", "Romanian"),
    "HUN": ("匈牙利", "匈牙利的", "Hungary", "Hungarian"),
    "FIN": ("芬兰", "芬兰的", "Finland", "Finnish"),
    "SPA": ("西班牙", "西班牙的", "Spain", "Spanish"),
    "TUR": ("土耳其", "土耳其的", "Turkey", "Turkish"),
    "SWE": ("瑞典", "瑞典的", "Sweden", "Swedish"),
}

# 从事件 ID 片段启发式推断常见 FROM 国家（仅在事件上下文未给出显式 FROM 且不等于本国时启用）
_EVENT_ID_FROM_HINTS = (
    ("switzerland", "SWI"),
    ("toa_ven_", "VEN"),
    ("ven_blockade", "VEN"),
    ("per_imperial", "PER"),
    ("persia", "PER"),
    ("japan", "JAP"),
    ("soviet", "SOV"),
    ("turkey", "TUR"),
    ("greece", "GRE"),
    ("bulgaria", "BUL"),
    ("czech", "CZE"),
    ("poland", "POL"),
    ("austria", "AUS"),
    ("hungary", "HUN"),
    ("romania", "ROM"),
    ("italy", "ITA"),
    ("france", "FRA"),
    ("britain", "ENG"),
    ("spain", "SPR"),
    ("finland", "FIN"),
    ("sweden", "SWE"),
    ("norway", "NOR"),
    ("denmark", "DEN"),
    ("china", "CHI"),
)

# 跳过 DLC/通用前缀，避免将 WUW_* 等误判为发送方国家 TAG
_NON_COUNTRY_PREFS = frozenset({
    "WUW", "BBA", "TOA", "MTG", "NSB", "LAR", "AAT", "DOD", "TFV",
    "WTT", "BFT", "GOE", "DLC", "NEW", "GEN", "WAR", "AI_",
})

# 触发器布尔字面量与逻辑关键字
_BOOL_TRUE = {"yes", "true", "1"}
_BOOL_FALSE = {"no", "false", "0"}
_LOGIC_KEYS = {"not", "and", "or", "all_of", "any_of", "if", "limit", "else", "else_if"}
