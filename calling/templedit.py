"""师编制编辑命令（CUpdateDivisionTemplateCommand，Windows PE 1.19.5.0）。

兵种池扫描与网格差分规划已分别下沉至 `land_sub/templedit_pool.py` 与 `land_sub/templedit_plan.py`，
本模块保留全部偏移常量、缓存容器、命令组装与对外入口，100% 兼容历史测试。
"""
from __future__ import annotations

from collections import Counter as _Counter
import struct

from land_sub import templedit_plan as _TPLAN
from land_sub import templedit_pool as _TPOOL
import offsets_win as _OW
import session_state as _SS

VT_UPDATE_TEMPLATE = _OW.CMD_VT_UPDATE_TEMPLATE
UPDATE_TEMPLATE_SIZE = max(0x2B0, int(_OW.CMD_SIZE_UPDATE_TEMPLATE))
CANEXEC_UPDATE_TEMPLATE = _OW.CMD_CANEXEC_UPDATE_TEMPLATE
PE_DATA_OFF = 0x28          # 命令内嵌 CDivisionTemplateData 偏移
PE_DATA_SPAN = 0x248        # 浅拷贝长度（紧接 +0x270 模板句柄之前）
PE_LINE_OBJ = PE_DATA_OFF + 0x48
PE_SUPP_OBJ = PE_DATA_OFF + 0x68
PE_LIVE_LINE = 0x68
PE_LIVE_SUPP = 0x88
PE_NULL_SLOT_VT = _OW.TPL_NULL_SLOT_VT

# 优先从 calling/profile.py 读取编制修改命令 RVA（数据驱动覆盖）
try:
    import profile as _prof
    if _prof.load():
        VT_UPDATE_TEMPLATE = _prof.command_field("CUpdateDivisionTemplateCommand", "vt", VT_UPDATE_TEMPLATE)
        UPDATE_TEMPLATE_SIZE = max(
            UPDATE_TEMPLATE_SIZE,
            int(_prof.command_field("CUpdateDivisionTemplateCommand", "size", UPDATE_TEMPLATE_SIZE)),
        )
        CANEXEC_UPDATE_TEMPLATE = _prof.command_field(
            "CUpdateDivisionTemplateCommand", "can_execute", CANEXEC_UPDATE_TEMPLATE
        )
except Exception as _prof_err:
    _PROF_LOAD_ERR = repr(_prof_err)

_u64 = _TPOOL.u64
_read_cstr = _TPOOL.read_cstr
subunit_name = _TPOOL.subunit_name
_is_valid_subunit_key = _TPOOL.is_valid_subunit_key
_batch_subunit_names_win = _TPOOL.batch_subunit_names_win
_scan_pool_range = _TPOOL.scan_pool_range

_LIVE_POOL = {"pid": None, "by_name": {}}
_COUNTRY_POOL = {}  # (pid, tag_upper) -> {subunit_key: CSubUnitDefinition*}


def _clear_live_pool():
    _LIVE_POOL["pid"] = None
    _LIVE_POOL["by_name"] = {}
    _COUNTRY_POOL.clear()


_SS.register_cache("templedit._LIVE_POOL", _clear_live_pool)


def live_pool(g, max_span=0x10000000):
    """重建当前进程的 {subunit_key: CSubUnitDefinition*} 映射并按 PID 缓存。"""
    return _TPOOL.live_pool(g, _LIVE_POOL, scan_fn=_scan_pool_range, max_span=max_span)


def country_subunit_pool(g, tag=None):
    """O(1) 读取当前国家已解锁且带本国科技加成的权威 CSubUnitDefinition* 池。"""
    return _TPOOL.country_subunit_pool(g, _COUNTRY_POOL, tag=tag)


def template_arrays(g, tmpl_ptr):
    p = g.p
    out = {}
    for label, off in (("line", 0x68), ("support", 0x88)):
        data, cap, size = struct.unpack("<Qii", p.read(tmpl_ptr + off, 16))
        items = []
        for k in range(min(size, 40)):
            e = _u64(p.read(data + 8 * k, 8), 0)
            items.append({"ptr": e, "name": subunit_name(p, e)})
        out[label] = {"data": data, "cap": cap, "size": size, "items": items}
    return out


def _pe_template_arrays(g, t):
    """读取存活 CReferencedDivisionTemplate 的 line / support / regimental_support 网格。"""
    p = g.p
    out = {}
    for label, off in (("line", PE_LIVE_LINE), ("support", PE_LIVE_SUPP)):
        try:
            dims = struct.unpack("<HH", p.read(t + off - 8, 4))
        except Exception:
            dims = (5, 5) if label == "line" else (1, 5)
        data, cap, size = struct.unpack("<Qii", p.read(t + off, 16))
        if not (data > 0x10000 and 0 <= size <= 60):
            raise ValueError("template %#x has a bad %s array (%#x/%d/%d)" % (t, label, data, cap, size))
        ptrs = [p.u64(data + 8 * k) for k in range(size)]
        out[label] = {
            "data": data, "cap": cap, "size": size, "dims": dims,
            "ptrs": ptrs, "names": [subunit_name(p, e) for e in ptrs],
        }
    from land_sub.templedit_grid import read_regimental_array
    out["regimental_support"] = read_regimental_array(p, t, subunit_name)
    return out


def _pe_plan(g, arr, counts, label, tag=None):
    return _TPLAN.pe_plan(
        g, arr, counts, label, tag=tag,
        country_pool_fn=country_subunit_pool,
        live_pool_fn=live_pool,
    )


def _pe_cost(g, old_data, new_data, tag):
    """调用引擎函数计算本次编制修改的陆军经验费用（1 XP = 1e6）。"""
    import cmdwin
    p = g.p
    outbuf = cmdwin.alloc(g, 0x20)
    tagp = cmdwin.alloc(g, 0x10)
    p.write(outbuf, b"\0" * 0x20)
    p.write(tagp, struct.pack("<i", int(tag)))
    g.call(p.base + _OW.TPL_FN_UPDATE_COST, (outbuf, old_data, new_data, tagp), absolute=True, force=True)
    return p.u64(outbuf)


def _pe_army_xp(g, tag):
    """通过引擎动态变量读取接口查询国家当前陆军经验。"""
    import cmdwin
    p = g.p
    xpbuf = cmdwin.alloc(g, 0x20)
    tagp = cmdwin.alloc(g, 0x10)
    p.write(xpbuf, b"\0" * 0x20)
    p.write(tagp, struct.pack("<i", int(tag)))
    country = g.call(p.base + _OW.TPL_FN_GET_COUNTRY, (tagp,), absolute=True, force=True)
    g.call(p.base + _OW.TPL_FN_GET_ARMY_XP, (xpbuf, country + 0x10), absolute=True, force=True)
    return p.u64(xpbuf)


def _pe_build(g, t, line_slots, supp_slots, tag, reg_slots=None):
    """不调用外部 ctor，直接组装 CUpdateDivisionTemplateCommand 并挂接 fake_vtable。"""
    import cmdwin
    from commands import BASE_INIT
    from land_sub.templedit_grid import apply_regimental_to_blob
    p = g.p
    blob = bytearray(UPDATE_TEMPLATE_SIZE)
    struct.pack_into("<Q", blob, 0, p.base + VT_UPDATE_TEMPLATE)
    for off, fmt, val in BASE_INIT:
        if off + struct.calcsize(fmt) <= UPDATE_TEMPLATE_SIZE:
            struct.pack_into(fmt, blob, off, val)
    blob[PE_DATA_OFF:PE_DATA_OFF + PE_DATA_SPAN] = p.read(t + 0x18, PE_DATA_SPAN)
    for obj_off, ptrs in ((PE_LINE_OBJ, line_slots), (PE_SUPP_OBJ, supp_slots)):
        if ptrs is None:
            continue
        buf = cmdwin.alloc(g, 8 * len(ptrs) + 16)
        p.write(buf, b"".join(struct.pack("<Q", int(e)) for e in ptrs))
        struct.pack_into("<Qii", blob, obj_off + 8, buf, len(ptrs), len(ptrs))
    apply_regimental_to_blob(g, cmdwin, blob, reg_slots)
    struct.pack_into("<Q", blob, 0x270, g._template_handle(t)[3])
    struct.pack_into("<i", blob, 0x278, int(tag))
    struct.pack_into("<Q", blob, 0x280, 0)
    cmd = cmdwin.alloc(g, UPDATE_TEMPLATE_SIZE)
    p.write(cmd, bytes(blob))
    cmdwin.attach_fake_vtable(g, cmd, VT_UPDATE_TEMPLATE)
    return cmd


def _plan_all_sections(g, p, arrs, line_counts, support_counts, regimental_counts, tag_str):
    def _call_plan(arr_obj, cnts, lbl):
        try:
            return _pe_plan(g, arr_obj, cnts, lbl, tag=tag_str)
        except TypeError:
            return _pe_plan(g, arr_obj, cnts, lbl)

    line_slots, line_info = _call_plan(arrs["line"], line_counts, "line")
    if line_counts and (line_slots is None or not isinstance(line_info, dict)):
        return None, {"ok": False, "applied": False, "error": str(line_info or line_slots or "invalid line plan"), "stage": "line"}
    supp_slots, supp_info = _call_plan(arrs["support"], support_counts, "support")
    if support_counts and (supp_slots is None or not isinstance(supp_info, dict)):
        return None, {"ok": False, "applied": False, "error": str(supp_info or supp_slots or "invalid support plan"), "stage": "support"}
    reg_slots, reg_info = None, None
    if regimental_counts:
        from land_sub.templedit_grid import plan_regimental_support
        pool = country_subunit_pool(g, tag=tag_str) or live_pool(g)
        reg_slots, reg_info = plan_regimental_support(p, arrs.get("regimental_support") or {}, regimental_counts, pool, tag=tag_str)
        if reg_slots is None or not isinstance(reg_info, dict):
            return None, {"ok": False, "applied": False, "error": str(reg_info or "invalid regimental support plan"), "stage": "regimental_support"}
    if line_slots is None and supp_slots is None and reg_slots is None:
        return None, {"ok": False, "applied": False, "error": "nothing to edit (line/support/regimental_support empty)"}
    return (line_slots, line_info, supp_slots, supp_info, reg_slots, reg_info), None


def _pe_edit_template(g, template_ptr, line_counts, dry_run, support_counts, tag=None, regimental_counts=None):
    """Windows 1.19.5.0 编制修改完整流水线（计划 -> CanExecute -> 投递 -> 回读验真）。"""
    import cmdwin
    p, t = g.p, int(template_ptr)
    if p.u64(t) - p.base != _OW.TPL_REF_VT:
        return {"ok": False, "error": "pointer %#x is not a CReferencedDivisionTemplate (vptr %#x)" % (t, p.u64(t))}
    tag_obj = g._c(tag) if tag else g.player()
    tag_id = int(tag_obj.tag_id)
    tag_str = str(getattr(tag_obj, "tag", None) or tag or "PLAYER").upper()
    arrs = _pe_template_arrays(g, t)

    planned, plan_err = _plan_all_sections(g, p, arrs, line_counts, support_counts, regimental_counts, tag_str)
    if plan_err is not None:
        return plan_err
    line_slots, line_info, supp_slots, supp_info, reg_slots, reg_info = planned

    cmd = _pe_build(g, t, line_slots, supp_slots, tag_id, reg_slots=reg_slots)
    can = bool(g.call(p.base + CANEXEC_UPDATE_TEMPLATE, (cmd, 0), absolute=True, force=True) & 0xFF)
    cost, xp = _pe_cost(g, t + 0x18, cmd + PE_DATA_OFF, tag_id), _pe_army_xp(g, tag_id)
    res = {
        "ok": can, "applied": False, "mode": "pe-player-command", "cmd": hex(cmd),
        "template": hex(t), "handle": hex(p.u64(cmd + 0x270)), "tag": tag_id,
        "can_execute": can, "xp_cost": cost, "army_xp": xp,
        "xp_note": "engine units: 1 army XP = 100,000; the engine deducts its own cost",
        "army_xp_display": round(xp / 100000.0, 2), "xp_cost_display": round(cost / 100000.0, 2),
        "dry_run": bool(dry_run), "before": {k: v["names"] for k, v in arrs.items()},
        "plan": {"line": line_info, "support": supp_info, "regimental_support": reg_info},
    }
    if not can:
        res["error"] = "engine CanExecute refused the edit: cost=%d army_xp=%d" % (cost, xp)
        return res
    if dry_run:
        res["note"] = "stopped before posting; command object left inert"
        res["warning"] = "PREVIEW ONLY (dry_run=true): pass dry_run=false to apply"
        return res

    posted = cmdwin.post_drained(g, cmd, seconds=2.5)
    after = _pe_template_arrays(g, t)
    res["posted"], res["after"] = posted, {k: v["names"] for k, v in after.items()}
    try:
        res["xp_after"] = _pe_army_xp(g, tag_id)
    except Exception:
        res["xp_after"] = None
    compact = lambda xs: _Counter(n for n in xs if n)
    line_ok = compact(after["line"]["names"]) == compact(line_info["after"] if isinstance(line_info, dict) else arrs["line"]["names"])
    supp_ok = compact(after["support"]["names"]) == compact(supp_info["after"] if isinstance(supp_info, dict) else arrs["support"]["names"])
    reg_ok = compact((after.get("regimental_support") or {}).get("names") or []) == compact(
        reg_info["after"] if isinstance(reg_info, dict) else ((arrs.get("regimental_support") or {}).get("names") or [])
    )
    drained_val = posted.get("drained") if isinstance(posted, dict) else None
    applied_ok = bool(posted.get("posted")) and line_ok and supp_ok and reg_ok
    res.update(
        ok=applied_ok, applied=applied_ok,
        line_changed_requested=bool(line_counts),
        support_changed_requested=bool(support_counts),
        regimental_changed_requested=bool(regimental_counts),
        line_match=line_ok, support_match=supp_ok, regimental_match=reg_ok,
    )
    if not applied_ok:
        extra = " (command queue did not drain)" if drained_val is False else ""
        res["error"] = "template edit post readback mismatch (posted=%s, drained=%s, line=%s, supp=%s, reg=%s)%s" % (
            bool(posted.get("posted")), drained_val, line_ok, supp_ok, reg_ok, extra
        )
    return res


def edit_template(g, template_ptr, line_counts=None, dry_run=True, support_counts=None, tag=None, regimental_counts=None):
    """编辑编制：支持 line_counts / support_counts / regimental_counts（团级支援连）。"""
    try:
        return _pe_edit_template(g, template_ptr, line_counts, dry_run, support_counts, tag=tag, regimental_counts=regimental_counts)
    except Exception as e:
        return {"ok": False, "error": "PE template edit failed: %s" % e, "mode": "pe-player-command"}
