# -*- coding: utf-8 -*-
"""陆军新兵训练传送带写操作（开训、加线、缩减/取消与部署）子 Mixin（拆分自 military_land.py）。"""
from __future__ import annotations

import glob
import os as _os
import re
import sys

from ._shared import CO_CAPITAL_STATE


def _parse_state_vp_province(fn):
    """解析单个 state 历史脚本中的最大胜利点省份 ID，解析失败返回 None。"""
    try:
        txt = open(fn, encoding="utf-8", errors="replace").read()
    except OSError:
        return None
    m = re.search(r"victory_points\s*=\s*\{([^}]*)\}", txt)
    if not m:
        return None
    pairs = []
    for line in m.group(1).splitlines():
        parts = line.split("#")[0].strip().split()
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            pairs.append((int(parts[1]), int(parts[0])))
    return max(pairs)[1] if pairs else None


def _match_conveyor_entry(cv, want):
    """判断单条传送带记录是否匹配指针或 packed_handle（忽略大小写）。"""
    if str(cv.get("ptr") or "").lower() == want:
        return True
    ph = cv.get("packed_handle")
    return str(ph or "") == want or hex(int(ph or 0)).lower() == want


def _pick_training_template(tmpls, template_name):
    """从师模板列表中挑选目标模板（优先精确名/索引，其次步兵模板，最后首项）。"""
    for t in tmpls:
        if template_name and (t.get("name") == template_name or str(t.get("index")) == str(template_name)):
            return t
    return next(
        (t for t in tmpls if "Infanterie" in (t.get("name") or "") or "Infantry" in (t.get("name") or "")),
        tmpls[0],
    )


def _filter_cancel_conveyors(convs, conveyor, template):
    """按传送带指针/句柄与模板名关键字过滤待削减的训练传送带。"""
    matched = list(convs)
    if conveyor is not None and str(conveyor).strip():
        want = str(conveyor).strip().lower()
        matched = [cv for cv in matched if _match_conveyor_entry(cv, want)]
    if template is not None and str(template).strip():
        tw = str(template).strip().lower()
        matched = [cv for cv in matched if tw in str(cv.get("template") or "").lower()]
    return matched


def _build_cancel_plan(matched, want_remove, cancel_all):
    """按单线训练进度升序生成削减计划；整带全删时合并为 remove_conveyor。"""
    flat_lines = []
    for cv in matched:
        details = list(cv.get("lines_detail") or ())
        for idx_l, ld in enumerate(details):
            flat_lines.append({
                "conveyor": cv.get("ptr"), "conveyor_packed_handle": cv.get("packed_handle"),
                "conveyor_lines": int(cv.get("lines") or len(details)), "template": cv.get("template"),
                "line_ptr": ld.get("line_ptr"), "line_handle": ld.get("handle"),
                "line_packed_handle": ld.get("packed_handle"),
                "progress": float(ld.get("progress") or 0.0), "idx_in_conveyor": idx_l,
            })
    # 优先删进度最低的线（相同进度按倒序从尾部删，最稳妥）
    flat_lines.sort(key=lambda x: (x["progress"], -x["idx_in_conveyor"]))
    by_conv_chosen = {}
    for item in flat_lines[:want_remove]:
        by_conv_chosen.setdefault(item["conveyor"], []).append(item)

    plan_ops = []
    for cv in matched:
        cptr = cv.get("ptr")
        picks = by_conv_chosen.get(cptr) or []
        if not picks and not cancel_all:
            continue
        cv_total = int(cv.get("lines") or len(cv.get("lines_detail") or ()))
        if cancel_all or len(picks) >= cv_total:
            plan_ops.append({
                "kind": "remove_conveyor", "conveyor": cptr, "template": cv.get("template"),
                "packed_handle": cv.get("packed_handle"), "lines_removed": cv_total,
            })
        else:
            for it in picks:
                plan_ops.append({
                    "kind": "remove_line", "conveyor": cptr, "template": cv.get("template"),
                    "line_ptr": it.get("line_ptr"), "packed_handle": it.get("line_packed_handle"),
                    "progress": it.get("progress"), "lines_removed": 1,
                })
    return plan_ops


def _count_training_lines(convs):
    """统计传送带列表的总在训排线数。"""
    return sum(max(0, int(cv.get("lines") or 0)) for cv in (convs or ()))


def _check_deploy_skip(base_meta, prog_max, prog_min, min_progress, require_all_lines):
    """判断该传送带是否未达部署门槛；若应跳过则返回跳过记录，否则返回 None。"""
    if min_progress <= 0:
        return None
    use_min = require_all_lines and min_progress >= 0.95 and prog_min is not None
    check_val = prog_min if use_min else prog_max
    if check_val is not None and check_val >= min_progress:
        return None
    sk = dict(base_meta, skipped=True, need=min_progress)
    if prog_max is not None and prog_min is not None and prog_max >= min_progress > prog_min:
        sk["partial_lines_ready"] = True
        sk["skip_reason"] = (
            "DeployConveyor pushes ALL lines in the conveyor; slowest line is %.3f < %.3f "
            "(fastest line %.3f). Wait for all lines or pass require_all_lines=false."
            % (prog_min, min_progress, prog_max)
        )
    return sk


class MilitaryConveyorsOpsMixin:
    """陆军新兵训练传送带写操作子 Mixin。"""

    _VP_CACHE = {}

    def deployment_province(self, state_id=None, tag=None) -> int:
        """返回指定州内可用于部署新师的省份 ID（优先最大胜利点省份）。"""
        import mapdata

        st = int(state_id or self._homeland_state_id(tag))
        key = (mapdata.GAME, st)
        if key in self._VP_CACHE:
            return self._VP_CACHE[key]
        provs = sorted((mapdata._load_state_provinces_raw()[0] or {}).get(st) or [])
        best = None
        for fn in glob.glob(_os.path.join(mapdata.GAME, "history", "states", "%d-*.txt" % st)):
            cand = _parse_state_vp_province(fn)
            if cand is not None:
                best = cand
        if best is None:
            best = provs[0] if provs else 6521
        self._VP_CACHE[key] = best
        return best

    def _homeland_state_id(self, tag=None) -> int:
        """返回与首都陆路相连的安全部署州 ID（规避东普鲁士等飞地陷阱）。"""
        p = self.p
        c = self._c(tag)
        try:
            own = {int(s["id"]) for s in self.states(c.tag)}
        except Exception:
            own = set()
        cap = 0
        if CO_CAPITAL_STATE is not None:
            try:
                cap = p.i32(c.ptr + CO_CAPITAL_STATE)
            except Exception:
                cap = 0
        if cap and (not own or cap in own):
            return cap
        if c.tag == "GER":
            # 勃兰登堡 64（柏林）优先，其次波兰走廊以西的其他德国核心州
            for pref in (64, 59, 60, 52, 51, 55, 42, 57, 65):
                if pref in own:
                    return pref
        rest = sorted(x for x in own if x not in (5, 763))
        return rest[0] if rest else 64

    def _add_lines_to_existing_conveyor(self, c, conveyor, lines):
        """向已存在的训练传送带追加并行排线（复测 5 §3.11）。"""
        want = str(conveyor).strip().lower()
        existing = self.conveyors(c.tag)
        hit = next((cv for cv in existing if _match_conveyor_entry(cv, want)), None)
        if hit is None:
            return {
                "ok": False, "error": "no existing conveyor matches %r" % conveyor,
                "conveyors": [x.get("ptr") for x in existing],
            }
        add_n = max(1, int(lines or 1))
        lines_before = int(hit.get("lines") or 0)
        with self:
            rv = self._run_cmd(self.cmd.make("AddConveyorLine", conveyor_handle=hit["packed_handle"], count=add_n))
        self._settle(0.4)
        after_rows = [x for x in self.conveyors(c.tag) if x.get("ptr") == hit.get("ptr")]
        lines_after = int(after_rows[0].get("lines") or lines_before) if after_rows else lines_before
        return {
            "ok": bool(lines_after > lines_before or (rv & 0xFF)),
            "mode": "add_lines_to_existing", "conveyor": hit.get("ptr"),
            "conveyor_handle": hit.get("handle"), "template": hit.get("template"),
            "added_requested": add_n, "lines_before": lines_before, "lines_after": lines_after,
            "error": getattr(self, "_last_cmd_error", "") if lines_after <= lines_before else "",
        }

    def _configure_new_conveyor(self, ch, prov, lines, series):
        """配置新建传送带的部署省份、装备优先级、批次次数与并行排线数。"""
        from commands import COMMANDS as _CMDS

        errors = []
        with self:
            rv_loc = self._run_cmd(self.cmd.make("SetConveyorLocation", conveyor_handle=ch, province_id=int(prov)))
            if not (rv_loc & 0xFF):
                errors.append("location: %s" % (getattr(self, "_last_cmd_error", "") or "refused"))
            if "SetConveyorPriority" in _CMDS:
                rv_pri = self._run_cmd(self.cmd.make("SetConveyorPriority", conveyor_handle=ch, priority=2))
                if not (rv_pri & 0xFF):
                    errors.append("priority: %s" % (getattr(self, "_last_cmd_error", "") or "refused"))
            if "SetConveyorSeries" in _CMDS:
                self._run_cmd(self.cmd.make("SetConveyorSeries", conveyor_handle=ch, series=max(0, int(series or 0))))
            if int(lines) > 1:
                self._run_cmd(self.cmd.make("AddConveyorLine", conveyor_handle=ch, count=int(lines) - 1))
        return errors

    def train_divisions(self, template_name=None, lines=2, state_id=None, tag=None, conveyor=None, series=0):
        """创建新师训练传送带或向指定已有传送带追加并行排线。"""
        c = self._c(tag)
        if conveyor is not None and str(conveyor).strip():
            return self._add_lines_to_existing_conveyor(c, conveyor, lines)

        tmpls = self.division_templates(c.tag)
        if not tmpls:
            return {"ok": False, "error": "no division templates found"}
        pick = _pick_training_template(tmpls, template_name)
        _, h_type, h_id, packed = self._template_handle(int(pick["ptr"], 16))
        if h_type <= 0:
            return {"ok": False, "error": "template handle looks invalid: %d" % h_type}

        before = {x["ptr"] for x in self.conveyors(c.tag)}
        with self:
            rv = self._run_cmd(self.cmd.make("CreateConveyor", template_handle=packed, priority=2))
        self._settle(0.6)
        new = [x for x in self.conveyors(c.tag) if x["ptr"] not in before]
        if not new:
            return {
                "ok": False, "run": bool(rv & 0xFF), "template": pick.get("name"),
                "template_handle": [h_type, h_id],
                "error": getattr(self, "_last_cmd_error", "") or "no conveyor appeared",
            }

        conv = new[0]
        if state_id is None or int(state_id) in (5, 763):
            state_id = self._homeland_state_id(c.tag)
        prov = self.deployment_province(state_id, tag=c.tag)
        errors = self._configure_new_conveyor(conv["packed_handle"], prov, lines, series)
        self._settle(0.4)
        ser_val = max(0, int(series or 0))
        series_note = (
            "series=0 trains indefinitely until cancelled; pass series=1 to stop automatically after 1 batch"
            if ser_val == 0 else "conveyor will train %d batch(es) then stop" % ser_val
        )
        return {
            "ok": True, "template": pick.get("name"), "template_handle": [h_type, h_id],
            "conveyor": conv["ptr"], "conveyor_handle": conv["handle"],
            "lines": int(lines), "series": ser_val, "infinite": ser_val == 0,
            "series_note": series_note, "state_id": int(state_id), "deploy_province": int(prov),
            "errors": errors, "deploy_error": getattr(self, "_last_cmd_error", ""),
        }

    def _exec_cancel_op_win(self, c_tag, op_rec, cmd_name, field_key, step_before):
        """Win32 路径执行单步删除传送带/训练排线命令并校验总排线下降。"""
        import cmdwin

        ph = int(op_rec["packed_handle"])
        try:
            cmd_ptr = cmdwin.build_command(self, cmd_name, {field_key: ph})
            is_conv = (op_rec["kind"] == "remove_conveyor")
            can_rva = cmdwin.CANEXEC_REMOVE_CONVEYOR if is_conv else cmdwin.CANEXEC_REMOVE_CONVEYOR_LINE
            if not cmdwin.can_exec(self, cmd_ptr, can_rva):
                return {**op_rec, "ok": False, "can_execute": False, "error": "%s::CanExecute refused" % cmd_name}

            def _lines_dropped(_b=step_before):
                try:
                    return _count_training_lines(self.conveyors(c_tag)) < _b
                except Exception:
                    return False

            try:
                pr = cmdwin.post_drained(self, cmd_ptr, seconds=2.0, done_fn=_lines_dropped)
            except TypeError:
                pr = cmdwin.post_drained(self, cmd_ptr, seconds=2.0)
            self._settle(0.15)
            step_after = _count_training_lines(self.conveyors(c_tag))
            return {
                **op_rec, "ok": step_after < step_before, "can_execute": True,
                "posted": pr.get("posted"), "drained": pr.get("drained"),
                "lines_before": step_before, "lines_after": step_after,
            }
        except Exception as exc:
            return {**op_rec, "ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}

    def _exec_cancel_op(self, c_tag, op_rec):
        """按当前平台派发执行单步削减训练排线/删除传送带操作。"""
        ph = op_rec.get("packed_handle")
        if not ph:
            return {**op_rec, "ok": False, "error": "missing handle for conveyor/line"}
        is_conv = (op_rec["kind"] == "remove_conveyor")
        cmd_name = "CRemoveConveyorCommand" if is_conv else "CRemoveConveyorLineCommand"
        field_key = "conveyor_handle" if is_conv else "line_handle"
        step_before = _count_training_lines(self.conveyors(c_tag))
        if sys.platform == "win32":
            return self._exec_cancel_op_win(c_tag, op_rec, cmd_name, field_key, step_before)
        short_cmd = "RemoveConveyor" if is_conv else "RemoveConveyorLine"
        with self:
            rv = self._run_cmd(self.cmd.make(short_cmd, **{field_key: int(ph)}))
        self._settle(0.3)
        step_after = _count_training_lines(self.conveyors(c_tag))
        return {
            **op_rec, "ok": bool(step_after < step_before or (rv & 0xFF)),
            "lines_before": step_before, "lines_after": step_after,
        }

    def cancel_training(self, lines=None, conveyor=None, template=None, cancel_all=False, tag=None, dry_run=False):
        """缩减或取消训练传送带排线（优先删除进度最低排线，整带全删时合并删除传送带）。"""
        c = self._c(tag)
        convs = self.conveyors(c.tag) or []
        if not convs:
            return {
                "ok": False, "blocked_by": "no_training_conveyors",
                "error": "no active division-training conveyors to cancel",
                "lines_before": 0, "lines_after": 0,
            }
        matched = _filter_cancel_conveyors(convs, conveyor, template)
        if not matched:
            return {
                "ok": False, "blocked_by": "no_matching_conveyor",
                "error": "no training conveyor matched filter (conveyor=%r, template=%r)" % (conveyor, template),
                "conveyors": [{"ptr": cv.get("ptr"), "template": cv.get("template"), "lines": cv.get("lines")} for cv in convs],
            }

        total_before = _count_training_lines(convs)
        matched_lines = _count_training_lines(matched)
        want_remove = matched_lines if cancel_all else (1 if lines is None else max(1, int(lines)))
        want_remove = min(want_remove, matched_lines)
        plan_ops = _build_cancel_plan(matched, want_remove, cancel_all)

        if dry_run:
            planned_rm = sum(x["lines_removed"] for x in plan_ops)
            return {
                "ok": True, "dry_run": True, "lines_before": total_before,
                "planned_remove": planned_rm, "projected_lines_after": max(0, total_before - planned_rm),
                "operations": plan_ops,
            }

        op_results = [self._exec_cancel_op(c.tag, op_rec) for op_rec in plan_ops]
        total_after = _count_training_lines(self.conveyors(c.tag))
        removed_actual = max(0, total_before - total_after)
        return {
            "ok": removed_actual > 0, "lines_before": total_before, "lines_after": total_after,
            "removed": removed_actual, "requested": want_remove, "operations": op_results,
            "error": None if removed_actual > 0 else "no training lines were removed",
        }

    def _build_deploy_meta(self, conv):
        """提取单条传送带在 deploy_ready_conveyors 中的进度和诊断元数据。"""
        prog_max = conv.get("progress")
        prog_min = conv.get("min_progress")
        if prog_max is None:
            try:
                _, prog_max = self._conveyor_progress(conv)
            except Exception:
                prog_max = None
        if prog_min is None:
            prog_min = prog_max

        base_meta = {
            "conveyor": conv["ptr"], "template": conv.get("template"),
            "lines": conv.get("lines"), "series": conv.get("series"),
            "progress": prog_max, "min_progress": prog_min,
        }
        if conv.get("equipment_ratio") is not None:
            base_meta["equipment_ratio"] = conv.get("equipment_ratio")
        if conv.get("stall_reason"):
            base_meta["stall_reason"] = conv.get("stall_reason")
            if conv.get("stall_detail"):
                base_meta["stall_detail"] = conv.get("stall_detail")
        if conv.get("new_batch"):
            base_meta["new_batch"] = True
            base_meta["previous_progress"] = conv.get("previous_progress")
        return base_meta, prog_max, prog_min

    def deploy_ready_conveyors(self, tag=None, min_progress=0.995, require_all_lines=True):
        """部署达到训练门槛的传送带部队（默认要求整带全部排线 >= 0.995，D-11/D-22/D-23）。"""
        def _divs():
            try:
                return int(self.divisions(tag, limit=1)["count"])
            except Exception:
                return None

        before = _divs()
        deployed, attempts = 0, []
        for conv in self.conveyors(tag):
            base_meta, prog_max, prog_min = self._build_deploy_meta(conv)
            skip_rec = _check_deploy_skip(base_meta, prog_max, prog_min, min_progress, require_all_lines)
            if skip_rec is not None:
                attempts.append(skip_rec)
                continue
            with self:
                rv = self._run_cmd(self.cmd.make("DeployConveyor", conveyor_handle=conv["packed_handle"]))
            attempts.append(dict(base_meta, run=bool(rv & 0xFF), error=getattr(self, "_last_cmd_error", "")))
            if rv & 0xFF:
                deployed += 1

        if deployed:
            self._settle(0.5)
        after = _divs()
        delta = (after - before) if (before is not None and after is not None) else None
        out = {
            "conveyors": len(attempts), "conveyors_deployed": deployed,
            "skipped_below_threshold": sum(1 for x in attempts if x.get("skipped")),
            "min_progress_used": float(min_progress), "require_all_lines": bool(require_all_lines),
            "deployed": delta, "divisions_before": before, "divisions_after": after,
            "attempts": attempts,
            "note": (
                "DeployConveyor pushes the WHOLE conveyor (all of its lines), "
                "not a single finished division; default min_progress=0.995 with "
                "require_all_lines=true only deploys fully finished batches. "
                "Note: series=0 (infinite) or series>1 conveyors automatically start the "
                "next batch near progress=0.0 immediately after a finished batch deploys."
            ),
        }
        if deployed and delta is not None and delta <= 0:
            out["warning"] = (
                "the command was accepted but no division appeared -- the "
                "conveyor may still be waiting for equipment"
            )
        return out
