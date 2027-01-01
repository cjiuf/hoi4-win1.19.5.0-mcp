# -*- coding: utf-8 -*-
"""产线开线、换装、智能升级与移除操作子 Mixin（拆分自 economy.py）。"""
from __future__ import annotations

import sys

import offsets as O

from ._shared import (
    CO_PRODUCTION,
    EV_TYPE_ID,
    ML_FACTORIES,
    ML_VARIANT,
    PS_MIL_LINES,
    PS_VARIANTS_ACTIVE,
    _arr,
    item_name,
)
from ._eco_variant_identity import EconomyVariantIdentityMixin


def _parse_variant_handle(variant_handle):
    """解析 variant_handle 参数（支持 [type, id] 二元组或打包 u64），未传返回 None。"""
    if variant_handle is None:
        return None
    if isinstance(variant_handle, (list, tuple)) and len(variant_handle) == 2:
        return int(variant_handle[0]), int(variant_handle[1])
    if isinstance(variant_handle, int):
        return int(variant_handle) & 0xFFFFFFFF, (int(variant_handle) >> 32) & 0xFFFFFFFF
    return None


def _find_variant_by_handle(game, active, want_h):
    """按目标句柄二元组 (type, id) 在活跃变体列表中精确查找。"""
    for v in active:
        h = game.handle_of(v)
        if (int(h.get("type", 0)), int(h.get("id", 0))) == want_h:
            return v, h
    return None, None


def _available_active_equipment(game, p, prod):
    """返回当前国家所有活跃可生产装备原型脚本名（去重排序）。"""
    return sorted({
        game._eq_by_id.get(p.i32(v + EV_TYPE_ID))
        for v in _arr(p, prod, PS_VARIANTS_ACTIVE)
    } - {None})


def _safe_free_cmd(cmdwin, game, cmd):
    """安全释放已构造的 cmdwin 命令对象，屏蔽释放阶段次生异常。"""
    if not cmd:
        return
    try:
        cmdwin.free(game, cmd)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._eco_line_ops._safe_free_cmd', _diag_e)


def _build_non_military_line_error(game, p, lines, line_index, before_name, equipment, lh):
    """构造非军工产线（如船坞线）拒绝换装的详细错误字典与可选军工线清单。"""
    mil_lines = []
    for idx_i, ln_i in enumerate(lines):
        try:
            if game.handle_of(ln_i).get("type") == 56:
                eq_i = game._eq_by_id.get(p.i32(p.u64(ln_i + ML_VARIANT) + EV_TYPE_ID))
                mil_lines.append({"line": idx_i, "equipment": eq_i})
        except Exception:
            continue
    is_naval = lh["type"] in (57, 71)
    kind_desc = "naval dockyard line (CNavalProductionLine)" if is_naval else "non-military production line"
    return {
        "ok": False, "blocked_by": "not_military_production_line",
        "line": line_index, "before": before_name, "requested": equipment,
        "line_handle": [lh["type"], lh["id"]], "is_naval_line": is_naval,
        "military_lines": mil_lines,
        "error": (
            "line %d (%s) is a %s (handle type %d, expected military line handle 56); "
            "cannot swap it to military/air equipment %s. To open a new line for %s, "
            "call create_production_line(equipment=%r) instead (or pick a military line index from military_lines)."
            % (line_index, before_name, kind_desc, lh["type"], equipment, equipment, equipment)
        ),
    }


def _probe_swap_refusal_reason(game, p, var, cmd, out):
    """当 CSetProductionLineCommand::CanExecute 拒绝时，附查变体可生产谓词。"""
    try:
        raw = game.call(p.base + game.PE_ADD_LINE_VARIANT_OK, (var, cmd + 0x28), absolute=True, force=True)
        out["variant_allowed"] = bool(raw & 0xFF)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._eco_line_ops._probe_swap_refusal_reason', _diag_e)


def _execute_win_swap_line_cmd(
    game, p, c, line, line_index, before_name, before_ident, equipment, var, vh,
    packed_line, packed_var, dry_run, out, strong_only=False,
):
    """通过 Windows PE CSetProductionLineCommand 执行产线换装并回读校验。"""
    import cmdwin

    cmd = None
    try:
        cmd = cmdwin.build_command(
            game, "CSetProductionLineCommand", {"line": packed_line, "variant": packed_var},
        )
        out["cmd"] = hex(cmd)
        can = bool(game.call(p.base + cmdwin.CANEXEC_SET_PROD_LINE, (cmd, 0), absolute=True, force=True) & 0xFF)
        out["can_execute"] = can
        if not can:
            _probe_swap_refusal_reason(game, p, var, cmd, out)
            _safe_free_cmd(cmdwin, game, cmd)
            out.update(
                ok=False, after=before_name,
                after_variant_name=before_ident.get("variant_name"),
                after_variant_handle=before_ident.get("handle"),
                blocked_by="can_execute_refused",
                error="CSetProductionLineCommand::CanExecute refused switching line %d (%s -> %s)"
                      % (line_index, before_name, equipment),
            )
            return out
        if dry_run:
            _safe_free_cmd(cmdwin, game, cmd)
            out.update(
                ok=True, after=before_name,
                after_variant_name=before_ident.get("variant_name"),
                after_variant_handle=before_ident.get("handle"),
            )
            return out
        out["posted"] = cmdwin.post_drained(game, cmd, seconds=2.0)
    except Exception as exc:
        _safe_free_cmd(cmdwin, game, cmd)
        out.update(
            ok=False, after=before_name,
            after_variant_name=before_ident.get("variant_name"),
            after_variant_handle=before_ident.get("handle"),
            error="%s: %s" % (type(exc).__name__, exc),
        )
        return out

    game._settle(0.25)
    after_ident, matched = game._poll_variant_readback(
        line, var, vh, equipment, strong_only=strong_only
    )
    after_name = after_ident.get("equipment")
    out["after"] = after_name
    out["after_variant_name"] = after_ident.get("variant_name")
    out["after_variant_handle"] = after_ident.get("handle")
    out["matched_by"] = matched
    out["ok"] = bool(matched)
    if out["ok"]:
        try:
            import equipmeta as _em

            _em.clear_obsolete_seen(pid=getattr(p, "pid", None), tag=c.tag, line_index=line_index)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('domains._eco_line_ops._execute_win_swap_line_cmd', _diag_e)
    else:
        out["blocked_by"] = "variant_readback_mismatch"
        out["error"] = (
            "CSetProductionLineCommand posted but line %d still holds equipment=%s variant=%s "
            "(handle=%s), wanted equipment=%s variant_handle=%s"
            % (line_index, after_name, after_ident.get("variant_name"),
               after_ident.get("handle"), equipment, [vh["type"], vh["id"]])
        )
    return out


def _build_and_validate_add_line_cmd(cmdwin, game, p, c, var, equipment, packed, want_front, out):
    """构造 CAddProductionLineCommand、强制校准 +0x3C 置顶标志并执行 CanExecute 校验。"""
    cmd = cmdwin.build_command(
        game, "CAddProductionLineCommand",
        {"tag": int(c.tag_id), "variant_handle": packed, "mio_handle": 0, "move_to_front": want_front},
    )
    out["cmd"] = hex(cmd)
    out["flag_0x3c"] = p.u8(cmd + 0x3C)
    if out["flag_0x3c"] != want_front:
        p.write(cmd + 0x3C, bytes([want_front]))
        out["flag_forced"] = True
        out["flag_0x3c"] = p.u8(cmd + 0x3C)

    can = game.call(p.base + game.PE_ADD_LINE_CANEXE, (cmd,), absolute=True, force=True) & 0xFF
    out["can_execute"] = bool(can)
    if can:
        return cmd, None

    allowed = game.call(p.base + game.PE_ADD_LINE_VARIANT_OK, (var, cmd + 0x28), absolute=True, force=True) & 0xFF
    out["variant_allowed_for_country"] = bool(allowed)
    suffix = "" if allowed else " -- %s is not producible by this country (not researched / embargoed)" % equipment
    out["error"] = "CAddProductionLineCommand::CanExecute refused" + suffix
    return cmd, out


def _post_add_line_cmd(cmdwin, game, p, tag, cmd, before_ptrs):
    """投递开线命令并等待新产线指针出现（优先走暂停安全的 post_drained）。"""
    def _new_line_appeared():
        try:
            cur_lines = _arr(p, p.u64(game._c(tag).ptr + CO_PRODUCTION), PS_MIL_LINES)
            return any(x not in before_ptrs for x in cur_lines)
        except Exception:
            return False

    if hasattr(cmdwin, "post_drained"):
        try:
            return cmdwin.post_drained(game, cmd, seconds=2.0, done_fn=_new_line_appeared)
        except TypeError:
            return cmdwin.post_drained(game, cmd, seconds=2.0)
    return cmdwin.post(game, cmd)


def _read_new_line_factories(game, p, line):
    """读取新建产线的已分配工厂与默认请求工厂数（含 D-28 短轮询等待引擎结算）。"""
    fac_now = p.i32(line + ML_FACTORIES)
    req_now = fac_now
    if sys.platform != "win32":
        return fac_now, req_now
    try:
        rn = int(p.i32(line + 0xE8))
        if 0 <= rn <= 200:
            req_now = rn
    except Exception:
        req_now = fac_now
    if req_now > fac_now:
        for _ in range(2):
            game._settle(0.18)
            fn2 = p.i32(line + ML_FACTORIES)
            if fn2 != fac_now:
                fac_now = fn2
                break
    return fac_now, req_now


def _enrich_created_line_snapshot(game, c, out):
    """为成功创建的新产线补充最新行号快照与过时装备升级提醒。"""
    try:
        pls = game.production_lines(c.tag, include_obsolete=True)
        out["lines_snapshot"] = [
            {"line": r.get("index", idx_r), "equipment": r.get("equipment"), "factories": r.get("factories")}
            for idx_r, r in enumerate(pls or ())
        ]
        li = out.get("line_index")
        if isinstance(li, int) and 0 <= li < len(pls) and pls[li].get("obsolete"):
            row = pls[li]
            out["obsolete"] = True
            out["upgrade_to"] = row.get("upgrade_to")
            out["upgrade_gain"] = row.get("upgrade_gain")
            out["retool_cost"] = row.get("retool_cost")
            out["payback_days"] = row.get("payback_days")
            out["suggested_action"] = row.get("suggested_action")
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._eco_line_ops._enrich_created_line_snapshot', _diag_e)


def _finalize_created_line(game, p, c, equipment, before, after_lines, line, out):
    """读取新开产线的工厂状态与快照信息并填充 create_production_line 返回体。"""
    name = game._eq_by_id.get(p.i32(p.u64(line + ML_VARIANT) + EV_TYPE_ID))
    fac_now, req_now = _read_new_line_factories(game, p, line)
    out.update(
        ok=name == equipment, equipment=name, line_index=after_lines.index(line),
        factories=fac_now, requested_factories=req_now, units=fac_now,
    )
    if req_now > fac_now:
        out["pending_factories"] = req_now - fac_now
        out["pending_factories_note"] = (
            "new line defaults to requested_factories=%d (currently assigned %d); "
            "it will automatically claim %d factory as soon as military factories are freed"
            % (req_now, fac_now, req_now - fac_now)
        )
    if not out["ok"]:
        out["error"] = "a line appeared but it is for %s, not %s" % (name, equipment)
        return out
    out["index_shifted"] = bool(out["line_index"] == 0 and before > 0)
    out["hint"] = (
        "set_production supports equipment=%r (or line=%d + equipment=%r guard) "
        "to stay immune to line-index shifts" % (name, out["line_index"], name)
    )
    _enrich_created_line_snapshot(game, c, out)
    return out


class EconomyLineOpsMixin(EconomyVariantIdentityMixin):
    """产线变体解析、换装、智能升级、新建与移除操作子 Mixin。"""

    PE_ADD_LINE_VT = O.CMD_VT_ADD_PROD_LINE
    PE_ADD_LINE_CANEXE = O.CMD_CANEXEC_ADD_PROD_LINE
    PE_ADD_LINE_VARIANT_OK = O.CMD_FN_VARIANT_CAN_PRODUCE  # (CEquipmentVariant*, int *tag) -> bool

    def _variant_for(self, equipment, tag=None, variant_name=None, variant_handle=None):
        """查找国家当前可生产的活跃装备变体，返回 (variant_ptr, handle)。"""
        p = self.p
        self._load_equipment()
        prod = p.u64(self._c(tag).ptr + CO_PRODUCTION)
        active = _arr(p, prod, PS_VARIANTS_ACTIVE)

        want_h = _parse_variant_handle(variant_handle)
        if want_h is not None:
            return _find_variant_by_handle(self, active, want_h)

        want_vname = str(variant_name).strip().lower() if variant_name else None
        eq_low = str(equipment or "").strip().lower()
        has_vname_off = hasattr(O, "VARIANT_NAME")
        has_obs_off = hasattr(O, "VARIANT_OBSOLETE")
        cands = []
        for v in active:
            eq_key = self._eq_by_id.get(p.i32(v + EV_TYPE_ID))
            vnm = item_name(p, v + O.VARIANT_NAME) if has_vname_off else ""
            vnm_low = vnm.lower() if vnm else ""
            if want_vname:
                if vnm_low == want_vname and (not equipment or eq_key == equipment):
                    return v, self.handle_of(v)
                continue
            if eq_key == equipment:
                obs = bool(p.u8(v + O.VARIANT_OBSOLETE)) if has_obs_off else False
                h = self.handle_of(v)
                cands.append((not obs, bool(vnm), int(h.get("id", 0)), v, h))
            elif eq_low and vnm_low == eq_low:
                return v, self.handle_of(v)
        if cands:
            cands.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
            return cands[0][3], cands[0][4]
        return None, None

    def set_production_line_equipment(
        self, line_index: int, equipment: str, tag=None, dry_run=False,
        variant_name=None, variant_handle=None,
    ):
        """将已有军工产线切换为另一种可生产装备变体（走真实 PE 构造器与 CanExecute 校验）。"""
        p = self.p
        c = self._c(tag)
        self._load_equipment()
        prod = p.u64(c.ptr + CO_PRODUCTION)
        lines = _arr(p, prod, PS_MIL_LINES)
        if not (0 <= line_index < len(lines)):
            return {"ok": False, "error": "no such line: %d (of %d)" % (line_index, len(lines))}
        line = lines[line_index]
        before_ident = self._line_variant_identity(line)
        before_name = before_ident.get("equipment")
        if variant_name is None and variant_handle is None:
            var, vh = self._variant_for(equipment, tag)
        else:
            var, vh = self._variant_for(
                equipment, tag, variant_name=variant_name, variant_handle=variant_handle
            )
        if var is None:
            return {
                "ok": False, "error": "no active variant for %s" % equipment,
                "available": _available_active_equipment(self, p, prod)[:40],
            }
        lh = self.handle_of(line)
        if lh["type"] != 56:
            return _build_non_military_line_error(self, p, lines, line_index, before_name, equipment, lh)
        if vh["type"] != 70:
            return {"ok": False, "error": "expected equipment variant handle 70, got %d" % vh["type"]}

        packed_line = (lh["id"] << 32) | (lh["type"] & 0xFFFFFFFF)
        packed_var = (vh["id"] << 32) | (vh["type"] & 0xFFFFFFFF)
        out = {
            "line": line_index, "before": before_name, "requested": equipment,
            "line_handle": [lh["type"], lh["id"]], "variant_handle": [vh["type"], vh["id"]],
            "before_variant_name": before_ident.get("variant_name"),
            "dry_run": bool(dry_run),
        }
        try:
            target_equipment = self._eq_by_id.get(p.i32(var + EV_TYPE_ID))
        except Exception:
            target_equipment = None
        strong_only = bool(
            variant_name is not None or variant_handle is not None
            or (target_equipment is not None and target_equipment != equipment)
        )
        already = self._variant_request_match(
            before_ident, var, vh, equipment, strong_only=strong_only
        )
        if already:
            out.update(
                ok=True, can_execute=True, after=before_name, matched_by=already,
                after_variant_name=before_ident.get("variant_name"),
                after_variant_handle=before_ident.get("handle"),
                note="already producing %s" % (before_ident.get("variant_name") or equipment),
            )
            return out
        if sys.platform == "win32":
            return _execute_win_swap_line_cmd(
                self, p, c, line, line_index, before_name, before_ident,
                equipment, var, vh, packed_line, packed_var, dry_run, out,
                strong_only=strong_only,
            )
        raise NotImplementedError("set_production_line_equipment requires Windows PE 1.19.5.0")

    def upgrade_production_line(
        self, line_index: int, equipment: str, tag=None,
        smooth_transition: bool = True, efficiency_threshold: float = 0.50,
        ramp_factories=None, dry_run: bool = False,
        variant_name=None, variant_handle=None,
    ):
        """P2.3 带实时效率护栏的智能换线（同底盘原地升级保效率；跨底盘高效率老线新开线平滑爬坡）。"""
        from runtime_sub.c2_hooks import require_service
        _mac = require_service("macros")

        return _mac.upgrade_production_line(
            self, line_index, equipment, tag=tag, smooth_transition=smooth_transition,
            efficiency_threshold=efficiency_threshold, ramp_factories=ramp_factories, dry_run=dry_run,
            variant_name=variant_name, variant_handle=variant_handle,
        )

    def create_production_line(
        self, equipment: str, tag=None, dry_run=False,
        move_to_front: bool = False, variant_handle=None, variant_name: str = None,
    ):
        """为指定活跃装备变体新开一条产线（默认不插到队首，防止既有行号漂移）。"""
        import cmdwin

        p = self.p
        c = self._c(tag)
        self._load_equipment()
        prod = p.u64(c.ptr + CO_PRODUCTION)
        before_ptrs = _arr(p, prod, PS_MIL_LINES)
        before = len(before_ptrs)
        var, vh = self._variant_for(equipment, tag, variant_name=variant_name, variant_handle=variant_handle)
        if var is None:
            return {
                "ok": False, "error": "no active variant for %s" % equipment,
                "available": _available_active_equipment(self, p, prod)[:40],
            }
        if vh["type"] != 70:
            return {"ok": False, "error": "expected equipment variant handle 70, got %d" % vh["type"]}
        for i, ln in enumerate(before_ptrs):
            if p.u64(ln + ML_VARIANT) == var:
                return {
                    "ok": False, "already_exists": True, "line_index": i,
                    "before": before, "equipment": equipment,
                    "error": (
                        "a production line for %s already exists (line %d); "
                        "change its factory count instead" % (equipment, i)
                    ),
                }

        packed = (vh["id"] << 32) | (vh["type"] & 0xFFFFFFFF)
        want_front = 1 if move_to_front else 0
        out = {
            "before": before, "requested": equipment, "dry_run": bool(dry_run),
            "move_to_front": bool(move_to_front),
            "variant_handle": [vh["type"], vh["id"]], "tag_id": int(c.tag_id),
        }
        if dry_run:
            out.update(ok=True)
            return out

        cmd, refused = _build_and_validate_add_line_cmd(
            cmdwin, self, p, c, var, equipment, packed, want_front, out
        )
        if refused is not None:
            return refused
        out["posted"] = _post_add_line_cmd(cmdwin, self, p, tag, cmd, before_ptrs)
        self._settle(0.15)
        after_lines = _arr(p, p.u64(self._c(tag).ptr + CO_PRODUCTION), PS_MIL_LINES)
        new_lines = [x for x in after_lines if x not in before_ptrs]
        out["after"] = len(after_lines)
        if not new_lines:
            out["ok"] = False
            out["error"] = "the command was accepted but no new line appeared -- execute did not create one"
            return out
        return _finalize_created_line(self, p, c, equipment, before, after_lines, new_lines[0], out)

    def remove_production_line(self, line_index: int, tag=None):
        """彻底移除一条陆/空（type 56）或海军造船（type 57）产线。"""
        p = self.p
        c = self._c(tag)
        self._load_equipment()
        prod = p.u64(c.ptr + CO_PRODUCTION)
        lines = _arr(p, prod, PS_MIL_LINES)
        if not (0 <= line_index < len(lines)):
            return {"ok": False, "error": "no such line: %d (of %d)" % (line_index, len(lines))}
        line = lines[line_index]
        h = self.handle_of(line)
        if h["type"] not in (56, 57):
            return {"ok": False, "error": "expected a production line handle (56/57), got %d" % h["type"]}
        name = self._eq_by_id.get(p.i32(p.u64(line + ML_VARIANT) + EV_TYPE_ID))
        before = len(lines)
        packed = (h["id"] << 32) | (h["type"] & 0xFFFFFFFF)
        res = self.send_command("CRemoveProductionLineCommand", {"line_handle": packed}, tag)
        self._settle(0.4)
        after = len(_arr(p, p.u64(self._c(tag).ptr + CO_PRODUCTION), PS_MIL_LINES))
        out = {
            "ok": after < before, "before": before, "after": after,
            "equipment": name, "line_handle": [h["type"], h["id"]],
            "run_result": (res or {}).get("run_result"),
        }
        if not out["ok"]:
            out["error"] = (res or {}).get("error") or (
                "the game accepted the command but the line is still there"
            )
        return out


__all__ = ["EconomyLineOpsMixin"]
