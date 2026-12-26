"""Windows PE 1.19.5.0 海军舰队、特遣舰队与战略海区表纯只读辅助模块。"""
from __future__ import annotations

import struct

MISSION_RESERVE = 8

MISSION_NAMES = {
    0: "none", 1: "patrol", 2: "strike_force", 3: "convoy_raiding",
    4: "convoy_escort", 5: "naval_invasion_support_1",
    6: "naval_invasion_support_2", 7: "minelaying", 8: "reserve",
    9: "naval_invasion_support",
}


def u64(p, a: int) -> int:
    return struct.unpack("<Q", p.read(a, 8))[0]


def vptr_rva(p, obj: int):
    try:
        v = u64(p, obj)
        return (v - p.base) if v > p.base else None
    except Exception:
        return None


def read_array(p, obj: int, off: int):
    """读取 CPdxArray -> `(data, cap, size, items)`。"""
    data, cap, size = struct.unpack("<Qii", p.read(obj + off, 16))
    if not (data > 0x10000 and 0 <= size <= 4096 and cap >= size):
        return 0, 0, 0, []
    items = [u64(p, data + 8 * k) for k in range(size)]
    return data, cap, size, items


def fleet_task_forces(g, fleet_ptr, cfg: dict) -> list:
    """读取单支 CFleet 下的全部 CTaskForce 状态（PE 1.19.5.0 偏移）。"""
    p, fp = g.p, int(fleet_ptr)
    if vptr_rva(p, fp) != cfg["FLEET_VT"]:
        raise ValueError("%#x is not a CFleet (vptr %s)" % (fp, vptr_rva(p, fp)))
    _d, _c, _s, items = read_array(p, fp, cfg["FLEET_TF_ARRAY_OFF"])
    out = []
    for i, tf in enumerate(items):
        if not tf or vptr_rva(p, tf) != cfg["TASKFORCE_VT"]:
            continue
        h = u64(p, tf + cfg["TF_HANDLE_OFF"])
        t, ident = struct.unpack("<ii", p.read(tf + cfg["TF_HANDLE_OFF"], 8))
        mission = p.i32(tf + cfg["TF_MISSION_TYPE_OFF"])
        try:
            activity = p.i32(tf + cfg["TF_ACTIVITY_OFF"])
            queued_mission = p.i32(tf + cfg["TF_QUEUED_MISSION_OFF"])
        except Exception:
            activity, queued_mission = 0, 0
        eff_mission = mission if mission else (queued_mission if activity not in (0, 4) else 0)
        out.append({
            "index": i,
            "ptr": hex(tf),
            "handle": [t, ident],
            "packed_handle": hex(h),
            "ships": p.i32(tf + cfg["TF_SHIP_COUNT_OFF"]),
            "mission": mission,
            "mission_name": MISSION_NAMES.get(mission),
            "activity": activity,
            "queued_mission": queued_mission,
            "queued_mission_name": MISSION_NAMES.get(queued_mission) if queued_mission else None,
            "effective_mission": eff_mission,
            "is_reserve": (mission == MISSION_RESERVE),
            "regions": p.i32(fp + cfg["FLEET_REGION_COUNT_OFF"]),
        })
    return out


def fleet_name(p, fp: int, name_off: int):
    """读取 CFleet+0xE0 的 MSVC std::string 舰队名（过滤非法二进制脏数据）。"""
    try:
        n = p.u64(fp + name_off + 0x10)
        if not (0 < n < 128):
            return None
        q = p.u64(fp + name_off)
        src = (fp + name_off) if n <= 15 else q
        s = p.read(src, n).decode("utf-8", "replace")
        if any(c in "\ufffd" or (not c.isprintable() and not c.isspace()) for c in s):
            return None
        return s
    except Exception:
        return None


def naval_fleets(g, cfg: dict, tag=None, tf_fn=None) -> list:
    """列出指定国家全部舰队、特遣舰队句柄与任务状态。"""
    p, out = g.p, []
    tf_reader = tf_fn or (lambda gg, fp: fleet_task_forces(gg, fp, cfg))
    for f in g.fleets(tag):
        fp = int(f["ptr"], 16)
        t, ident = struct.unpack("<ii", p.read(fp + cfg["FLEET_HANDLE_OFF"], 8))
        tfs = tf_reader(g, fp)
        is_reserve = bool(tfs and int(tfs[0].get("mission") or 0) == MISSION_RESERVE)
        out.append({
            "fleet_index": f["index"],
            "fleet_name": f["name"] or fleet_name(p, fp, cfg["FLEET_NAME_OFF"]),
            "fleet_ptr": f["ptr"],
            "handle": [t, ident],
            "packed_handle": hex(u64(p, fp + cfg["FLEET_HANDLE_OFF"])),
            "regions": p.i32(fp + cfg["FLEET_REGION_COUNT_OFF"]),
            "is_reserve": is_reserve,
            "task_forces": tfs,
        })
    return out


def region_table(g, cfg: dict):
    """读取战略海区全局表 `(count, array_ptr, global_ptr)`。"""
    p = g.p
    gp = u64(p, p.base + cfg["REGION_TABLE_SLOT_RVA"])
    if not gp or gp < 0x10000:
        raise RuntimeError("strategic naval region table is not initialised")
    return p.i32(gp + cfg["REGION_COUNT_OFF"]), u64(p, gp + cfg["REGION_ARRAY_OFF"]), gp


def valid_regions(g, cfg: dict) -> list:
    """枚举全部通过 `[region+0xA0] > 0` 校验的合法战略海区 ID。"""
    p = g.p
    cnt, arr, _gp = region_table(g, cfg)
    out = []
    for j in range(1, cnt):
        r = u64(p, arr + 8 * j)
        if not r or r < 0x10000:
            continue
        try:
            if p.i64(r + cfg["REGION_VALID_OFF"]) > 0:
                out.append(j)
        except Exception:
            continue
    return out


def region_is_valid(g, region_id, cfg: dict):
    """防空指针崩溃护栏：校验海区 ID 在界内且 `[region+0xA0] > 0`。"""
    p = g.p
    cnt, arr, _gp = region_table(g, cfg)
    rid = int(region_id)
    if rid < 1 or rid >= cnt:
        return False, "region id %d out of range 1..%d" % (rid, cnt - 1)
    robj = u64(p, arr + 8 * rid)
    if not robj or robj < 0x10000:
        return False, "region id %d has no object" % rid
    v = p.i64(robj + cfg["REGION_VALID_OFF"])
    if v <= 0:
        return False, "region id %d is not a naval region ([+0xA0]=%d)" % (rid, v)
    return True, robj
