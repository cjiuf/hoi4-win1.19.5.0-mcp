# -*- coding: utf-8 -*-
"""一键托管总编排（housekeep）、候选项汇总（candidates）与轻量红点（alerts）子 Mixin。"""
from __future__ import annotations

import time as _time
import traceback


def _classify_housekeep_steps(step_names, out):
    """将各托管步骤结果归类为成功、失败与因超时跳过三组。"""
    succeeded, failed, skipped = [], [], []
    for nm in step_names:
        sr = out.get(nm)
        if not isinstance(sr, dict):
            continue
        if sr.get("skipped") == "time_budget_exceeded":
            skipped.append(nm)
        elif sr.get("ok"):
            succeeded.append(nm)
        else:
            failed.append(nm)
    return succeeded, failed, skipped


def _collect_politics_effects(out, side_effects):
    """提取政治步骤的 PP 变化与购入项，同步写入顶层回执与副作用摘要。"""
    pol_r = out.get("politics") if isinstance(out.get("politics"), dict) else {}
    pp_delta = pol_r.get("pp_delta")
    pol_bought = [
        x.get("idea_slot") or x.get("law") or x.get("decision")
        for x in (pol_r.get("actions") or [])
        if isinstance(x, dict) and x.get("ok") and (x.get("idea_slot") or x.get("law") or x.get("decision"))
    ]
    if pp_delta:
        out["pp_delta"] = pp_delta
    if pol_bought:
        out["politics_purchased"] = pol_bought
    if pp_delta:
        text = (
            "pp_delta=%s (%s)" % (pp_delta, ", ".join(str(x) for x in pol_bought))
            if pol_bought
            else "pp_delta=%s" % pp_delta
        )
        side_effects.append(text)


def _collect_production_effects(out, side_effects):
    """提取军工与船坞分配副作用。"""
    prod_r = out.get("production") if isinstance(out.get("production"), dict) else {}
    mil_ch = [
        x for x in (prod_r.get("changes") or ())
        if isinstance(x, dict) and int(x.get("granted") or 0) != 0
    ]
    if mil_ch:
        total_g = sum(int(x.get("granted") or 0) for x in mil_ch)
        side_effects.append("mil_assigned=+%d(%d lines)" % (total_g, len(mil_ch)))

    dock_ch = [
        x for x in (prod_r.get("dockyard_changes") or ())
        if isinstance(x, dict) and x.get("ok")
    ]
    if dock_ch:
        dg = sum(max(0, int(x.get("after", 0)) - int(x.get("before", 0))) for x in dock_ch)
        side_effects.append("dock_assigned=+%d" % dg if dg else "dock_changes=%d" % len(dock_ch))


def _sub_dict(mapping, key):
    """安全提取嵌套字典字段，非字典时返回空字典。"""
    val = mapping.get(key)
    return val if isinstance(val, dict) else {}


def _collect_military_effects(out, side_effects):
    """提取编师、空军附着与新师部署三类军事副作用。"""
    div_r = _sub_dict(out, "divisions")
    div_added = sum(
        int(x.get("added") or x.get("divisions") or 0)
        for x in (div_r.get("created") or ())
        if isinstance(x, dict) and x.get("ok") and not x.get("skipped_paratroopers")
    )
    if div_added > 0:
        side_effects.append("divs_assigned=%d" % div_added)

    air_att = int(_sub_dict(_sub_dict(out, "air"), "attach").get("attached_count") or 0)
    if air_att > 0:
        side_effects.append("air_attached=%d" % air_att)

    rec_dep = int(_sub_dict(_sub_dict(out, "recruitment"), "deploy").get("deployed") or 0)
    if rec_dep > 0:
        side_effects.append("divs_deployed=%d" % rec_dep)


def _collect_housekeep_side_effects(out):
    """透明汇总本轮托管的全部实质副作用（PP、军工、船坞、编师、空军附着、部署）。"""
    side_effects = []
    _collect_politics_effects(out, side_effects)
    _collect_production_effects(out, side_effects)
    _collect_military_effects(out, side_effects)
    if side_effects:
        out["side_effects"] = side_effects
    return side_effects


class OrchestrateHousekeepMixin:
    """一键托管编排、候选项聚合与告警摘要 Mixin。"""

    def _safe_date_dict(self):
        """安全读取当前游戏日期字典，异常或非字典时返回空字典。"""
        try:
            d = self.date() if hasattr(self, "date") else {}
        except Exception:
            d = {}
        return d if isinstance(d, dict) else {}

    def _safe_is_paused(self):
        """安全读取当前是否处于暂停状态，失败时返回 None。"""
        try:
            import session as _sess_hk
            return bool(_sess_hk.is_paused(self))
        except Exception:
            return None

    def _run_housekeep_steps(self, steps, t0, budget, out):
        """按软预算上限顺序执行各托管步骤并记录单步耗时。"""
        budget_exceeded = False
        soft_limit = max(5.0, budget - 2.0)
        for name, fn in steps:
            if (_time.monotonic() - t0) >= soft_limit:
                budget_exceeded = True
                out[name] = {
                    "ok": False,
                    "skipped": "time_budget_exceeded",
                    "elapsed_s": round(_time.monotonic() - t0, 2),
                }
                continue
            ts = _time.monotonic()
            try:
                r = fn()
            except Exception as e:
                r = {"ok": False, "error": str(e), "trace": traceback.format_exc()[-1200:]}
            out["timings"][name] = round(_time.monotonic() - ts, 2)
            out[name] = r
        return budget_exceeded

    def _maybe_retry_research(self, tag, techs, t0, budget, budget_exceeded, out):
        """若首次科研因冷库非环境错误失败且仍有预算，自动补一次重试。"""
        res_r = out.get("research") or {}
        res_env_fail = (
            res_r.get("failure_class") == "environment"
            or res_r.get("blocked_by") in ("foreground", "process_gone", "timeout", "injector_error")
        )
        can_retry = (
            not budget_exceeded
            and not res_r.get("ok")
            and not res_env_fail
            and not res_r.get("skipped")
            and (_time.monotonic() - t0) < max(5.0, budget - 3.0)
        )
        if not can_retry:
            return
        ts = _time.monotonic()
        try:
            r = self.housekeep_research(tag, techs)
            out["timings"]["research_retry"] = round(_time.monotonic() - ts, 2)
            out["research_retry"] = r
            if r.get("ok"):
                out["research"] = r
        except Exception as e:
            out["research_retry"] = {"ok": False, "error": str(e)}

    def _attach_clock_receipt(self, d0, paused_before, out):
        """附带执行前后游戏日期、推进小时数与暂停状态回执。"""
        d1 = self._safe_date_dict()
        h0, h1 = d0.get("raw"), d1.get("raw")
        adv_h = max(0, int(h1) - int(h0)) if (h0 is not None and h1 is not None) else 0
        paused_after = self._safe_is_paused()
        out["date_before"] = d0.get("text")
        out["date_after"] = d1.get("text")
        out["clock_advanced_hours"] = adv_h
        out["days_elapsed"] = round(adv_h / 24.0, 2)
        out["paused_before"] = paused_before
        out["paused_after"] = paused_after
        out["unpaused_for_drain"] = bool(
            paused_before is True and (paused_after is False or adv_h > 0)
        )
        if adv_h > 0:
            out["clock_note"] = (
                "game clock advanced by %d hour(s) during post_drained command execution "
                "(HOI4 requires unpaused ticks to consume CCommandQueue)" % adv_h
            )

    def housekeep(self, tag=None, target_construction=None, techs=None, budget_s=40.0):
        """一键执行全部内政与军务托管步骤，带软预算控制与完整副作用/时钟回执。"""
        t0 = _time.monotonic()
        budget = float(budget_s or 40.0)
        d0 = self._safe_date_dict()
        paused_before = self._safe_is_paused()
        out = {"ok": True, "timings": {}}

        steps = (
            ("construction", lambda: self.housekeep_construction(tag, target_construction)),
            ("production", lambda: self.housekeep_production(tag)),
            ("doctrines", lambda: self.housekeep_doctrines(tag)),
            ("research", lambda: self.housekeep_research(tag, techs)),
            ("politics", lambda: self.housekeep_politics(
                tag, budget_s=min(12.0, max(4.0, (budget - (_time.monotonic() - t0)) * 0.45))
            )),
            ("recruitment", lambda: self.housekeep_recruitment(tag)),
            ("divisions", lambda: self.housekeep_divisions(tag)),
            ("air", lambda: self.housekeep_air(tag)),
            ("navy", lambda: self.housekeep_navy(tag)),
        )
        step_names = [nm for nm, _ in steps]
        budget_exceeded = self._run_housekeep_steps(steps, t0, budget, out)
        self._maybe_retry_research(tag, techs, t0, budget, budget_exceeded, out)

        succeeded_steps, failed_steps, skipped_steps = _classify_housekeep_steps(step_names, out)
        all_ok = (not failed_steps) and (not skipped_steps)
        out["ok"] = all_ok
        out["all_ok"] = all_ok
        out["partial"] = bool(succeeded_steps and (failed_steps or skipped_steps))
        out["succeeded_steps"] = succeeded_steps
        out["failed_steps"] = failed_steps
        out["skipped_steps"] = skipped_steps

        side_effects = _collect_housekeep_side_effects(out)
        out["summary"] = (
            "%d/%d steps ok" % (len(succeeded_steps), len(step_names))
            + ("; " + "; ".join(side_effects) if side_effects else "")
            + ("; failed: %s" % ", ".join(failed_steps) if failed_steps else "")
            + ("; skipped: %s" % ", ".join(skipped_steps) if skipped_steps else "")
        )
        out["elapsed_s"] = round(_time.monotonic() - t0, 2)
        self._attach_clock_receipt(d0, paused_before, out)
        if budget_exceeded:
            out["budget_exceeded"] = True
            out["note"] = (
                "hit %.0fs soft budget (kept safely under the 50s MCP watchdog); "
                "call hoi4_housekeep once more to finish skipped steps" % budget
            )
        return out

    def _breakout_tactics_guide(self, tag=None):
        """生成破局非常规战术建议供概览候选项展示。"""
        try:
            import playbooks
            try:
                import combat
                enemies = list(combat.enemy_tags(self) or [])
            except Exception:
                enemies = []
            return playbooks.get_breakout_tactics(
                self._c(tag).tag,
                year=int(self.date().get("year") or 1936),
                active_enemy_tags=enemies,
            )
        except Exception as e:
            return {"error": str(e)}

    def candidates(self, tag=None):
        """单次概览调用返回可直接使用的结构化候选项 ID 集合。"""
        out = {}
        try:
            sel = self.selectable_focuses(tag)
            out["recommended_focus"] = sel.get("recommended")
            out["selectable_focuses_top5"] = [x["id"] for x in sel.get("selectable", [])[:5]]
        except Exception:
            out["recommended_focus"] = None
            out["selectable_focuses_top5"] = []
        try:
            slots = self.research_slots(tag)
            out["empty_research_slots"] = [s["slot"] for s in slots if not s.get("slot_busy")]
            out["recommended_techs"] = self.available_research(tag)[:12]
        except Exception:
            out["empty_research_slots"] = []
            out["recommended_techs"] = []
        try:
            out["recommended_build_states"] = self._state_priority(tag)[:4]
        except Exception:
            out["recommended_build_states"] = []
        try:
            out["production_lines"] = [
                {"line_index": line["index"], "equipment": line.get("equipment"), "factories": line.get("factories")}
                for line in self.production_lines(tag)
                if line.get("class") == "CMilitaryProductionLine"
            ][:8]
        except Exception:
            out["production_lines"] = []
        try:
            out["available_decisions"] = [d["key"] for d in self.decisions(tag, "visible", rich=False)][:12]
        except Exception:
            out["available_decisions"] = []
        try:
            out["recommended_ideas"] = [i["id"] for i in self.recommended_ideas(tag)["ideas"]][:10]
        except Exception:
            out["recommended_ideas"] = []
        out["breakout_tactics_guide"] = self._breakout_tactics_guide(tag)
        return out

    def _alert_pp_const_divs(self, tag, out):
        """检查政治点积压、建造队列过短与未编组师三类基础告警。"""
        import diag as _diag
        try:
            pp = self.politics(tag)["political_power"]
            if pp >= 160:
                out.append("PP_HIGH: 政治点数 %d，可切换法案/任命顾问或点决议" % pp)
        except (OSError, KeyError, AttributeError, TypeError, ValueError, RuntimeError, IndexError, ZeroDivisionError, ImportError) as _e:
            _diag.warn("housekeep.alerts.politics", _e)
        try:
            q = len(self.construction_queue(tag))
            if q < 6:
                out.append("CONSTRUCTION_LOW: 建造队列仅 %d 项，民工即将闲置" % q)
        except (OSError, KeyError, AttributeError, TypeError, ValueError, RuntimeError, IndexError, ZeroDivisionError, ImportError) as _e:
            _diag.warn("housekeep.alerts.construction", _e)
        try:
            n = len(self.unassigned_divisions(tag))
            if n:
                out.append("UNASSIGNED_DIVS: %d 个师未编入集团军" % n)
        except (OSError, KeyError, AttributeError, TypeError, ValueError, RuntimeError, IndexError, ZeroDivisionError, ImportError) as _e:
            _diag.warn("housekeep.alerts.divisions", _e)

    def _alert_idle_mil_factories(self, tag, out):
        """检查是否存在 >=2 座闲置军工厂并追加告警。"""
        try:
            lines = self.production_lines(tag)
            idle_mil = None
            if hasattr(self, "factory_allocation"):
                fa = self.factory_allocation(tag)
                if isinstance(fa, dict) and fa.get("source") == "engine_production_status":
                    idle_mil = int(fa.get("military_idle") or 0)
            if idle_mil is None:
                total = self._c(tag).summary().get("military_factories") or 0
                used = sum(
                    int(line.get("factories") or 0)
                    for line in lines
                    if line.get("class") == "CMilitaryProductionLine"
                )
                idle_mil = max(0, total - used)
            if idle_mil >= 2:
                out.append("MIL_FACTORY_IDLE: %d 座军工厂闲置未分配" % idle_mil)
        except (OSError, KeyError, AttributeError, TypeError, ValueError, RuntimeError, IndexError, ZeroDivisionError, ImportError) as _e:
            import diag as _diag
            _diag.warn("housekeep.alerts.mil_factories", _e)

    def alerts(self, tag=None):
        """生成面向概览页的可读红点摘要列表。"""
        import diag as _diag
        out = []
        try:
            if not self.current_focus(tag):
                sel = self.selectable_focuses(tag)
                if sel.get("recommended"):
                    out.append(
                        "FOCUS_IDLE: 国策槽空置，推荐 %s (%s)"
                        % (sel["recommended"], sel.get("recommended_reason") or "")
                    )
        except (OSError, KeyError, AttributeError, TypeError, ValueError, RuntimeError, IndexError, ZeroDivisionError, ImportError) as _e:
            _diag.warn("housekeep.alerts.focus", _e)
        try:
            slots = self.research_slots(tag)
            empty = [s["slot"] for s in slots if not s.get("slot_busy")]
            if empty:
                cands = self.available_research(tag)[:3]
                out.append(
                    "RESEARCH_IDLE: %d 个科研槽空置 (slot %s)，推荐 %s"
                    % (len(empty), ", ".join(map(str, empty)), ", ".join(cands))
                )
        except (OSError, KeyError, AttributeError, TypeError, ValueError, RuntimeError, IndexError, ZeroDivisionError, ImportError) as _e:
            _diag.warn("housekeep.alerts.research", _e)
        self._alert_pp_const_divs(tag, out)
        self._alert_idle_mil_factories(tag, out)
        return out


__all__ = ["OrchestrateHousekeepMixin"]
