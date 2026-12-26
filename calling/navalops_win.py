"""HOI4 1.19.5.0 (PE / Windows) 海军特遣舰队任务与海区命令控制模块。

只读遍历与海区合法性校验已下沉至 `pe_sub/navalops_read.py`，本模块保留全部偏移常量、
profile 数据驱动覆盖、命令构造与投递回读验真逻辑，100% 向后兼容。
"""
from __future__ import annotations

import struct

from pe_sub import navalops_read as _NR
import cmdwin
import offsets_win as _OW

VT_SET_TYPE = _OW.NAVAL_VT_SET_TYPE
SIZE_SET_TYPE = _OW.NAVAL_SIZE_SET_TYPE
CANEXEC_SET_TYPE = _OW.NAVAL_CANEXEC_SET_TYPE
EXEC_SET_TYPE = _OW.NAVAL_EXEC_SET_TYPE

VT_ADD_REGION = _OW.NAVAL_VT_ADD_REGION
SIZE_ADD_REGION = _OW.NAVAL_SIZE_ADD_REGION
CANEXEC_ADD_REGION = _OW.NAVAL_CANEXEC_ADD_REGION
EXEC_ADD_REGION = _OW.NAVAL_EXEC_ADD_REGION

VT_REMOVE_REGION = _OW.NAVAL_VT_REMOVE_REGION
SIZE_REMOVE_REGION = _OW.NAVAL_SIZE_REMOVE_REGION
CANEXEC_REMOVE_REGION = _OW.NAVAL_CANEXEC_REMOVE_REGION
EXEC_REMOVE_REGION = _OW.NAVAL_EXEC_REMOVE_REGION

FLEET_VT = _OW.NAVAL_FLEET_VT
TASKFORCE_VT = _OW.NAVAL_TASKFORCE_VT
FLEET_HANDLE_OFF = _OW.NAVAL_FLEET_HANDLE_OFF
FLEET_NAME_OFF = _OW.NAVAL_FLEET_NAME_OFF
FLEET_REGION_COUNT_OFF = _OW.NAVAL_FLEET_REGION_COUNT_OFF
FLEET_REGION_DATA_OFF = _OW.NAVAL_FLEET_REGION_DATA_OFF
FLEET_TF_ARRAY_OFF = _OW.NAVAL_FLEET_TF_ARRAY_OFF
TF_HANDLE_OFF = _OW.NAVAL_TF_HANDLE_OFF
TF_SHIP_COUNT_OFF = _OW.NAVAL_TF_SHIP_COUNT_OFF
TF_MISSION_TYPE_OFF = _OW.NAVAL_TF_MISSION_TYPE_OFF
TF_MISSION_OBJ_OFF = _OW.NAVAL_TF_MISSION_OBJ_OFF
TF_ACTIVITY_OFF = _OW.NAVAL_TF_ACTIVITY_OFF
TF_QUEUED_MISSION_OFF = _OW.NAVAL_TF_QUEUED_MISSION_OFF

REGION_TABLE_SLOT_RVA = _OW.G_GAMESTATE
REGION_ARRAY_OFF = _OW.NAVAL_REGION_ARRAY_OFF
REGION_COUNT_OFF = _OW.NAVAL_REGION_COUNT_OFF
REGION_VALID_OFF = _OW.NAVAL_REGION_VALID_OFF
FN_RESOLVE_HANDLE = _OW.CMD_FN_RESOLVE_HANDLE

# 优先从 calling/profile.py 读取海军虚表、命令与句柄解析函数
try:
    import profile as _prof
    if _prof.load():
        VT_SET_TYPE = _prof.command_field("CNavalMissionSetTypeCommand", "vt", VT_SET_TYPE)
        SIZE_SET_TYPE = max(SIZE_SET_TYPE, int(_prof.command_field("CNavalMissionSetTypeCommand", "size", SIZE_SET_TYPE)))
        CANEXEC_SET_TYPE = _prof.command_field("CNavalMissionSetTypeCommand", "can_execute", CANEXEC_SET_TYPE)
        EXEC_SET_TYPE = _prof.command_field("CNavalMissionSetTypeCommand", "execute", EXEC_SET_TYPE)
        VT_ADD_REGION = _prof.command_field("CNavalMissionAddRegionCommand", "vt", VT_ADD_REGION)
        SIZE_ADD_REGION = _prof.command_field("CNavalMissionAddRegionCommand", "size", SIZE_ADD_REGION)
        CANEXEC_ADD_REGION = _prof.command_field("CNavalMissionAddRegionCommand", "can_execute", CANEXEC_ADD_REGION)
        EXEC_ADD_REGION = _prof.command_field("CNavalMissionAddRegionCommand", "execute", EXEC_ADD_REGION)
        VT_REMOVE_REGION = _prof.command_field("CNavalMissionRemoveRegionCommand", "vt", VT_REMOVE_REGION)
        SIZE_REMOVE_REGION = _prof.command_field("CNavalMissionRemoveRegionCommand", "size", SIZE_REMOVE_REGION)
        CANEXEC_REMOVE_REGION = _prof.command_field("CNavalMissionRemoveRegionCommand", "can_execute", CANEXEC_REMOVE_REGION)
        EXEC_REMOVE_REGION = _prof.command_field("CNavalMissionRemoveRegionCommand", "execute", EXEC_REMOVE_REGION)
        FLEET_VT = _prof.anchor("VT_FLEET", FLEET_VT)
        TASKFORCE_VT = _prof.anchor("VT_TASKFORCE", TASKFORCE_VT)
        REGION_TABLE_SLOT_RVA = _prof.anchor("G_GAMESTATE", REGION_TABLE_SLOT_RVA)
        FN_RESOLVE_HANDLE = _prof.anchor("FN_RESOLVE_HANDLE", FN_RESOLVE_HANDLE)
except Exception as _prof_err:
    _PROF_LOAD_ERR = repr(_prof_err)

MISSION_RESERVE = _NR.MISSION_RESERVE
MISSION_NAMES = _NR.MISSION_NAMES

_u64 = _NR.u64
_vptr_rva = _NR.vptr_rva
_array = _NR.read_array


def _read_cfg() -> dict:
    return {
        "FLEET_VT": FLEET_VT,
        "TASKFORCE_VT": TASKFORCE_VT,
        "FLEET_HANDLE_OFF": FLEET_HANDLE_OFF,
        "FLEET_NAME_OFF": FLEET_NAME_OFF,
        "FLEET_REGION_COUNT_OFF": FLEET_REGION_COUNT_OFF,
        "FLEET_TF_ARRAY_OFF": FLEET_TF_ARRAY_OFF,
        "TF_HANDLE_OFF": TF_HANDLE_OFF,
        "TF_SHIP_COUNT_OFF": TF_SHIP_COUNT_OFF,
        "TF_MISSION_TYPE_OFF": TF_MISSION_TYPE_OFF,
        "TF_ACTIVITY_OFF": TF_ACTIVITY_OFF,
        "TF_QUEUED_MISSION_OFF": TF_QUEUED_MISSION_OFF,
        "REGION_TABLE_SLOT_RVA": REGION_TABLE_SLOT_RVA,
        "REGION_ARRAY_OFF": REGION_ARRAY_OFF,
        "REGION_COUNT_OFF": REGION_COUNT_OFF,
        "REGION_VALID_OFF": REGION_VALID_OFF,
    }


def fleet_task_forces(g, fleet_ptr):
    return _NR.fleet_task_forces(g, fleet_ptr, _read_cfg())


def fleet_name(p, fp):
    return _NR.fleet_name(p, fp, FLEET_NAME_OFF)


def naval_fleets(g, tag=None):
    return _NR.naval_fleets(g, _read_cfg(), tag=tag, tf_fn=fleet_task_forces)


def region_table(g):
    return _NR.region_table(g, _read_cfg())


def valid_regions(g):
    return _NR.valid_regions(g, _read_cfg())


def region_is_valid(g, region_id):
    return _NR.region_is_valid(g, region_id, _read_cfg())


def make_set_type(g, tf_handles, mission):
    """构造 CNavalMissionSetTypeCommand（无需调用外部构造函数）。"""
    p = g.p
    mission = int(mission)
    if not 0 <= mission <= 9:
        raise ValueError("mission must be 0..9")
    handles = [int(h) & 0xFFFFFFFFFFFFFFFF for h in tf_handles]
    if not handles:
        raise ValueError("need at least one task-force handle")
    buf = cmdwin.alloc(g, 8 * len(handles) + 16)
    p.write(buf, b"".join(struct.pack("<Q", h) for h in handles))
    fields = [
        (0x28, "<Q", buf), (0x30, "<i", len(handles)),
        (0x34, "<i", len(handles)),
        (0x38, "<Q", p.base + _OW.G_DEFAULT_ALLOC),
        (0x40, "<i", mission), (0x44, "<B", 0), (0x45, "<B", 1),
    ]
    return cmdwin.build_by_vt(g, VT_SET_TYPE, SIZE_SET_TYPE, fields)


def make_add_region(g, fleet_handle, region_id):
    """构造 CNavalMissionAddRegionCommand。"""
    return cmdwin.build_by_vt(g, VT_ADD_REGION, SIZE_ADD_REGION, [
        (0x28, "<Q", int(fleet_handle) & 0xFFFFFFFFFFFFFFFF),
        (0x30, "<i", int(region_id)),
    ])


def make_remove_regions(g, fleet_handle, region_ids):
    """构造 CNavalMissionRemoveRegionCommand。"""
    p = g.p
    ids = [int(r) for r in region_ids]
    if not ids:
        raise ValueError("need at least one region id")
    buf = cmdwin.alloc(g, 4 * len(ids) + 16)
    p.write(buf, b"".join(struct.pack("<i", r) for r in ids))
    return cmdwin.build_by_vt(g, VT_REMOVE_REGION, SIZE_REMOVE_REGION, [
        (0x28, "<Q", int(fleet_handle) & 0xFFFFFFFFFFFFFFFF),
        (0x30, "<Q", buf),
        (0x38, "<i", len(ids)),
        (0x3C, "<i", len(ids)),
        (0x40, "<Q", p.base + _OW.G_DEFAULT_ALLOC),
    ])


def can_exec(g, cmd, rva):
    """调用引擎原生 CanExecute(cmd, NULL) 进行前置合规校验。"""
    try:
        return bool(g.call(g.p.base + rva, (cmd, 0), absolute=True, force=True) & 0xFF)
    except Exception:
        return None


def post(g, cmd, seconds=2.0):
    """入队并短时推进时钟以排空命令队列，随后恢复原暂停态。"""
    return cmdwin.post_drained(g, cmd, seconds=seconds)


def resolve_handle(g, packed):
    """调用引擎 FN_RESOLVE_HANDLE(handle*) -> object* 解析打包句柄。"""
    p = g.p
    b = cmdwin.alloc(g, 0x10)
    try:
        p.write(b, struct.pack("<Q", int(packed) & 0xFFFFFFFFFFFFFFFF))
        return g.call(p.base + FN_RESOLVE_HANDLE, (b,), absolute=True, force=True)
    finally:
        try:
            cmdwin.free(g, b)
        except Exception as err:
            import diag as _diag
            _diag.warn("navalops_win.resolve_handle.free", err)


def _readback_fleet_region_count(g, fleet_handle):
    try:
        obj = resolve_handle(g, fleet_handle)
        if obj and obj >= 0x10000:
            return obj, g.p.i32(obj + FLEET_REGION_COUNT_OFF)
    except Exception:
        return 0, None
    return 0, None


def set_mission(g, tf_handle, mission, tag=None):
    """为单个特遣舰队下达任务并回读 +0x374 / +0x4F0 验真。"""
    p = g.p
    obj = resolve_handle(g, tf_handle)
    if not obj or obj < 0x10000:
        return {"ok": False, "error": "task-force handle does not resolve", "handle": hex(int(tf_handle))}
    cmd = make_set_type(g, [tf_handle], mission)
    can = can_exec(g, cmd, CANEXEC_SET_TYPE)
    res = {
        "ok": False, "mode": "pe-player-command", "cmd": hex(cmd),
        "handle": hex(int(tf_handle)), "mission": int(mission),
        "mission_name": MISSION_NAMES.get(int(mission)),
        "can_execute": can, "resolved": hex(obj),
    }
    if not can:
        res["error"] = "CNavalMissionSetTypeCommand::CanExecute refused"
        return res
    posted = post(g, cmd, seconds=2.5)
    res["posted"] = posted
    tf = obj - 0x10
    try:
        res["mission_after"] = p.i32(tf + TF_MISSION_TYPE_OFF)
        res["activity_after"] = p.i32(tf + TF_ACTIVITY_OFF)
        res["queued_mission_after"] = p.i32(tf + TF_QUEUED_MISSION_OFF)
        mv = _vptr_rva(p, tf + TF_MISSION_OBJ_OFF)
        res["mission_vptr_rva"] = hex(mv) if mv else mv
    except Exception as err:
        res["readback_error"] = repr(err)

    want_m = int(mission)
    direct_ok = res.get("mission_after") == want_m
    queued_ok = want_m != 0 and res.get("queued_mission_after") == want_m and res.get("activity_after") not in (None, 0, 4)
    res["queued"] = bool(queued_ok and not direct_ok)
    res["effective_mission_after"] = res.get("mission_after") or (res.get("queued_mission_after") if queued_ok else 0)
    res["ok"] = bool(posted.get("posted")) and (direct_ok or queued_ok)
    if res["queued"]:
        res["note"] = (
            "task force is mid-activity (activity=%d); engine queued mission=%d (%s) at "
            "tf+0x4F0 and will engage automatically when the current activity completes"
            % (res.get("activity_after"), want_m, MISSION_NAMES.get(want_m))
        )
    elif not res["ok"]:
        res["error"] = (
            "CNavalMissionSetTypeCommand failed to post to session queue"
            if not posted.get("posted")
            else "command posted but neither tf+0x374 (mission=%s) nor tf+0x4F0 (queued_mission=%s, activity=%s) matched requested mission=%d"
                 % (res.get("mission_after"), res.get("queued_mission_after"), res.get("activity_after"), want_m)
        )
    return res


def add_region(g, fleet_handle, region_id, tag=None):
    """向舰队添加单个战略海区（前置防空指针校验）。"""
    ok, why = region_is_valid(g, region_id)
    if not ok:
        return {"ok": False, "error": why, "region": int(region_id), "note": "refused before CanExecute (null deref guard)"}
    cmd = make_add_region(g, fleet_handle, region_id)
    can = can_exec(g, cmd, CANEXEC_ADD_REGION)
    res = {
        "ok": False, "mode": "pe-player-command", "cmd": hex(cmd),
        "fleet_handle": hex(int(fleet_handle)), "region": int(region_id),
        "can_execute": can, "region_obj": hex(why),
    }
    if not can:
        res["error"] = "CNavalMissionAddRegionCommand::CanExecute refused"
        return res
    posted = post(g, cmd, seconds=2.5)
    res["posted"] = posted
    _obj, cnt_after = _readback_fleet_region_count(g, fleet_handle)
    if cnt_after is not None:
        res["regions_after"] = cnt_after
    res["ok"] = bool(posted.get("posted"))
    return res


def clear_fleet_missions(g, fleet_ptr):
    """将指定舰队下全部非预备且挂任务的特遣舰队一键清为 mission=0 (none)。"""
    p, fp = g.p, int(fleet_ptr)
    try:
        tfs = fleet_task_forces(g, fp)
    except Exception as e:
        return {"ok": False, "attempted": 0, "cleared": 0, "error": str(e)}
    targets = [
        tf for tf in tfs
        if not tf.get("is_reserve")
        and int(tf.get("mission") or 0) != MISSION_RESERVE
        and int(tf.get("effective_mission") or tf.get("mission") or 0) != 0
    ]
    if not targets:
        return {"ok": True, "attempted": 0, "cleared": 0, "task_forces": []}
    handles = [int(tf["packed_handle"], 16) for tf in targets]
    cmd = make_set_type(g, handles, 0)
    can = can_exec(g, cmd, CANEXEC_SET_TYPE)
    if not can:
        return {
            "ok": False, "attempted": len(handles), "cleared": 0,
            "can_execute": can, "error": "CNavalMissionSetTypeCommand(mission=0)::CanExecute refused",
        }
    posted = post(g, cmd, seconds=2.5)
    after_rows, cleared = [], 0
    for tf in targets:
        try:
            m_after = int(p.i32(int(tf["ptr"], 16) + TF_MISSION_TYPE_OFF))
        except Exception:
            m_after = None
        if m_after == 0:
            cleared += 1
        after_rows.append({
            "ptr": tf["ptr"], "handle": tf["handle"],
            "mission_before": tf.get("mission"), "mission_after": m_after,
        })
    return {
        "ok": bool(posted.get("posted")) and cleared == len(targets),
        "attempted": len(targets), "cleared": cleared,
        "cmd": hex(cmd), "posted": posted, "task_forces": after_rows,
    }


def remove_regions(g, fleet_handle, region_ids, tag=None, clear_mission_when_empty=True):
    """从舰队移除指定战略海区；若海区清零且允许则联动清空特遣舰队任务。"""
    checked, refused = [], []
    for rid in region_ids:
        ok, why = region_is_valid(g, rid)
        if not ok:
            refused.append({"region": int(rid), "error": why})
        else:
            checked.append(int(rid))
    if not checked:
        return {"ok": False, "error": "no valid region ids", "refused": refused}
    cmd = make_remove_regions(g, fleet_handle, checked)
    can = can_exec(g, cmd, CANEXEC_REMOVE_REGION)
    res = {
        "ok": False, "mode": "pe-player-command", "cmd": hex(cmd),
        "fleet_handle": hex(int(fleet_handle)), "regions": checked,
        "refused": refused, "can_execute": can,
    }
    if not can:
        res["error"] = "CNavalMissionRemoveRegionCommand::CanExecute refused (a region must already be assigned to the fleet)"
        return res
    posted = post(g, cmd, seconds=2.5)
    res["posted"] = posted
    obj, cnt_after = _readback_fleet_region_count(g, fleet_handle)
    if cnt_after is not None:
        res["regions_after"] = cnt_after
    res["ok"] = bool(posted.get("posted"))
    if res["ok"] and clear_mission_when_empty and obj and obj >= 0x10000 and res.get("regions_after") == 0:
        mc = clear_fleet_missions(g, obj)
        res["mission_cleared"] = bool(mc.get("ok") and mc.get("cleared", 0) > 0)
        res["mission_clear_detail"] = mc
    return res


def mission_state(g, tag=None):
    """只读快照：列出全部舰队、特遣舰队任务及合法战略海区总数。"""
    return {"ok": True, "fleets": naval_fleets(g, tag), "valid_regions_count": len(valid_regions(g))}
