"""P3.3 实验设施与特别工程（Special Projects）Windows PE 1.19.5.0 命令与门面层。

纯只读状态与科学家/设施/工程池扫描已下沉至 `pe_sub/projects_read.py`，
本模块保留全部偏移常量、只读导出与六大特别工程原生命令派发。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from pe_sub import projects_read as _PR
import offsets_win as _OW

CO_PROGRAM_STATUS = _PR.CO_PROGRAM_STATUS
CO_SCIENTIST_POOL = _PR.CO_SCIENTIST_POOL
LEADER_CH_NAME = _PR.LEADER_CH_NAME
LEADER_CH_KEY = _PR.LEADER_CH_KEY

VT_PROGRAM_STATUS = _PR.VT_PROGRAM_STATUS
VT_FACILITY = _PR.VT_FACILITY
VT_POOL = _PR.VT_POOL
VT_INSTANCE = _PR.VT_INSTANCE
VT_SCIENTIST = _PR.VT_SCIENTIST

PS_TAG = _PR.PS_TAG
PS_POOL = _PR.PS_POOL
PS_FACILITIES = _PR.PS_FACILITIES
PS_COMPLETED_TOKENS = _PR.PS_COMPLETED_TOKENS

FAC_HANDLE = _PR.FAC_HANDLE
FAC_OWNER_TAG = _PR.FAC_OWNER_TAG
FAC_PROVINCE = _PR.FAC_PROVINCE
FAC_TYPE_KEY = _PR.FAC_TYPE_KEY
FAC_SCIENTIST_HANDLE = _PR.FAC_SCIENTIST_HANDLE

POOL_ITEMS = _PR.POOL_ITEMS
ITEM_STRIDE = _PR.ITEM_STRIDE
ITEM_HANDLE = _PR.ITEM_HANDLE
ITEM_TAG = _PR.ITEM_TAG
ITEM_TOKEN = _PR.ITEM_TOKEN

CHAR_LIST = _PR.CHAR_LIST
CHAR_STRIDE = _PR.CHAR_STRIDE
CHAR_HANDLE = _PR.CHAR_HANDLE
CHAR_SCIENTIST_PTR = _PR.CHAR_SCIENTIST_PTR

VT_RECRUIT_SCI = _OW.PROJECT_VT_RECRUIT_SCI
SIZE_RECRUIT_SCI = _OW.PROJECT_SIZE_RECRUIT_SCI
CANEXEC_RECRUIT_SCI = _OW.PROJECT_CANEXEC_RECRUIT_SCI

VT_ATTACH_SCI = _OW.PROJECT_VT_ATTACH_SCI
SIZE_ATTACH_SCI = _OW.PROJECT_SIZE_ATTACH_SCI
CANEXEC_ATTACH_SCI = _OW.PROJECT_CANEXEC_ATTACH_SCI

VT_UNATTACH_SCI = _OW.PROJECT_VT_UNATTACH_SCI
SIZE_UNATTACH_SCI = _OW.PROJECT_SIZE_UNATTACH_SCI
CANEXEC_UNATTACH_SCI = _OW.PROJECT_CANEXEC_UNATTACH_SCI

VT_START = _OW.PROJECT_VT_START
SIZE_START = _OW.PROJECT_SIZE_START
CANEXEC_START = _OW.PROJECT_CANEXEC_START

VT_STOP = _OW.PROJECT_VT_STOP
SIZE_STOP = _OW.PROJECT_SIZE_STOP
CANEXEC_STOP = _OW.PROJECT_CANEXEC_STOP

VT_REWARD_OPT = _OW.PROJECT_VT_REWARD_OPT
SIZE_REWARD_OPT = _OW.PROJECT_SIZE_REWARD_OPT
CANEXEC_REWARD_OPT = _OW.PROJECT_CANEXEC_REWARD_OPT

FACILITY_BUILDING_KEYS = _PR.FACILITY_BUILDING_KEYS

_heap_ptr = _PR.heap_ptr
_read_msvc_str = _PR.read_msvc_str
_pack_handle = _PR.pack_handle
_unpack_handle = _PR.unpack_handle
_scan_country_scientists = _PR.scan_country_scientists
special_projects_status = _PR.special_projects_status


def _resolve_scientist_handle(g: Any, spec: Any, tag: Optional[str] = None) -> Optional[int]:
    """支持直接传句柄或传科学家 key/姓名解析为打包句柄。"""
    packed = _pack_handle(spec)
    if packed:
        return packed
    if isinstance(spec, str):
        want = spec.strip().lower()
        st = special_projects_status(g, tag=tag, project_limit=1)
        for s in (st.get("scientists") or ()):
            if str(s.get("key") or "").lower() == want or str(s.get("name") or "").lower() == want:
                return int(s["packed_handle"])
    return None


def _resolve_facility_handle(g: Any, spec: Any, tag: Optional[str] = None) -> Optional[int]:
    """支持直接传句柄或传设施类型键（如 'naval_facility'）匹配本国唯一对应设施。"""
    packed = _pack_handle(spec)
    if packed:
        return packed
    if isinstance(spec, str):
        want = spec.strip().lower()
        st = special_projects_status(g, tag=tag, project_limit=1)
        hits = [f for f in (st.get("facilities") or ()) if str(f.get("type") or "").lower() == want]
        if len(hits) == 1:
            return int(hits[0]["packed_handle"])
    return None


def _exec_project_cmd(
    g: Any, vt_rva: int, size: int, canexec_rva: int, fields: List[Tuple[int, str, Any]],
    *, cmd_name: str, wait: float = 5.0,
) -> Dict[str, Any]:
    """统一的 P3.3 特别工程命令发送管道（收敛至 L0 `engine_abi.command.dispatch_command`）。"""
    import struct as _st
    import cmdwin
    from engine_abi.command import BASE_INIT, CommandSpec, dispatch_command

    base_buf = bytearray(int(size))
    for off, fmt, val in BASE_INIT:
        if off + _st.calcsize(fmt) <= len(base_buf):
            _st.pack_into(fmt, base_buf, off, val)
    spec = CommandSpec(cls=cmd_name, vt=int(vt_rva), size=int(size), can_execute=int(canexec_rva))
    raw = dispatch_command(
        g, spec,
        field_writes=fields,
        base_init=bytes(base_buf),
        seconds=min(2.5, float(wait or 5.0)),
        backend=cmdwin,
    )
    if raw.get("rejected") == "can_execute_false":
        return {
            "command": cmd_name,
            "cmd_ptr": raw.get("cmd_ptr"),
            "can_execute": False,
            "ok": False,
            "error": "%s::CanExecute refused" % cmd_name,
        }
    out: Dict[str, Any] = {
        "command": cmd_name,
        "cmd_ptr": raw.get("cmd_ptr"),
        "can_execute": True,
        "posted": raw.get("posted"),
        "ok": bool(raw.get("ok")),
    }
    if not out["ok"]:
        out["error"] = raw.get("error") or ("%s Post refused" % cmd_name)
    return out


def recruit_scientist(g: Any, character_handle: Any, tag: Optional[str] = None,
                      dry_run: bool = False, wait: float = 5.0) -> Dict[str, Any]:
    """招募科学家（CRecruitScientistCommand）。"""
    co = g._c(tag)
    packed = _resolve_scientist_handle(g, character_handle, tag=co.tag)
    if not packed:
        return {"ok": False, "blocked_by": "invalid_character_handle",
                "error": "无效的科学家/角色句柄: %r" % (character_handle,)}
    if dry_run:
        return {
            "ok": True, "tag": co.tag, "character_handle": _unpack_handle(packed),
            "dry_run": True, "command": "CRecruitScientistCommand",
        }
    res = _exec_project_cmd(
        g, VT_RECRUIT_SCI, SIZE_RECRUIT_SCI, CANEXEC_RECRUIT_SCI,
        [(0x28, "<Q", int(packed)), (0x30, "<i", int(co.tag_id))],
        cmd_name="CRecruitScientistCommand", wait=wait,
    )
    res["tag"] = co.tag
    return res


def attach_scientist(g: Any, facility_handle: Any, scientist_handle: Any,
                     flag: int = 1, tag: Optional[str] = None,
                     dry_run: bool = False, wait: float = 5.0) -> Dict[str, Any]:
    """派驻科学家至实验设施（CAttachScientistCommand）。"""
    co = g._c(tag)
    fac_h = _resolve_facility_handle(g, facility_handle, tag=co.tag)
    sci_h = _resolve_scientist_handle(g, scientist_handle, tag=co.tag)
    if not fac_h:
        return {"ok": False, "blocked_by": "invalid_facility_handle",
                "error": "无效的 facility_handle: %r" % (facility_handle,)}
    if not sci_h:
        return {"ok": False, "blocked_by": "invalid_scientist_handle",
                "error": "无效的 scientist_handle/key: %r" % (scientist_handle,)}
    if dry_run:
        return {
            "ok": True, "tag": co.tag, "facility_handle": _unpack_handle(fac_h),
            "scientist_handle": _unpack_handle(sci_h), "flag": int(flag),
            "dry_run": True, "command": "CAttachScientistCommand",
        }
    res = _exec_project_cmd(
        g, VT_ATTACH_SCI, SIZE_ATTACH_SCI, CANEXEC_ATTACH_SCI,
        [(0x28, "<Q", int(fac_h)), (0x30, "<B", 1 if flag else 0), (0x34, "<Q", int(sci_h))],
        cmd_name="CAttachScientistCommand", wait=wait,
    )
    res["tag"] = co.tag
    res["status_after"] = special_projects_status(g, tag=co.tag, project_limit=10)
    return res


def unattach_scientist(g: Any, scientist_handle: Any, facility_handle: Any,
                       tag: Optional[str] = None, dry_run: bool = False,
                       wait: float = 5.0) -> Dict[str, Any]:
    """将科学家从实验设施撤离（CUnattachScientistCommand）。"""
    co = g._c(tag)
    sci_h = _resolve_scientist_handle(g, scientist_handle, tag=co.tag)
    fac_h = _resolve_facility_handle(g, facility_handle, tag=co.tag)
    if not sci_h or not fac_h:
        return {"ok": False, "blocked_by": "invalid_handle", "error": "scientist_handle 与 facility_handle 均须有效"}
    if dry_run:
        return {
            "ok": True, "tag": co.tag, "scientist_handle": _unpack_handle(sci_h),
            "facility_handle": _unpack_handle(fac_h), "dry_run": True,
            "command": "CUnattachScientistCommand",
        }
    res = _exec_project_cmd(
        g, VT_UNATTACH_SCI, SIZE_UNATTACH_SCI, CANEXEC_UNATTACH_SCI,
        [(0x28, "<Q", int(sci_h)), (0x30, "<Q", int(fac_h))],
        cmd_name="CUnattachScientistCommand", wait=wait,
    )
    res["tag"] = co.tag
    return res


def start_special_project(g: Any, facility_handle: Any, project_handle: Any,
                          tag: Optional[str] = None, dry_run: bool = False,
                          wait: float = 5.0) -> Dict[str, Any]:
    """在指定实验设施启动特别工程（CStartProjectCommand）。"""
    co = g._c(tag)
    fac_h = _resolve_facility_handle(g, facility_handle, tag=co.tag)
    proj_h = _pack_handle(project_handle)
    if not fac_h or not proj_h:
        return {"ok": False, "blocked_by": "invalid_handle", "error": "facility_handle 与 project_handle 均须有效"}
    if dry_run:
        return {
            "ok": True, "tag": co.tag, "facility_handle": _unpack_handle(fac_h),
            "project_handle": _unpack_handle(proj_h), "dry_run": True,
            "command": "CStartProjectCommand",
        }
    res = _exec_project_cmd(
        g, VT_START, SIZE_START, CANEXEC_START,
        [(0x28, "<Q", int(fac_h)), (0x30, "<Q", int(proj_h))],
        cmd_name="CStartProjectCommand", wait=wait,
    )
    res["tag"] = co.tag
    return res


def stop_special_project(g: Any, project_instance_handle: Any,
                         tag: Optional[str] = None, dry_run: bool = False,
                         wait: float = 5.0) -> Dict[str, Any]:
    """中止进行中的特别工程（CStopProjectCommand）。"""
    co = g._c(tag)
    proj_h = _pack_handle(project_instance_handle)
    if not proj_h:
        return {"ok": False, "blocked_by": "invalid_project_handle",
                "error": "无效的 project_instance_handle: %r" % (project_instance_handle,)}
    if dry_run:
        return {
            "ok": True, "tag": co.tag, "project_instance_handle": _unpack_handle(proj_h),
            "dry_run": True, "command": "CStopProjectCommand",
        }
    res = _exec_project_cmd(
        g, VT_STOP, SIZE_STOP, CANEXEC_STOP,
        [(0x28, "<Q", int(proj_h))],
        cmd_name="CStopProjectCommand", wait=wait,
    )
    res["tag"] = co.tag
    return res


def select_prototype_reward(g: Any, project_instance_handle: Any, reward_id: int,
                            option_index: int = 0, tag: Optional[str] = None,
                            dry_run: bool = False, wait: float = 5.0,
                            option_token_id: Optional[int] = None) -> Dict[str, Any]:
    """选择特别工程原型迭代奖励选项（CPrototypeRewardOptionCommand，+0x34 为 option_token_id）。"""
    from _projects_rewards import lookup_rewards_for_project, resolve_option_token_id
    co = g._c(tag)
    proj_h = _pack_handle(project_instance_handle)
    if not proj_h:
        return {"ok": False, "blocked_by": "invalid_project_handle",
                "error": "无效的 project_instance_handle: %r" % (project_instance_handle,)}
    rid = int(reward_id)
    rewards = lookup_rewards_for_project(g, co.ptr, proj_h, CO_PROGRAM_STATUS, PS_POOL, POOL_ITEMS, ITEM_STRIDE, ITEM_HANDLE)
    oid = resolve_option_token_id(rid, option_token_id, option_index, rewards=rewards)
    if oid is None:
        return {"ok": False, "blocked_by": "invalid_option_token_id", "error": "无效的 option_token_id / option_index"}
    if dry_run:
        return {
            "ok": True, "tag": co.tag, "project_instance_handle": _unpack_handle(proj_h),
            "reward_id": rid, "option_token_id": oid, "dry_run": True,
            "command": "CPrototypeRewardOptionCommand",
        }
    res = _exec_project_cmd(
        g, VT_REWARD_OPT, SIZE_REWARD_OPT, CANEXEC_REWARD_OPT,
        [(0x28, "<Q", int(proj_h)), (0x30, "<i", rid), (0x34, "<i", oid)],
        cmd_name="CPrototypeRewardOptionCommand", wait=wait,
    )
    res.update(tag=co.tag, reward_id=rid, option_token_id=oid)
    return res
