# -*- coding: utf-8 -*-
"""产线工厂数量调整、自动超储抽厂回收与边界校验子 Mixin（拆分自 economy.py）。"""
from __future__ import annotations

import sys

from ._shared import (
    CO_PRODUCTION, EV_TYPE_ID, ML_FACTORIES, ML_MAX_EFFICIENCY, ML_VARIANT, PS_MIL_LINES, _arr,
)


def _read_line_eq_name(game, p, ln_ptr):
    """安全读取单条产线当前对应的装备脚本名，失败返回 None。"""
    try:
        game._load_equipment()
        return game._eq_by_id.get(p.i32(p.u64(ln_ptr + ML_VARIANT) + EV_TYPE_ID))
    except Exception:
        return None


def _build_lines_table(game, p, lines):
    """生成当前产线行号、装备名与分配工厂数快照表。"""
    tbl = []
    for idx_i, ln_i in enumerate(lines):
        try:
            eq_i = _read_line_eq_name(game, p, ln_i)
            fac_i = int(p.i32(ln_i + ML_FACTORIES))
        except Exception:
            eq_i, fac_i = None, None
        tbl.append({"line": idx_i, "equipment": eq_i, "factories": fac_i})
    return tbl


def _match_line_by_equipment(want_eq, tbl):
    """按装备名精确/模糊匹配目标产线行号（优先当前已有工厂的线）。"""
    wl = want_eq.lower()
    exact = [r for r in tbl if r["equipment"] and r["equipment"].lower() == wl]
    partial = exact or [r for r in tbl if r["equipment"] and wl in r["equipment"].lower()]
    if not partial:
        return None, {
            "ok": False, "blocked_by": "no_matching_production_line",
            "requested_equipment": want_eq,
            "error": "no production line matches equipment %r" % want_eq, "lines": tbl,
        }
    partial.sort(key=lambda r: (-(int(r["factories"] or 0) > 0), r["line"]))
    return int(partial[0]["line"]), None


def _check_line_equipment_guard(game, p, lines, resolved_idx, want_eq):
    """D-01 防错行守卫：显式传入 line_index + equipment 时校验该行实际装备一致。"""
    actual_eq = _read_line_eq_name(game, p, lines[resolved_idx])
    if not actual_eq:
        return None
    wl = want_eq.lower()
    if wl in actual_eq.lower() or actual_eq.lower() == wl:
        return None
    tbl = _build_lines_table(game, p, lines)
    matches = [
        r for r in tbl
        if r["equipment"] and (r["equipment"].lower() == wl or wl in r["equipment"].lower())
    ]
    return {
        "ok": False, "blocked_by": "production_line_mismatch", "line": resolved_idx,
        "actual_equipment": actual_eq, "expected_equipment": want_eq,
        "matching_lines": matches, "lines": tbl,
        "error": (
            "line %d currently produces %r, not %r (index likely shifted after create/remove line). "
            "Use equipment=%r or one of matching_lines=%s."
            % (resolved_idx, actual_eq, want_eq, want_eq, matches)
        ),
    }


def _resolve_target_line_index(game, p, lines, line_index, equipment):
    """统一解析 line_index / equipment 参数，返回 (resolved_idx, err_dict)。"""
    want_eq = str(equipment).strip() if equipment is not None and str(equipment).strip() else None
    resolved_idx = None
    if isinstance(line_index, str):
        s_li = line_index.strip()
        if s_li.isdigit():
            resolved_idx = int(s_li)
        elif s_li:
            want_eq = want_eq or s_li
    elif line_index is not None:
        resolved_idx = int(line_index)

    if resolved_idx is None:
        if not want_eq:
            return None, {
                "ok": False, "blocked_by": "missing_production_line",
                "error": "set_production_amount requires line_index or equipment",
            }
        return _match_line_by_equipment(want_eq, _build_lines_table(game, p, lines))

    if not (0 <= resolved_idx < len(lines)):
        return None, {
            "ok": False, "blocked_by": "invalid_line_index",
            "error": "no such line: %d (of %d)" % (resolved_idx, len(lines)),
            "lines": _build_lines_table(game, p, lines),
        }
    if want_eq:
        err = _check_line_equipment_guard(game, p, lines, resolved_idx, want_eq)
        if err is not None:
            return None, err
    return resolved_idx, None


def _read_requested_factories(p, line, assigned_before):
    """读取 Windows 产线 +0xE8 requested_factories 字段及其有效标志。"""
    if sys.platform != "win32":
        return assigned_before, False
    try:
        rb = int(p.i32(line + 0xE8))
        if 0 <= rb <= 200 and (rb >= assigned_before or assigned_before == 0):
            return rb, True
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._eco_set_amount._read_requested_factories', _diag_e)
    return assigned_before, False


def _query_surplus_candidates(game, c, alloc0):
    """调用 equipmeta 计算当前库存严重超储的可抽厂军工产线列表。"""
    import equipmeta as _em_rc

    pls_now = game.production_lines(c.tag, include_obsolete=False) or []
    st_tot = (game.equipment_stockpile(c.tag) or {}).get("totals_by_equipment") or {}
    divs_n = int((game.divisions(c.tag, limit=1) or {}).get("count") or 0)
    tot_mil = int(
        alloc0.get("military_available")
        or sum(int(x.get("factories") or 0) for x in pls_now if x.get("class") == "CMilitaryProductionLine")
    )
    return _em_rc.compute_surplus_lines(pls_now, st_tot, tot_mil, divs_n) or []


def _reclaim_from_surplus_line(game, sr, target_line_idx, need_reclaim, tag):
    """尝试从单条超储源产线抽调不超过 need_reclaim 的军工工厂，返回 (record, actual_taken)。"""
    s_idx = int(sr.get("line", -1))
    if s_idx == target_line_idx or s_idx < 0:
        return None, 0
    cur_f = int(sr.get("factories") or 0)
    sugg_f = max(1, int(sr.get("suggested_factories") or 1))
    avail_take = max(0, cur_f - sugg_f)
    if avail_take <= 0:
        return None, 0
    take = min(need_reclaim, avail_take)
    rr = game.set_production_amount(s_idx, cur_f - take, tag=tag, auto_reclaim=False)
    actual_taken = max(0, cur_f - int(rr.get("after", cur_f)))
    if actual_taken <= 0:
        return None, 0
    ratio = sr.get("ratio") if sr.get("ratio") is not None else sr.get("surplus_ratio")
    rec = {
        "line": s_idx, "equipment": sr.get("equipment"), "before": cur_f,
        "after": int(rr.get("after", cur_f - actual_taken)),
        "reclaimed": actual_taken, "surplus_ratio": ratio,
    }
    return rec, actual_taken


def _auto_reclaim_surplus_factories(game, c, line_index, delta, tag):
    """复测 7 B-10：空闲军工不足时，从库存超储的陆/空产线安全抽调缺口厂数（每线至少保底 1 厂）。"""
    reclaimed_from = []
    try:
        alloc0 = game.factory_allocation(c.tag) if hasattr(game, "factory_allocation") else {}
        idle_raw = alloc0.get("military_idle") if isinstance(alloc0, dict) else None
        idle0 = int(idle_raw) if idle_raw is not None else None
    except Exception:
        alloc0, idle0 = {}, None
    if idle0 is None or idle0 >= delta:
        return reclaimed_from

    need_reclaim = delta - max(0, idle0)
    try:
        for sr in _query_surplus_candidates(game, c, alloc0):
            if need_reclaim <= 0:
                break
            rec, taken = _reclaim_from_surplus_line(game, sr, line_index, need_reclaim, tag)
            if taken > 0:
                reclaimed_from.append(rec)
                need_reclaim -= taken
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._eco_set_amount._auto_reclaim_surplus_factories', _diag_e)
    return reclaimed_from


def _probe_pre_idle_factories(game, tag_str, is_naval):
    """发令前探测引擎权威空闲工厂数，避免空闲为 0 时盲目往 +0xE8 叠灰格。"""
    try:
        pre_alloc = game.factory_allocation(tag_str)
        if isinstance(pre_alloc, dict) and pre_alloc.get("source") == "engine_production_status":
            return pre_alloc, int(pre_alloc["naval_idle" if is_naval else "military_idle"])
        return pre_alloc, None
    except Exception:
        return {}, None


def _wait_pending_factory_settle(game, p, line, target_amount, cur_assigned, cur_req, has_req_field, tray):
    """同批减厂后短轮询等待已有灰格请求（cur_req >= target > cur_assigned）被 UpdateFactories 结算。"""
    if not (has_req_field and cur_assigned < target_amount <= cur_req):
        return
    for _ in range(4):
        game._settle(0.18)
        re_cur = p.i32(line + ML_FACTORIES)
        if re_cur >= target_amount:
            tray.append(re_cur)
            break


def _wait_assigned_after_step(game, p, line, target_amount, nxt_assigned, nxt_req, has_req_field, tray):
    """D-28 短轮询：单步加厂后 requested 已涨但 assigned 未刷新时，最多等待 3 轮结算。"""
    if not (has_req_field and nxt_req > nxt_assigned):
        return nxt_assigned
    for _ in range(3):
        game._settle(0.20)
        re_a = p.i32(line + ML_FACTORIES)
        if re_a > nxt_assigned:
            nxt_assigned = re_a
            tray[-1] = nxt_assigned
            if nxt_assigned >= target_amount or nxt_assigned >= nxt_req:
                break
    return nxt_assigned


def _send_factory_delta_step(game, p, line, packed_line, step, has_req_field, tag):
    """发送单步 AddProductionLineFactories 指令并回读调整后的 (assigned, requested)。"""
    amt_u32 = step if step >= 0 else (step & 0xFFFFFFFF)
    game.send_command("AddProductionLineFactories", {"line_id": packed_line, "amount": amt_u32}, tag)
    game._settle(0.18)
    nxt_assigned = p.i32(line + ML_FACTORIES)
    nxt_req = p.i32(line + 0xE8) if has_req_field else nxt_assigned
    return nxt_assigned, nxt_req


def _execute_factory_step_loop(
    game, p, line, h, target_amount, before, req_before, has_req_field, is_naval, tag,
    reserve_overflow=False,
):
    """执行最多 32 轮分步加/减厂指令，支持单舰船坞缩步与溢出产能灰格预占位。"""
    steps, tray = [], []
    hit_line_cap = False
    cur_assigned, cur_req, max_step = before, req_before, 5
    packed_line = (h["id"] << 32) | (h["type"] & 0xFFFFFFFF)
    use_req_target = bool(reserve_overflow and has_req_field)

    for _ in range(32):
        # 溢出预占位或缩减/清灰格时以 requested 为准；常规增厂以 assigned 为准。
        ref = cur_req if (use_req_target or (has_req_field and target_amount <= cur_req)) else cur_assigned
        if use_req_target and cur_req == target_amount:
            break
        if (not use_req_target) and cur_assigned == target_amount and (not has_req_field or cur_req == target_amount):
            break
        step = target_amount - ref
        if step == 0:
            _wait_pending_factory_settle(
                game, p, line, target_amount, cur_assigned, cur_req, has_req_field, tray
            )
            break
        step = max(-max_step, min(max_step, step))
        nxt_assigned, nxt_req = _send_factory_delta_step(
            game, p, line, packed_line, step, has_req_field, tag
        )
        steps.append(step)
        tray.append(nxt_req if use_req_target else nxt_assigned)

        unchanged = nxt_assigned == cur_assigned and (not has_req_field or nxt_req == cur_req)
        if unchanged:
            # 复测 10 B-2: CanExecute 拒绝 requested+step > GetMaxFactories()，自动缩步为 1 打满上限。
            if abs(step) > 1:
                max_step = 1
                continue
            hit_line_cap = bool(step > 0 and (is_naval or use_req_target))
            break
        if (not use_req_target) and step > 0 and nxt_assigned == cur_assigned:
            nxt_assigned = _wait_assigned_after_step(
                game, p, line, target_amount, nxt_assigned, nxt_req, has_req_field, tray
            )
            if nxt_assigned == cur_assigned:
                break
        cur_assigned, cur_req = nxt_assigned, nxt_req

    return steps, tray, hit_line_cap


def _read_post_factory_state(game, p, c, line, has_req_field, is_naval, pre_alloc, pre_idle):
    """读取调整后的产线工厂数、暂停态、空闲工厂数及海军单舰船坞硬上限。"""
    after = p.i32(line + ML_FACTORIES)
    req_after = p.i32(line + 0xE8) if has_req_field else after
    paused = None
    try:
        import session as _s

        paused = bool(_s.is_paused(game))
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._eco_set_amount._read_post_factory_state', _diag_e)
    try:
        alloc = game.factory_allocation(c.tag)
        idle_fac = int(alloc["naval_idle" if is_naval else "military_idle"])
    except Exception:
        alloc, idle_fac = pre_alloc, pre_idle

    line_cap = None
    if is_naval:
        try:
            lc = int(p.i32(line + ML_MAX_EFFICIENCY))
            if 1 <= lc <= 25:
                line_cap = lc
        except Exception:
            line_cap = None
    return after, req_after, paused, alloc, idle_fac, line_cap


def _format_dock_extra(is_naval, alloc):
    """格式化海军船坞明细诊断后缀。"""
    if not (is_naval and alloc):
        return ""
    keys = (
        "naval_total_effective", "naval_repair_dockyards", "naval_available",
        "naval_build_used", "naval_refit_used", "naval_idle", "naval_raw_buildings",
    )
    return (
        " (effective_dockyards=%s, repair=%s, available_for_build=%s, "
        "build_used=%s, refit_used=%s, idle=%s, raw_buildings=%s)" % tuple(alloc.get(k) for k in keys)
    )


def _is_naval_cap_hit(hit_line_cap, line_cap, after, target_amount, delta, is_naval):
    """判断是否因撞上单舰船坞硬上限而无法继续加厂。"""
    if not (is_naval and delta > 0):
        return False
    return bool(hit_line_cap or (line_cap is not None and after >= line_cap and target_amount > line_cap))


def _format_shortfall_note(
    line_index, target_amount, before, after, req_before, req_after,
    has_req_field, delta, is_naval, fac_kind, hit_line_cap, line_cap,
    idle_fac, paused, alloc, reserve_overflow=False,
):
    """未达到目标工厂数时构造精准原因说明，区分溢出预占位、单舰船坞上限、无空闲工厂与暂停未消费。"""
    if reserve_overflow and has_req_field and req_after == target_amount:
        reserved = max(0, int(req_after) - int(after))
        return (
            "requested_factories set to %d (%d active + %d overflow slots reserved for incoming %s)"
            % (req_after, after, reserved, fac_kind)
            if reserved > 0 else ""
        ), hit_line_cap
    if after == target_amount:
        return "", hit_line_cap
    extra_dock = _format_dock_extra(is_naval, alloc)
    cmd_consumed = (after != before) or (has_req_field and req_after != req_before)
    if _is_naval_cap_hit(hit_line_cap, line_cap, after, target_amount, delta, is_naval):
        cap_val = line_cap if line_cap is not None else after
        return (
            "line %d hit its per-ship dockyard cap at %d (requested %d, line_cap=%s; "
            "CAddProductionLineFactoriesCommand::CanExecute refuses new_req > GetMaxFactories() "
            "— capital ships including heavy cruisers cap at 5, light cruisers/screens/subs at 10, convoys at 15). "
            "Put the remaining idle dockyards (%s) on another naval line or open a new naval line%s"
            % (line_index, after, target_amount, cap_val, idle_fac, extra_dock)
        ), True
    if delta > 0 and (idle_fac == 0 or after > before):
        return (
            "only reached %d of %d — not enough spare %s "
            "(idle=%s%s; the engine only hands out effective free factories)"
            % (after, target_amount, fac_kind, idle_fac, extra_dock)
        ), hit_line_cap
    if paused and (idle_fac is None or idle_fac > 0) and not cmd_consumed:
        return (
            "the game is PAUSED and the command queue was not consumed "
            "(idle=%s%s); unpause briefly or retry" % (idle_fac, extra_dock)
        ), hit_line_cap
    return (
        "only reached %d of %d — not enough spare %s%s "
        "(the engine only hands out effective free factories, or line hit per-ship dockyard cap)"
        % (after, target_amount, fac_kind, extra_dock)
    ), hit_line_cap


def _attach_obsolete_metadata(game, tag_str, line_index, out):
    """为调厂返回体附带目标产线装备名及过时升级建议（复测 5 §8.4）。"""
    try:
        pls = game.production_lines(tag_str, include_obsolete=True)
        if 0 <= line_index < len(pls):
            row = pls[line_index]
            out["equipment"] = row.get("equipment")
            if row.get("obsolete"):
                for k in ("upgrade_to", "upgrade_gain", "retool_cost", "payback_days", "suggested_action"):
                    out[k] = row.get(k)
                out["obsolete"] = True
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._eco_set_amount._attach_obsolete_metadata', _diag_e)


def _build_set_amount_result(ctx, after, req_after, paused, alloc, idle_fac, line_cap, note, hit_line_cap):
    """组装 set_production_amount 完整返回体，按条件附加溢出预占位、船坞明细与抽厂记录。"""
    reserve_mode = bool(ctx.get("reserve_overflow"))
    ok_flag = (req_after == ctx["target"]) if (reserve_mode and ctx["has_req"]) else (after == ctx["target"])
    out = {
        "ok": ok_flag, "line": ctx["line_index"],
        "before": ctx["before"], "after": after, "requested": ctx["target"],
        "idle_factories": idle_fac, "hit_line_cap": bool(hit_line_cap),
        "steps": ctx["steps"], "readback": ctx["tray"], "paused": paused, "note": note,
    }
    if reserve_mode:
        out["reserve_overflow"] = True
        out["reserved_overflow"] = max(0, int(req_after) - int(after)) if ctx["has_req"] else 0
    if line_cap is not None:
        out["line_cap"] = line_cap
        out["reached_cap"] = bool(after >= line_cap)
    if ctx["has_req"]:
        out["requested_before"] = ctx["req_before"]
        out["requested_after"] = req_after
    if ctx["reclaimed_from"]:
        out["reclaimed_from"] = ctx["reclaimed_from"]
        out["reclaimed_total"] = sum(int(x["reclaimed"]) for x in ctx["reclaimed_from"])
    if ctx["is_naval"] and alloc:
        out["dockyard_breakdown"] = {
            "effective": alloc.get("naval_total_effective"), "used_total": alloc.get("naval_used"),
            "build_used": alloc.get("naval_build_used"), "refit_used": alloc.get("naval_refit_used"),
            "repair_dockyards": alloc.get("naval_repair_dockyards"), "idle": alloc.get("naval_idle"),
        }
    return out


class EconomySetAmountMixin:
    """产线工厂数量调整与自动超储抽厂回收子 Mixin。"""

    def set_production_amount(
        self, line_index=None, amount: int = 0, tag=None, auto_reclaim=None, equipment=None,
        reserve_overflow: bool = False,
    ):
        """调整指定产线分配的军工工厂或船坞数量（支持溢出产能灰格预占位、超储抽厂与防错行校验）。"""
        p = self.p
        c = self._c(tag)
        lines = _arr(p, p.u64(c.ptr + CO_PRODUCTION), PS_MIL_LINES)
        resolved_idx, err = _resolve_target_line_index(self, p, lines, line_index, equipment)
        if err is not None:
            return err

        line_index, line, target_amount = resolved_idx, lines[resolved_idx], int(amount)
        before = p.i32(line + ML_FACTORIES)
        req_before, has_req_field = _read_requested_factories(p, line, before)
        delta = target_amount - before
        if delta == 0 and (target_amount - req_before) == 0:
            return {
                "ok": True, "line": line_index, "factories": before,
                "requested_factories": req_before, "note": "already set",
            }

        h = self.handle_of(line)
        # 56 = 陆/空军工产线，57 = 海军造船线，71 = 舰船改装线（CShipRefitProductionLine）
        if h["type"] not in (56, 57, 71):
            return {"ok": False, "error": "expected a production line handle (56/57/71), got %d" % h["type"]}

        is_naval = h["type"] in (57, 71)
        fac_kind = "dockyards" if is_naval else "military factories"
        eff_reclaim = (not reserve_overflow) if auto_reclaim is None else bool(auto_reclaim)
        reclaimed_from = (
            _auto_reclaim_surplus_factories(self, c, line_index, delta, tag)
            if (eff_reclaim and delta > 0 and h["type"] == 56) else []
        )
        pre_alloc, pre_idle = _probe_pre_idle_factories(self, c.tag, is_naval)
        if delta > 0 and pre_idle == 0 and not reserve_overflow:
            steps, tray, hit_line_cap = [], [], False
        else:
            steps, tray, hit_line_cap = _execute_factory_step_loop(
                self, p, line, h, target_amount, before, req_before, has_req_field, is_naval, tag,
                reserve_overflow=bool(reserve_overflow),
            )

        after, req_after, paused, alloc, idle_fac, line_cap = _read_post_factory_state(
            self, p, c, line, has_req_field, is_naval, pre_alloc, pre_idle
        )
        note, hit_line_cap = _format_shortfall_note(
            line_index, target_amount, before, after, req_before, req_after,
            has_req_field, delta, is_naval, fac_kind, hit_line_cap, line_cap, idle_fac, paused, alloc,
            reserve_overflow=bool(reserve_overflow),
        )
        ctx = {
            "line_index": line_index, "target": target_amount, "before": before,
            "req_before": req_before, "has_req": has_req_field, "is_naval": is_naval,
            "steps": steps, "tray": tray, "reclaimed_from": reclaimed_from,
            "reserve_overflow": bool(reserve_overflow),
        }
        out = _build_set_amount_result(ctx, after, req_after, paused, alloc, idle_fac, line_cap, note, hit_line_cap)
        _attach_obsolete_metadata(self, c.tag, line_index, out)
        return out


__all__ = ["EconomySetAmountMixin"]
