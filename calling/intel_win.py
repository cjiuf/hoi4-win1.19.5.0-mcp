"""P3.2 情报机构（La Résistance）Windows PE 1.19.5.0 只读与原生命令层。

全部结构体偏移与命令虚表均统一收口于 `calling/offsets_win.py`；只读解析与目录查找已下沉至
`calling/pe_sub/intel_read.py`，本模块保留全部偏移常量重导出与原生三态写命令通道。
"""
from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Tuple

from pe_sub import intel_read as _IR
import offsets_win as _OW
from pdx_parser import find_game_dir as _find_game_dir

# 结构体偏移与虚表常量（全部源自 offsets_win 单一真源）
CO_INTELLIGENCE_AGENCY = _OW.CO_INTELLIGENCE_AGENCY
CO_OPERATIONS_REAL = _OW.CO_OPERATIONS_REAL
G_DEFAULT_ALLOC = _OW.G_DEFAULT_ALLOC

VT_AGENCY = _OW.INTEL_VT_AGENCY
VT_UPGRADE = _OW.INTEL_VT_UPGRADE
VT_OPERATIVE = _OW.INTEL_VT_OPERATIVE
VT_OP_MGR = _OW.INTEL_VT_OP_MGR

AG_COUNTRY = _OW.INTEL_AG_COUNTRY
AG_UPGRADES = _OW.INTEL_AG_UPGRADES
AG_UPGRADE_STRIDE = _OW.INTEL_AG_UPGRADE_STRIDE
AG_NAME = _OW.INTEL_AG_NAME
AG_LOGO = _OW.INTEL_AG_LOGO
AG_CREATED = _OW.INTEL_AG_CREATED
AG_CREATING = _OW.INTEL_AG_CREATING
AG_UPGRADE_PROGRESS = _OW.INTEL_AG_UPGRADE_PROGRESS
AG_CUR_UPGRADE = _OW.INTEL_AG_CUR_UPGRADE
AG_OPERATIVES = _OW.INTEL_AG_OPERATIVES
AG_DOMESTIC_POOL = _OW.INTEL_AG_DOMESTIC_POOL
AG_FOREIGN_POOL = _OW.INTEL_AG_FOREIGN_POOL
AG_QUEUE = _OW.INTEL_AG_QUEUE
AG_CRYPTO = _OW.INTEL_AG_CRYPTO
GS_OP_MGR = _OW.INTEL_GS_OP_MGR
OPMGR_COUNTRIES = _OW.INTEL_OPMGR_COUNTRIES
OPMGR_NET_LIST = _OW.INTEL_OPMGR_NET_LIST
OPMGR_CI_LIST = _OW.INTEL_OPMGR_CI_LIST
OPMGR_FOREIGN_LIST = _OW.INTEL_OPMGR_FOREIGN_LIST

UPG_ID = _OW.INTEL_UPG_ID
UPG_VALID = _OW.INTEL_UPG_VALID
UPG_KEY = _OW.INTEL_UPG_KEY

OP_HANDLE = _OW.INTEL_OP_HANDLE
OP_KEY = _OW.INTEL_OP_KEY
OP_NAME = _OW.INTEL_OP_NAME
OP_OWNER_TAG = _OW.INTEL_OP_OWNER_TAG

# 命令虚表 / 尺寸 / CanExecute
VT_CREATE = _OW.INTEL_VT_CREATE
SIZE_CREATE = _OW.INTEL_SIZE_CREATE
CANEXEC_CREATE = _OW.INTEL_CANEXEC_CREATE

VT_CANCEL_CREATE = _OW.INTEL_VT_CANCEL_CREATE
SIZE_CANCEL_CREATE = _OW.INTEL_SIZE_CANCEL_CREATE
CANEXEC_CANCEL_CREATE = _OW.INTEL_CANEXEC_CANCEL_CREATE

VT_UPGRADE_CMD = _OW.INTEL_VT_UPGRADE_CMD
SIZE_UPGRADE_CMD = _OW.INTEL_SIZE_UPGRADE_CMD
CANEXEC_UPGRADE_CMD = _OW.INTEL_CANEXEC_UPGRADE_CMD

VT_QUEUE_UPGRADE = _OW.INTEL_VT_QUEUE_UPGRADE
SIZE_QUEUE_UPGRADE = _OW.INTEL_SIZE_QUEUE_UPGRADE
CANEXEC_QUEUE_UPGRADE = _OW.INTEL_CANEXEC_QUEUE_UPGRADE

VT_RECRUIT_OP = _OW.INTEL_VT_RECRUIT_OP
SIZE_RECRUIT_OP = _OW.INTEL_SIZE_RECRUIT_OP
CANEXEC_RECRUIT_OP = _OW.INTEL_CANEXEC_RECRUIT_OP

VT_SPYMASTER = _OW.INTEL_VT_SPYMASTER
SIZE_SPYMASTER = _OW.INTEL_SIZE_SPYMASTER
CANEXEC_SPYMASTER = _OW.INTEL_CANEXEC_SPYMASTER

VT_INTEL_SET_MISSION = _OW.INTEL_VT_SET_MISSION
VT_INTEL_MISSION_TARGET = _OW.INTEL_VT_MISSION_TARGET
SIZE_INTEL_SET_MISSION = _OW.INTEL_SIZE_SET_MISSION
CANEXEC_INTEL_SET_MISSION = _OW.INTEL_CANEXEC_SET_MISSION

VT_CREATE_OPERATION = _OW.INTEL_VT_CREATE_OPERATION
SIZE_CREATE_OPERATION = _OW.INTEL_SIZE_CREATE_OPERATION
CANEXEC_CREATE_OPERATION = _OW.INTEL_CANEXEC_CREATE_OPERATION

VT_LAUNCH_OPERATION = _OW.INTEL_VT_LAUNCH_OPERATION
SIZE_LAUNCH_OPERATION = _OW.INTEL_SIZE_LAUNCH_OPERATION
CANEXEC_LAUNCH_OPERATION = _OW.INTEL_CANEXEC_LAUNCH_OPERATION

OPERATIVE_MISSION_TYPES = _IR.OPERATIVE_MISSION_TYPES
KNOWN_OPERATIONS = _IR.KNOWN_OPERATIONS

# 只读辅助重导出（保持全仓既有调用与测试兼容）
_heap_ptr = _IR.is_heap_ptr
_read_msvc_str = _IR.read_msvc_str
_pack_handle = _IR.pack_handle
_unpack_handle = _IR.unpack_handle
_read_upgrade_info = _IR.read_upgrade_info
agency_status = _IR.agency_status


def agency_upgrade_catalog(g: Any = None, tag: Optional[str] = None) -> Dict[str, Any]:
    return _IR.agency_upgrade_catalog(g, tag=tag, find_game_dir_fn=_find_game_dir, status_fn=agency_status)


def _resolve_upgrade_ptr(g: Any, upgrade_key: str, tag: Optional[str] = None) -> Tuple[int, Optional[Dict[str, Any]]]:
    return _IR.resolve_upgrade_ptr(g, upgrade_key, tag=tag, status_fn=agency_status)


# ------------------------------------------------------------------ 写命令构造与发送
def _exec_intel_cmd(
    g: Any,
    vt_rva: int,
    size: int,
    canexec_rva: int,
    fields: List[Tuple[int, str, Any]],
    *,
    cmd_name: str,
    wait: float = 5.0,
    done_fn=None,
) -> Dict[str, Any]:
    """统一的 P3.2 情报命令发送管道（CanExecute -> fake_vtable -> post_drained）。"""
    import cmdwin

    own = g._inj is None
    if own:
        g.attach()
    try:
        cmd = cmdwin.build_by_vt(g, vt_rva, size, fields)
        can_ok = bool(cmdwin.can_exec(g, cmd, canexec_rva))
        res: Dict[str, Any] = {"command": cmd_name, "cmd_ptr": hex(cmd), "can_execute": can_ok}
        if not can_ok:
            res["ok"] = False
            res["error"] = "%s::CanExecute refused" % cmd_name
            return res
        try:
            posted = cmdwin.post_drained(g, cmd, seconds=min(2.5, float(wait or 5.0)), done_fn=done_fn)
        except TypeError:
            posted = cmdwin.post_drained(g, cmd, seconds=min(2.5, float(wait or 5.0)))
        res["posted"] = posted
        res["ok"] = bool(posted.get("posted") if isinstance(posted, dict) else posted)
        if not res["ok"]:
            res["error"] = "%s Post refused" % cmd_name
        return res
    finally:
        if own:
            g.detach()


def _build_handle_array_fields(g: Any, off: int, handles: List[int]) -> List[Tuple[int, str, Any]]:
    import cmdwin

    p = g.p
    hs = [int(h) & 0xFFFFFFFFFFFFFFFF for h in handles if h]
    n = len(hs)
    if n:
        data = cmdwin.alloc(g, 8 * n)
        p.write(data, b"".join(struct.pack("<Q", h) for h in hs))
    else:
        data = 0
    return [
        (off, "<Q", data),
        (off + 8, "<i", n),
        (off + 0x0C, "<i", n),
        (off + 0x10, "<Q", p.base + G_DEFAULT_ALLOC),
    ]


def create_intelligence_agency(g: Any, tag: Optional[str] = None,
                               dry_run: bool = False, wait: float = 5.0) -> Dict[str, Any]:
    """创建情报机构（CIntelligenceAgencyCreationCommand）。"""
    st = agency_status(g, tag=tag)
    if not st.get("ok"):
        return st
    if st.get("created") or st.get("creating"):
        return {
            "ok": False, "blocked_by": "agency_already_exists",
            "tag": st["tag"], "name": st.get("name"),
            "created": st.get("created"), "creating": st.get("creating"),
            "error": "该国情报机构已建成或正在创建中（name=%r）" % (st.get("name"),),
        }
    info = {
        "ok": True, "tag": st["tag"], "tag_id": st["tag_id"],
        "dry_run": bool(dry_run), "command": "CIntelligenceAgencyCreationCommand",
    }
    if dry_run:
        info["note"] = "dry_run=True（0 注入）：预检通过，可创建情报机构。"
        return info

    def _done():
        cur = agency_status(g, tag=st["tag"])
        return bool(cur.get("created") or cur.get("creating"))

    res = _exec_intel_cmd(
        g, VT_CREATE, SIZE_CREATE, CANEXEC_CREATE,
        [(0x28, "<i", int(st["tag_id"]))],
        cmd_name="CIntelligenceAgencyCreationCommand", wait=wait, done_fn=_done,
    )
    res["tag"] = st["tag"]
    res["status_after"] = agency_status(g, tag=st["tag"])
    return res


def cancel_agency_creation(g: Any, tag: Optional[str] = None,
                           dry_run: bool = False, wait: float = 5.0) -> Dict[str, Any]:
    """取消正在创建中的情报机构（CIntelligenceAgencyCancelCreationCommand）。"""
    st = agency_status(g, tag=tag)
    if not st.get("ok"):
        return st
    if not st.get("creating"):
        return {"ok": False, "blocked_by": "agency_not_creating", "tag": st["tag"], "error": "当前未处于情报机构创建中状态"}
    if dry_run:
        return {"ok": True, "tag": st["tag"], "dry_run": True, "command": "CIntelligenceAgencyCancelCreationCommand"}
    res = _exec_intel_cmd(
        g, VT_CANCEL_CREATE, SIZE_CANCEL_CREATE, CANEXEC_CANCEL_CREATE,
        [(0x28, "<i", int(st["tag_id"]))],
        cmd_name="CIntelligenceAgencyCancelCreationCommand", wait=wait,
    )
    res["tag"] = st["tag"]
    return res


def upgrade_intelligence_agency(g: Any, upgrade_key: str, tag: Optional[str] = None,
                                queue: bool = False, queue_index: int = 0,
                                dry_run: bool = False, wait: float = 5.0) -> Dict[str, Any]:
    """启动或排队情报机构升级。"""
    st = agency_status(g, tag=tag)
    if not st.get("ok"):
        return st
    if not st.get("created"):
        return {
            "ok": False, "blocked_by": "agency_not_created",
            "tag": st["tag"], "error": "情报机构尚未建成，请先调用 create_intelligence_agency",
        }
    up_ptr, up_info = _resolve_upgrade_ptr(g, upgrade_key, tag=st["tag"])
    if not up_ptr:
        return {
            "ok": False, "blocked_by": "upgrade_not_found",
            "tag": st["tag"], "upgrade_key": upgrade_key,
            "error": "未找到升级项 %r 对应的活内存 CAgencyUpgrade* 指针" % (upgrade_key,),
        }
    info = {
        "ok": True, "tag": st["tag"], "tag_id": st["tag_id"],
        "upgrade": up_info, "upgrade_ptr": hex(up_ptr),
        "queue": bool(queue), "dry_run": bool(dry_run),
        "command": "CIntelligenceAgencyQueueUpgradeCommand" if queue else "CIntelligenceAgencyUpgradeCommand",
    }
    if dry_run:
        info["note"] = "dry_run=True（0 注入）：已解析升级对象指针并通过前置校验。"
        return info

    if queue:
        fields = [(0x28, "<i", int(st["tag_id"])), (0x30, "<Q", int(up_ptr)), (0x38, "<i", int(queue_index))]
        res = _exec_intel_cmd(
            g, VT_QUEUE_UPGRADE, SIZE_QUEUE_UPGRADE, CANEXEC_QUEUE_UPGRADE,
            fields, cmd_name="CIntelligenceAgencyQueueUpgradeCommand", wait=wait,
        )
    else:
        fields = [(0x28, "<i", int(st["tag_id"])), (0x30, "<Q", int(up_ptr))]
        res = _exec_intel_cmd(
            g, VT_UPGRADE_CMD, SIZE_UPGRADE_CMD, CANEXEC_UPGRADE_CMD,
            fields, cmd_name="CIntelligenceAgencyUpgradeCommand", wait=wait,
        )
    res["tag"] = st["tag"]
    res["upgrade"] = up_info
    res["status_after"] = agency_status(g, tag=st["tag"])
    return res


def recruit_operative(g: Any, operative_handle: Any, tag: Optional[str] = None,
                      dry_run: bool = False, wait: float = 5.0) -> Dict[str, Any]:
    """招募一名候选特工（CRecruitOperativeCommand）。"""
    st = agency_status(g, tag=tag)
    if not st.get("ok"):
        return st
    if not st.get("created"):
        return {"ok": False, "blocked_by": "agency_not_created", "tag": st["tag"], "error": "情报机构尚未建成"}
    packed = _pack_handle(operative_handle)
    if not packed:
        return {"ok": False, "blocked_by": "invalid_operative_handle", "error": "无效的 operative_handle: %r" % (operative_handle,)}
    if dry_run:
        return {
            "ok": True, "tag": st["tag"], "operative_handle": _unpack_handle(packed),
            "packed_handle": packed, "dry_run": True, "command": "CRecruitOperativeCommand",
        }
    res = _exec_intel_cmd(
        g, VT_RECRUIT_OP, SIZE_RECRUIT_OP, CANEXEC_RECRUIT_OP,
        [(0x28, "<i", int(st["tag_id"])), (0x2C, "<Q", int(packed))],
        cmd_name="CRecruitOperativeCommand", wait=wait,
    )
    res["tag"] = st["tag"]
    res["operative_handle"] = _unpack_handle(packed)
    res["status_after"] = agency_status(g, tag=st["tag"])
    return res


def become_spymaster(g: Any, tag: Optional[str] = None,
                     dry_run: bool = False, wait: float = 5.0) -> Dict[str, Any]:
    """成为阵营间谍头子（CBecomeSpyMasterCommand）。"""
    st = agency_status(g, tag=tag)
    if not st.get("ok"):
        return st
    if not st.get("created"):
        return {"ok": False, "blocked_by": "agency_not_created", "tag": st["tag"], "error": "情报机构尚未建成，无法成为阵营间谍头子"}
    if dry_run:
        return {"ok": True, "tag": st["tag"], "tag_id": st["tag_id"], "dry_run": True, "command": "CBecomeSpyMasterCommand"}
    res = _exec_intel_cmd(
        g, VT_SPYMASTER, SIZE_SPYMASTER, CANEXEC_SPYMASTER,
        [(0x28, "<i", int(st["tag_id"]))],
        cmd_name="CBecomeSpyMasterCommand", wait=wait,
    )
    res["tag"] = st["tag"]
    return res


def create_operation(
    g: Any,
    operation_id: Any,
    target_tag: str,
    *,
    operative_handles: Optional[List[Any]] = None,
    auto_commence: bool = False,
    auto_repeat: bool = False,
    tag: Optional[str] = None,
    dry_run: bool = False,
    wait: float = 5.0,
) -> Dict[str, Any]:
    """发起秘密行动（CCreateOperationCommand；支持整型 ID 或行动名自动解析）。"""
    st = agency_status(g, tag=tag)
    if not st.get("ok"):
        return st
    if not st.get("created"):
        return {"ok": False, "blocked_by": "agency_not_created", "tag": st["tag"], "error": "情报机构尚未建成"}
    tgt_u = str(target_tag or "").strip().upper()
    if not tgt_u:
        return {"ok": False, "error": "target_tag is required"}
    try:
        tgt_id = int(g.country(tgt_u).tag_id)
    except Exception as exc:
        return {"ok": False, "error": "无效目标国家 %r: %s" % (tgt_u, exc)}

    from game_model.operations_catalog import resolve_operation_or_error
    op_token, op_key_matched, op_err = resolve_operation_or_error(g, operation_id, sorted(KNOWN_OPERATIONS))
    if op_err is not None or op_token is None:
        return op_err or {"ok": False, "blocked_by": "operation_id_required"}

    packed_ops: List[int] = [ph for raw_h in (operative_handles or ()) if (ph := _pack_handle(raw_h))]
    info = {
        "ok": True, "tag": st["tag"], "target_tag": tgt_u, "target_tag_id": tgt_id,
        "operation_id": op_token, "operation_key": op_key_matched,
        "operative_count": len(packed_ops), "auto_commence": bool(auto_commence),
        "auto_repeat": bool(auto_repeat), "dry_run": bool(dry_run),
        "command": "CCreateOperationCommand",
    }
    if dry_run:
        info["note"] = "dry_run=True（0 注入）：预检通过。"
        return info

    fields: List[Tuple[int, str, Any]] = [
        (0x28, "<B", 1 if auto_commence else 0),
        (0x29, "<B", 1 if auto_repeat else 0),
        (0x2C, "<i", op_token),
        (0x48, "<i", int(st["tag_id"])),
        (0x4C, "<i", tgt_id),
        (0x50, "<Q", 0),
    ]
    own = g._inj is None
    if own:
        g.attach()
    try:
        fields = fields + _build_handle_array_fields(g, 0x30, packed_ops)
        res = _exec_intel_cmd(
            g, VT_CREATE_OPERATION, SIZE_CREATE_OPERATION, CANEXEC_CREATE_OPERATION,
            fields, cmd_name="CCreateOperationCommand", wait=wait,
        )
        res["tag"] = st["tag"]
        res["target_tag"] = tgt_u
        return res
    finally:
        if own:
            g.detach()


def launch_operation(g: Any, operation_handle: Any, tag: Optional[str] = None,
                     dry_run: bool = False, wait: float = 5.0) -> Dict[str, Any]:
    """启动已就绪的秘密行动（CLaunchOperationCommand）。"""
    st = agency_status(g, tag=tag)
    if not st.get("ok"):
        return st
    packed = _pack_handle(operation_handle)
    if not packed:
        return {"ok": False, "blocked_by": "invalid_operation_handle", "error": "无效的 operation_handle: %r" % (operation_handle,)}
    if dry_run:
        return {
            "ok": True, "tag": st["tag"], "operation_handle": _unpack_handle(packed),
            "dry_run": True, "command": "CLaunchOperationCommand",
        }
    res = _exec_intel_cmd(
        g, VT_LAUNCH_OPERATION, SIZE_LAUNCH_OPERATION, CANEXEC_LAUNCH_OPERATION,
        [(0x28, "<Q", int(packed)), (0x30, "<i", int(st["tag_id"]))],
        cmd_name="CLaunchOperationCommand", wait=wait,
    )
    res["tag"] = st["tag"]
    return res


def set_operative_mission(
    g: Any,
    operative_handles: List[Any],
    mission: Any,
    *,
    target_tag: Optional[str] = None,
    target_state: Optional[int] = None,
    tag: Optional[str] = None,
    dry_run: bool = False,
    wait: float = 5.0,
) -> Dict[str, Any]:
    """指派一名或多名特工执行任务（CSetOperativeMissionCommand）。"""
    import _intel_mission as _im

    st = agency_status(g, tag=tag)
    if not st.get("ok"):
        return st
    if not st.get("created"):
        return {"ok": False, "blocked_by": "agency_not_created", "tag": st["tag"], "error": "情报机构尚未建成"}

    packed_ops = _im.parse_operative_handles(st.get("operatives") or [], operative_handles, _pack_handle)
    if not packed_ops:
        return {
            "ok": False, "blocked_by": "no_valid_operatives",
            "error": "未提供有效的特工句柄或 key",
            "available_operatives": st.get("operatives") or [],
        }
    mname, mtype, merr = _im.parse_mission_type(mission, OPERATIVE_MISSION_TYPES)
    if merr:
        return merr
    tgt_id, tgt_state_ptr, terr = _im.resolve_mission_target(g, target_tag, target_state)
    if terr:
        return terr

    info = {
        "ok": True, "tag": st["tag"], "mission": mname, "mission_type": mtype,
        "operative_count": len(packed_ops),
        "target_tag": str(target_tag).upper() if target_tag else None,
        "target_state": int(target_state) if target_state is not None else None,
        "dry_run": bool(dry_run), "command": "CSetOperativeMissionCommand",
    }
    if dry_run:
        info["note"] = "dry_run=True（0 注入）：特工与任务参数预检通过。"
        return info

    own = g._inj is None
    if own:
        g.attach()
    try:
        arr_fields = _build_handle_array_fields(g, 0x30, packed_ops)
        fields = _im.build_mission_fields(
            g.p.base, VT_INTEL_MISSION_TARGET, int(st["tag_id"]),
            int(mtype), int(tgt_id), int(tgt_state_ptr), arr_fields,
        )
        res = _exec_intel_cmd(
            g, VT_INTEL_SET_MISSION, SIZE_INTEL_SET_MISSION, CANEXEC_INTEL_SET_MISSION,
            fields, cmd_name="CSetOperativeMissionCommand", wait=wait,
        )
        res["tag"] = st["tag"]
        res["mission"] = mname
        return res
    finally:
        if own:
            g.detach()
