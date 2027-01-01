# -*- coding: utf-8 -*-
"""单国师内存采集层：Rust 批读 / Python 回退扫描、模板高水位与角色/驻防标注。"""
from __future__ import annotations

import sys

from ._fs_meta import _PEAK_ORG, _PEAK_STR
from ._path_graph import A_OOS, A_ORG, A_STR, A_TMPL, _fx

# CArmy 伤害字段偏移（相对师对象基址，非 PE RVA）
_OFF_STR_DMG = 0x448
_OFF_ORG_DMG = 0x450


def _try_batch_scan_divisions(p, div_ptrs, unitorders, dr, tag):
    """尝试使用 fastmem Rust 批读师列表，不可用或失败时返回 None 并记录告警。"""
    use_batch = (
        bool(div_ptrs)
        and getattr(unitorders.province_of, "__module__", "") == "unitorders"
        and getattr(unitorders.movement, "__module__", "") == "unitorders"
    )
    if not use_batch:
        return None
    import fastmem as _fm
    try:
        return _fm.read_divisions_batch(
            p,
            div_ptrs,
            off_prov_ptr=unitorders.CARMY_PROVINCE,
            off_prov_id=unitorders.PROV_ID,
            off_path_ptr=unitorders.CARMY_PATH,
            off_path_len=unitorders.CARMY_PATH_SIZE,
            off_org=A_ORG,
            off_str=A_STR,
            off_oos=A_OOS,
            off_tmpl=A_TMPL,
            off_str_dmg=_OFF_STR_DMG,
            off_org_dmg=_OFF_ORG_DMG,
            off_order_ptr=dr.CDIV_ORDER,
            off_order_type=dr.ORDER_TYPE,
        )
    except Exception as exc:
        try:
            import diag as _diag
            _diag.warn("front_state.scan_country.batch_fallback", exc, detail=str(tag))
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('micro._fs_divisions._try_batch_scan_divisions', _diag_e)
        return None


def _rows_from_batch(rows):
    """将 fastmem 批读结果格式化为标准师字典列表与订单类型映射。"""
    out, order_types = [], {}
    for r in rows:
        if r is None:
            continue
        path = r["path"]
        order_types[r["ptr"]] = r["order_type"]
        out.append({
            "ptr": r["ptr"],
            "prov": r["prov"],
            "path": path,
            "moving": bool(path),
            "org": round(r["org_raw"] / 1e5, 2),
            "str": round(r["str_raw"] / 1e5, 3),
            "oos": r["oos"],
            "template": r["template"],
            "str_damage": round(r["str_dmg_raw"] / 1e5, 3),
            "org_damage": round(r["org_dmg_raw"] / 1e5, 3),
        })
    return out, order_types


def _scan_divisions_slow(g, p, div_ptrs, unitorders):
    """Rust 批读未启用时的逐师 Python 回退读取。"""
    out = []
    for d in div_ptrs:
        try:
            path = unitorders.movement(g, d)
            out.append({
                "ptr": d,
                "prov": unitorders.province_of(g, d),
                "path": path,
                "moving": bool(path),
                "org": round(_fx(p, d + A_ORG), 2),
                "str": round(_fx(p, d + A_STR), 3),
                "oos": p.i32(d + A_OOS),
                "template": p.u64(d + A_TMPL),
                "str_damage": round(_fx(p, d + _OFF_STR_DMG), 3),
                "org_damage": round(_fx(p, d + _OFF_ORG_DMG), 3),
            })
        except Exception:
            continue
    return out


def _update_template_peaks(pid, out):
    """更新跨 tick 模板满编组织度/兵力高水位，兼容首次遇到 0 值新模板不抛 KeyError。"""
    peak_org, peak_str = {}, {}
    for r in out:
        t = r["template"]
        key = (pid, t)
        cur_org = _PEAK_ORG.get(key, 0.0)
        if r["org"] > cur_org or key not in _PEAK_ORG:
            _PEAK_ORG[key] = max(cur_org, float(r["org"]))
        cur_str = _PEAK_STR.get(key, 0.0)
        if r["str"] > cur_str or key not in _PEAK_STR:
            _PEAK_STR[key] = max(cur_str, float(r["str"]))
        peak_org[t] = max(peak_org.get(t, 0.0), _PEAK_ORG.get(key, 0.0))
        peak_str[t] = max(peak_str.get(t, 0.0), _PEAK_STR.get(key, 0.0))
    return peak_org, peak_str


def _detect_garrison_army_ptrs(g, p, c, tag):
    """识别当前挂有 type=3（区域驻防/海防）订单的集团军，避免驻防师被抽走。"""
    if tag is not None or sys.platform != "win32" or p is None:
        return set(), None
    garrison_ptrs = set()
    carmy_og_off = None
    try:
        import armyops_win as _aw_fs
        carmy_og_off = getattr(_aw_fs, "CARMY_OG", 0xC0)
        for og in (_aw_fs.armies(g, c) or ()):
            try:
                if p.u8(og + _aw_fs.OG_IS_GROUP):
                    continue
                ords = _aw_fs.orders(g, og) or ()
                if any(int(o.get("type") or 0) == 3 for o in ords):
                    garrison_ptrs.add(int(og))
            except Exception:
                continue
    except Exception:
        return set(), carmy_og_off
    return garrison_ptrs, carmy_og_off


def _load_protected_roles(dr, g, tag):
    """读取本国受保护集团军（矛头/手动）的师角色映射。"""
    if tag is not None:
        return {}
    try:
        return dr.protected_division_ptrs(g, tag=None) or {}
    except Exception:
        return {}


def _is_on_garrison_order(p, ptr, ot_val, garrison_army_ptrs, carmy_og_off):
    """判断单师是否直接执行 type=3 驻防订单，或隶属驻防订单集团军。"""
    if ot_val == 3:
        return True
    if not garrison_army_ptrs or carmy_og_off is None:
        return False
    try:
        og_of_d = int(p.u64(int(ptr) + carmy_og_off) or 0)
        return og_of_d in garrison_army_ptrs
    except Exception:
        return False


def _annotate_single_division(
    g, p, r, order_types, dr, native_para, role_map, garrison_army_ptrs, carmy_og_off
):
    """为单个师补充订单类型、驻防标记、集团军角色与保护隔离字段。"""
    ptr = r["ptr"]
    ot_val = order_types.get(ptr)
    try:
        if native_para and ptr in order_types:
            res, why = dr.is_paradrop_division(
                g, ptr, tmpl=r["template"], order_type_val=ot_val
            )
        else:
            res, why = dr.is_paradrop_division(g, ptr)
            if ot_val is None:
                ot_val = dr.order_type(g, ptr)
    except Exception:
        res, why = False, None
    r["order_type"] = ot_val
    r["on_garrison_order"] = _is_on_garrison_order(
        p, ptr, ot_val, garrison_army_ptrs, carmy_og_off
    )
    rm = role_map.get(int(ptr))
    if rm:
        r["army_role"] = rm["role"]
        r["army_ptr"] = rm.get("army_ptr")
        r["army_key"] = rm.get("army_key")
        if not res:
            res, why = True, rm["reason"]
    else:
        r["army_role"] = "line_holder"
    r["reserved"] = bool(res)
    r["reserved_reason"] = why


def _scan_country_locked(g, tag):
    """扫描单个国家的全部陆军师；调用方必须已持有 attach 会话。"""
    import divreserve as _dr
    import unitorders
    from domains._shared import CO_ARMIES, _arr

    p = g.p
    c = g._c(tag)
    div_ptrs = _arr(p, c.ptr, CO_ARMIES)
    rows = _try_batch_scan_divisions(p, div_ptrs, unitorders, _dr, tag)
    if rows is not None:
        out, order_types = _rows_from_batch(rows)
    else:
        out, order_types = _scan_divisions_slow(g, p, div_ptrs, unitorders), {}

    peak_org, peak_str = _update_template_peaks(p.pid, out)
    native_para = getattr(_dr.is_paradrop_division, "__module__", "") == "divreserve"
    role_map = _load_protected_roles(_dr, g, tag)
    garrison_ptrs, carmy_og_off = _detect_garrison_army_ptrs(g, p, c, tag)

    for r in out:
        _annotate_single_division(
            g, p, r, order_types, _dr, native_para, role_map, garrison_ptrs, carmy_og_off
        )
        t = r["template"]
        r["org_pct"] = round(min(1.0, r["org"] / peak_org[t]), 3) if peak_org.get(t) else 0.0
        r["str_pct"] = round(min(1.0, r["str"] / peak_str[t]), 3) if peak_str.get(t) else 0.0
    return out
