# -*- coding: utf-8 -*-
"""airops_win 全部 PE 1.19.5.0 偏移常量、映射表、缓存容器与底层纯读原语。

所有偏移常量统一派生自 `calling/offsets_win.py`（零顶层十六进制硬编码），
并在加载 `calling/profile.py` 成功时应用数据驱动虚表/命令覆盖。
"""
from __future__ import annotations

import offsets_win as _OW
import session_state as _SS

# ------------------------------------------------------------- RTTI 虚表与归属偏移
VT_AIRWING_MAIN = _OW.AIR_VT_WING_MAIN
VT_AIRWING_SECONDARY = _OW.AIR_VT_WING_SECONDARY
VT_AIRWINGPOOL = _OW.AIR_VT_WINGPOOL
# CStrategicAir + 0x90 = u32 拥有国 CCountryTag id
SA_OWNER = _OW.AIR_SA_OWNER

# ------------------------------------------------------------- CAirWing 实时状态偏移
WING_ALLOWED_MISSIONS = _OW.AIR_WING_ALLOWED_MISSIONS
WING_PLANES = _OW.AIR_WING_PLANES
WING_MISSION = _OW.AIR_WING_MISSION
WING_MISSION_ON = _OW.AIR_WING_MISSION_ON
WING_TARGET_REGION_PTR = _OW.AIR_WING_TARGET_REGION_PTR
STRAT_REGION_ID = _OW.AIR_STRAT_REGION_ID
WING_MIN_0x60 = _OW.AIR_WING_MIN_0x60
WING_CUR_0x64 = _OW.AIR_WING_CUR_0x64
WING_BUSY_0x79 = _OW.AIR_WING_BUSY_0x79
WING_RANGE = _OW.AIR_WING_RANGE
WING_TRANSFER_TARGET = _OW.AIR_WING_TRANSFER_TARGET
WING_TRANSFER_REGION = _OW.AIR_WING_TRANSFER_REGION
WING_TRANSFER_MISSION = _OW.AIR_WING_TRANSFER_MISSION

# ------------------------------------------------------------- 战略空军与机场链偏移
GS_STRAT_AIR_MGR = _OW.AIR_GS_MGR
SAM_STRAT_AIRS = _OW.AIR_SAM_STRAT_AIRS
SAM_LAND_AIRBASE_PROVS = _OW.AIR_SAM_LAND_AIRBASE_PROVS
SA_AIRBASE_MGR = _OW.AIR_SA_AIRBASE_MGR
ABM_AIRBASES = _OW.AIR_ABM_AIRBASES
AB_COUNTRIES = _OW.AIR_AB_COUNTRIES
ABC_POOLS = _OW.AIR_ABC_POOLS
AWP_DEF = _OW.AIR_AWP_DEF
AWP_WINGS = _OW.AIR_AWP_WINGS
AWDEF_MISSION_FLAGS = _OW.AIR_AWDEF_MISSION_FLAGS
AWDEF_PARADROP_BIT = _OW.AIR_AWDEF_PARADROP_BIT

# ------------------------------------------------------------- 空军命令虚表与大小
VT_ATTACH = _OW.AIR_VT_ATTACH
SIZE_ATTACH = _OW.AIR_SIZE_ATTACH
CANEXEC_ATTACH = _OW.AIR_CANEXEC_ATTACH
VT_SET_MISSION = _OW.AIR_VT_SET_MISSION
SIZE_SET_MISSION = _OW.AIR_SIZE_SET_MISSION
CANEXEC_SET_MISSION = _OW.AIR_CANEXEC_SET_MISSION
VT_ENABLE_MISSION = _OW.AIR_VT_ENABLE_MISSION
SIZE_ENABLE_MISSION = _OW.AIR_SIZE_ENABLE_MISSION
CANEXEC_ENABLE_MISSION = _OW.AIR_CANEXEC_ENABLE_MISSION
VT_TRANSFER = _OW.AIR_VT_TRANSFER
SIZE_TRANSFER = _OW.AIR_SIZE_TRANSFER
CANEXEC_TRANSFER = _OW.AIR_CANEXEC_TRANSFER
EXEC_TRANSFER = _OW.AIR_EXEC_TRANSFER

# 第二期数据驱动覆盖：优先从 calling/profile.py 读取空军虚表与命令地址
try:
    import profile as _prof
    if _prof.load():
        _aw_vts = _prof.anchor_list("VT_AIRWING")
        if _aw_vts:
            VT_AIRWING_MAIN = _aw_vts[0]
            if len(_aw_vts) > 1:
                VT_AIRWING_SECONDARY = _aw_vts[1]
        VT_AIRWINGPOOL = _prof.anchor("VT_AIRWINGPOOL", VT_AIRWINGPOOL)
        VT_ATTACH = _prof.command_field("CAttachAirWingToArmyCommand", "vt", VT_ATTACH)
        SIZE_ATTACH = _prof.command_field("CAttachAirWingToArmyCommand", "size", SIZE_ATTACH)
        CANEXEC_ATTACH = _prof.command_field("CAttachAirWingToArmyCommand", "can_execute", CANEXEC_ATTACH)
        VT_SET_MISSION = _prof.command_field("CStratAirSetMissionCommand", "vt", VT_SET_MISSION)
        SIZE_SET_MISSION = _prof.command_field("CStratAirSetMissionCommand", "size", SIZE_SET_MISSION)
        CANEXEC_SET_MISSION = _prof.command_field("CStratAirSetMissionCommand", "can_execute", CANEXEC_SET_MISSION)
        VT_ENABLE_MISSION = _prof.command_field("CStratAirEnableMissionCommand", "vt", VT_ENABLE_MISSION)
        SIZE_ENABLE_MISSION = _prof.command_field("CStratAirEnableMissionCommand", "size", SIZE_ENABLE_MISSION)
        CANEXEC_ENABLE_MISSION = _prof.command_field("CStratAirEnableMissionCommand", "can_execute", CANEXEC_ENABLE_MISSION)
        VT_TRANSFER = _prof.command_field("CStratAirTransferCommand", "vt", VT_TRANSFER)
        SIZE_TRANSFER = _prof.command_field("CStratAirTransferCommand", "size", SIZE_TRANSFER)
        CANEXEC_TRANSFER = _prof.command_field("CStratAirTransferCommand", "can_execute", CANEXEC_TRANSFER)
        EXEC_TRANSFER = _prof.command_field("CStratAirTransferCommand", "execute", EXEC_TRANSFER)
except Exception as _diag_e:
    import diag as _diag; _diag.warn('airops_sub.constants', _diag_e)

# ------------------------------------------------------------- 任务位掩码映射表
MISSION_NAMES = {
    1: "air_superiority",
    2: "cas",
    4: "interception",
    8: "strategic_bombing",
    16: "naval_strike",
    32: "naval_patrol",
    64: "port_strike",
    128: "logistics_strike",
}

_TRANSFER_MISSION_ALIASES = {
    "none": 0, "off": 0, "keep": 0,
    "air_superiority": 1, "superiority": 1,
    "cas": 2, "close_air_support": 2,
    "interception": 4, "intercept": 4,
    "strategic_bombing": 8, "strat_bombing": 8,
    "naval_strike": 16,
    "naval_patrol": 32,
    "port_strike": 64,
    "logistics_strike": 128,
}

# ------------------------------------------------------------- 进程内自动刷新防抖缓存
_AUTO_REFRESH_DONE = {}
_AUTO_REFRESH_EMPTY_AT = {}
_SS.register_cache("airops_win._AUTO_REFRESH_DONE", container=_AUTO_REFRESH_DONE)
_SS.register_cache("airops_win._AUTO_REFRESH_EMPTY_AT", container=_AUTO_REFRESH_EMPTY_AT)


# ------------------------------------------------------------- 底层纯只读原语
def _heap_ptr(addr):
    """判断 64 位整数是否为合法的用户态堆指针区间。"""
    return 0x10000 < int(addr or 0) < 0x7F0000000000


def _msvc_str(p, addr):
    """读取 MSVC std::string（16 字节 SSO，+0x10 size，+0x18 capacity）。"""
    try:
        n = p.u64(addr + 0x10)
        if not (0 < n < 64):
            return ""
        b = p.read(addr, n) if n <= 15 else p.read(p.u64(addr), n)
        return b.decode("utf-8", "replace")
    except Exception:
        return ""


def wing_type(p, pool):
    """从 `CAirWingPool*` 读取机型键名（失败返回空串）。"""
    d = p.u64(pool + 0x20)
    if not d:
        return ""
    # 实证：装备定义对象 +0x18 处为 MSVC std::string 机型键
    return _msvc_str(p, d + 0x18)


def _read_wing_range_km(p, w):
    """读取单支联队航程（公里，定点缩放 / 100000.0）。"""
    try:
        raw = int(p.i64(w + WING_RANGE))
        if 0 < raw < 10_000_000_000:
            return round(raw / 100000.0, 1)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('airops_sub.constants._read_wing_range_km', _diag_e)
    return None


def _read_wing_target_region(p, w):
    """纯只读获取联队当前指派的目标战略空域 ID（CAirWing+0xC0 -> CStrategicRegion+0x58）。

    若联队正在转场且未指派现役空域，回退读取转场预设空域 CAirWing+0x70。
    """
    try:
        sr_ptr = int(p.u64(w + WING_TARGET_REGION_PTR))
        if _heap_ptr(sr_ptr):
            rid = int(p.i32(sr_ptr + STRAT_REGION_ID))
            if 0 < rid < 10000:
                return rid
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('airops_sub.constants._read_wing_target_region', _diag_e)
    try:
        tr_h = int(p.u64(w + WING_TRANSFER_TARGET))
        if tr_h:
            tr_rid = int(p.i32(w + WING_TRANSFER_REGION))
            if 0 < tr_rid < 10000:
                return tr_rid
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('airops_sub.constants._read_wing_target_region', _diag_e)
    return None


def mission_name(mask):
    """将空军任务位掩码转换为可读名称（取最低有效位；0 返回 None）。"""
    if not mask:
        return None
    return MISSION_NAMES.get(mask & -mask, "mask_%d" % mask)


def decode_mission_mask(mask):
    """将空军任务位掩码解析为已知任务名列表（未知高位保留 extra_mask_0x... 标注）。"""
    m = int(mask or 0)
    if m <= 0:
        return []
    out = []
    known_bits = 0
    for bit in sorted(MISSION_NAMES):
        if m & bit:
            out.append(MISSION_NAMES[bit])
            known_bits |= bit
    extra = m & ~known_bits
    if extra:
        # 0x800 经反汇编 0x19D2372 / 0x10098C5 实证为空军训练 (training)
        if extra & 0x800:
            out.append("training")
            extra &= ~0x800
        if extra:
            out.append("extra_mask_%s" % hex(extra))
    return out
