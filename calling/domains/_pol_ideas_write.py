# -*- coding: utf-8 -*-
"""法案替换、理念增删、推荐法案与角色顾问聘用子 Mixin（拆分自 calling/domains/politics.py）。"""
from __future__ import annotations

import sys

from ._shared import CO_POLITICS, IDEA_NAME, PL_ACTIVE_IDEAS, _arr, item_name as _shared_item_name

# 推荐法案检查顺序（纯内存预筛）
_RECOMMENDED_LAW_ORDER = (
    "free_trade", "export_focus", "limited_exports", "autarkic_economy", "closed_economy",
    "civilian_economy", "low_economic_mobilisation", "partial_economic_mobilisation",
    "war_economy", "tot_economic_mobilisation", "totaler_krieg_economy",
    "extensive_conscription", "service_by_requirement", "all_adults_serve",
    "scraping_the_barrel", "all_men_serve", "total_mobilization",
)


def _item_name(p, addr):
    """动态透传门面模块上的 item_name，兼容测试 mock.patch('domains.politics.item_name')。"""
    for mod_name in ("domains.politics", "calling.domains.politics"):
        mod = sys.modules.get(mod_name)
        if mod is not None:
            fn = getattr(mod, "item_name", None)
            if fn is not None and fn is not _shared_item_name:
                return fn(p, addr)
    return _shared_item_name(p, addr)


def _check_law_ws_gate(ws, need_ws, strict_gt):
    """校验法案战争支持度门槛（支持严格大于与大于等于），不满足时返回原因文案。"""
    if strict_gt and need_ws > 0:
        if ws <= need_ws + 1e-6:
            return "needs war_support > %.2f (strictly greater; have %.2f)" % (need_ws, ws)
    elif ws < need_ws:
        return "needs war_support >= %.2f (have %.2f)" % (need_ws, ws)
    return None


class PoliticsIdeasWriteMixin:
    """法案替换、推荐预筛、理念增删与顾问聘用写操作 Mixin。"""

    # 法案等级映射，避免 recommended_ideas 推荐降级当前经济/征兵法案
    _LAW_RANK = {
        "undisturbed_isolation": 0, "isolation": 1, "civilian_economy": 2,
        "low_economic_mobilisation": 3, "partial_economic_mobilisation": 4,
        "war_economy": 5, "autarkic_economy": 5,
        "tot_economic_mobilisation": 6, "totaler_krieg_economy": 7,
        "disarmed_nation": 0, "volunteer_only": 1, "limited_conscription": 2,
        "extensive_conscription": 3, "service_by_requirement": 4,
        "all_adults_serve": 5, "all_men_serve": 5, "scraping_the_barrel": 6,
    }

    def _find_idea(self, key, tag=None):
        """在本国全部 CIdea 实例中按 key 查找目标条目。"""
        for e in self._idea_entries(tag, "all"):
            if e["key"] == key:
                return e
        return None

    def _active_idea_in_category(self, category, tag=None):
        """查找指定法案类别指针下本国当前生效的 CIdea 实例。"""
        if not category:
            return None
        for e in self._idea_entries(tag, "active"):
            if e["category"] == category:
                return e
        return None

    def _replace_cmd(self, old, new, tag=None):
        """构造同类别法案替换命令 CReplaceIdea。"""
        c = self._c(tag)
        return self.cmd.make("CReplaceIdea", tag=c.tag_id, old_ptr=old["ptr"], new_ptr=new["ptr"])

    def _free_cmd(self, cmd_ptr):
        """将干跑构造但未投递的命令对象归还游戏堆内存，避免堆泄漏。"""
        if not cmd_ptr:
            return
        try:
            self.free(cmd_ptr)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('domains._pol_ideas_write._free_cmd', _diag_e)

    def _replace_can_execute(self, old, new, tag=None):
        """Windows PE 下交由 replace_idea 内部 cmdwin 门禁核验。"""
        return False

    def replace_idea(self, key, tag=None):
        """使用引擎原生命令替换同类别当前法案，并轮询验证是否真正生效。"""
        c = self._c(tag)
        new = self._find_idea(key, tag)
        if not new:
            raise KeyError("idea not found: %s" % key)
        old = self._active_idea_in_category(new["category"], tag)
        if not old:
            raise KeyError("no active idea in category for: %s" % key)
        before = c.political_power
        why = self._idea_block_reason(key, c, tag)
        with self:
            rv = self._run_cmd(self._replace_cmd(old, new, tag))
        # 法案变更在后续 tick 落地，轮询确认而非单次休眠
        active = set()
        for _ in range(10):
            self._settle(0.3)
            active = set(self.politics(c.tag)["active_ideas"])
            if key in active:
                break
        out = {
            "ok": key in active, "idea": key, "old": old["key"], "method": "replace",
            "run": bool(rv & 0xFF), "error": getattr(self, "_last_cmd_error", ""),
            "pp_before": before, "pp_after": c.political_power, "active": key in active,
        }
        if key not in active:
            try:
                ws_rej = (c.summary() or {}).get("war_support")
            except Exception:
                ws_rej = None
            self._record_engine_rejected_idea(key, tag=c.tag, ws=ws_rej)
            snip = None if why else self._law_available_snippet(key)
            fallback_msg = (
                "the engine refused the law change (CanExecute said no; script available: {%s})" % snip
                if snip else "the engine refused the law change (CanExecute said no; nothing else changed)"
            )
            out["reason"] = why or fallback_msg
            if snip:
                out["available_trigger"] = snip
        return out

    def _resolve_law_war_requirement(self, target_tag, ideology, at_war, need_war, non_auto_war):
        """根据意识形态与战争状态判断法案是否因未开战被阻断，返回阻断文案或 None。"""
        effective_need_war = need_war
        if non_auto_war and not effective_need_war:
            ideo = ideology
            if ideo is None:
                try:
                    import legality as _leg_ig
                    ideo = _leg_ig.ruling_ideology(self, target_tag)
                except Exception:
                    ideo = None
            if ideo and str(ideo).lower() not in ("fascism", "communism"):
                effective_need_war = True
        if not effective_need_war:
            return None
        if at_war is None:
            try:
                import combat as _cb_br
                at_war = bool(_cb_br.at_war(self, target_tag))
            except Exception:
                try:
                    at_war = bool(self.wars(target_tag).get("at_war"))
                except Exception:
                    at_war = False
        if not at_war:
            return (
                "needs a war (non-fascist/communist requires has_war=yes)"
                if (non_auto_war and not need_war) else "needs a war (this law is war-only)"
            )
        return None

    def _idea_block_reason(self, key, c, tag=None, summary=None, at_war=None, ideology=None):
        """尽力解释法案变更被引擎拒绝的原因（战支阈值、战争条件及 PP 费用）。"""
        reasons = []
        try:
            s = summary if isinstance(summary, dict) else c.summary()
            pp = int(s.get("political_power") or 0)
            ws = float(s.get("war_support") or 0)
        except Exception:
            return None
        gate = self._LAW_GATE.get(key)
        if gate:
            need_ws, need_war, strict_gt, non_auto_war = self._unpack_law_gate(gate)
            war_msg = self._resolve_law_war_requirement(tag or c.tag, ideology, at_war, need_war, non_auto_war)
            if war_msg:
                reasons.append(war_msg)
            ws_msg = _check_law_ws_gate(ws, need_ws, strict_gt)
            if ws_msg:
                reasons.append(ws_msg)
            if key in self._LAWS_NEED_WAR_WITH_MAJOR:
                wmaj = self._at_war_with_major(tag)
                if wmaj is False:
                    reasons.append("needs a war with a MAJOR power (has_war_with_major = yes)")
                elif wmaj is None:
                    reasons.append("needs a war with a MAJOR power (major set unreadable)")
            if pp < 150:
                reasons.append("costs 150 political power (have %d)" % pp)
        return "; ".join(reasons) or None

    def can_replace_idea(self, key, tag=None):
        """校验目标法案是否存在且可在同类别中替换。"""
        new = self._find_idea(key, tag)
        if not new:
            return {"id": key, "legal": False, "error": "idea not found"}
        old = self._active_idea_in_category(new["category"], tag)
        if not old:
            return {"id": key, "legal": False, "error": "no active idea in category"}
        with self:
            ok = self._replace_can_execute(old, new, tag)
        return {"id": key, "legal": ok, "current": old["key"], "method": "replace", "ptr": new["ptr"]}

    def _eval_recommended_law(self, k, old, c, ws, at_war):
        """对单条候选推荐法案做纯 Python 预筛，返回阻断原因字符串或 None。"""
        cur_rank = self._LAW_RANK.get(old["key"])
        new_rank = self._LAW_RANK.get(k)
        if cur_rank is not None and new_rank is not None and new_rank <= cur_rank:
            return "would downgrade the current law %s" % old["key"]
        gate_raw = self._LAW_GATE.get(k, (0.50, False, True, False))
        need_ws, need_war, strict_gt, non_auto_war = self._unpack_law_gate(gate_raw)
        if self._resolve_law_war_requirement(c.tag, None, at_war, need_war, non_auto_war):
            return "needs a war"
        return _check_law_ws_gate(ws, need_ws, strict_gt)

    def recommended_ideas(self, tag=None, force=False):
        """纯 Python 内存预筛候选法案（零游戏调用、零注入，过滤降级与未达门控项）。"""
        c = self._c(tag)
        active = {a["key"] for a in self._idea_entries(tag, "active")}
        ws = float(c.summary().get("war_support") or 0.0)
        try:
            import combat
            at_war = bool(combat.at_war(self, c.tag))
        except Exception:
            at_war = False
        have = {i["key"]: i for i in self._idea_entries(tag, "all")}
        out, blocked = [], []
        for k in _RECOMMENDED_LAW_ORDER:
            if k not in have or k in active:
                continue
            new = have[k]
            old = self._active_idea_in_category(new["category"], tag)
            if not old:
                continue
            why = self._eval_recommended_law(k, old, c, ws, at_war)
            if why is not None:
                blocked.append({"id": k, "why": why})
                continue
            if k in self._LAWS_NEED_WAR_WITH_MAJOR:
                wmaj = self._at_war_with_major(c.tag)
                if wmaj is not True:
                    blocked.append({"id": k, "why": (
                        "needs a war with a MAJOR power (has_war_with_major = yes)"
                        if wmaj is False else
                        "needs a war with a MAJOR power (major set unreadable)"
                    )})
                    continue
            out.append({
                "id": k, "ptr": new["ptr"], "cost_pp": 150,
                "affordable": c.political_power >= 150, "legal": True,
                "current": old["key"], "method": "replace", "prefilter": True,
            })
        return {
            "political_power": c.political_power, "ideas": out, "blocked": blocked,
            "war_support": ws, "at_war": at_war, "cached": False, "source": "python_prefilter",
        }

    def idea_definitions(self):
        """读取全局 CIdeaDatabase 定义指针映射表并实例缓存。"""
        if getattr(self, "_idea_defs", None) is not None:
            return self._idea_defs
        db = self.oi.singleton("CIdeaDatabase")
        out = {}
        if db:
            for x in _arr(self.p, db, 0x68):
                k = _item_name(self.p, x + IDEA_NAME)
                if k:
                    out[k] = x
        self._idea_defs = out
        return out

    def add_idea(self, key, tag=None):
        """应用理念/法案：同类别已占走 CReplaceIdea，否则走 CAddIdea，未找到回退顾问聘用。"""
        c = self._c(tag)
        active = {a["key"] for a in self._idea_entries(tag, "active")}
        if key in active:
            return {
                "ok": True, "idea": key, "method": "already_active", "run": True,
                "active": True, "pp_before": c.political_power, "pp_after": c.political_power,
            }
        new = self._find_idea(key, tag)
        if new and new["category"] and self._active_idea_in_category(new["category"], tag):
            return self.replace_idea(key, tag)
        ptr = self.idea_definitions().get(key) or (new["ptr"] if new else None)
        if not ptr:
            try:
                hired = self.hire_advisor(key, tag)
            except Exception as e:
                hired = {"ok": False, "attempted": False, "error": repr(e)}
            if hired.get("attempted"):
                return hired
            raise KeyError("idea not found: %s" % key)
        before = c.political_power
        with self:
            rv = self._run_cmd(self.cmd.make("AddIdea", tag=c.tag_id, idea_ptr=ptr, flag=1))
        self._settle()
        active2 = set(self.politics(c.tag)["active_ideas"])
        out = {
            "ok": key in active2, "idea": key, "method": "add", "run": bool(rv & 0xFF),
            "error": getattr(self, "_last_cmd_error", ""), "pp_before": before,
            "pp_after": c.political_power, "active": key in active2,
        }
        if key not in active2:
            self._record_engine_rejected_idea(key, tag=c.tag)
            out["reason"] = self._idea_block_reason(key, c, tag) or (
                "the engine refused the idea (nothing changed; national spirits cannot be added "
                "this way -- advisors go through hoi4_hire_advisor)"
            )
        return out

    def remove_idea(self, key, tag=None):
        """移除本国当前生效的指定理念并验证已移除。"""
        p, c = self.p, self._c(tag)
        pol = p.u64(c.ptr + CO_POLITICS)
        for i in _arr(p, pol, PL_ACTIVE_IDEAS):
            if _item_name(p, i + IDEA_NAME) == key:
                with self:
                    self.cmd.send("RemoveIdea", tag=c.tag_id, idea_ptr=i, flag=1)
                self._settle()
                return {"ok": key not in self.politics(c.tag)["active_ideas"], "idea": key}
        raise KeyError("not an active idea: %s" % key)

    def idea_categories(self, tag=None):
        """枚举全局 CIdeaDatabase 中的全部法案与顾问类别名称。"""
        p = self.p
        db = self.oi.singleton("CIdeaDatabase")
        out = []
        for c in _arr(p, db, 0x98):
            nm = None
            for o in range(0, 0x200, 8):
                v = _item_name(p, c + o)
                if v and v.isprintable() and 2 < len(v) < 48:
                    nm = v
                    break
            out.append(nm)
        return [x for x in out if x]

    def _find_advisor_row(self, key, tag):
        """在本国静态顾问表中按 character、idea_token 或去 TAG 前缀名匹配顾问记录。"""
        import advisors as _adv

        k = (key or "").lower()
        pref = tag.lower() + "_"
        for r in _adv.load_advisors(tag):
            ch_low = r["character"].lower()
            if k in {ch_low, r["idea_token"].lower(), ch_low.replace(pref, "")}:
                return r
        return None

    def _check_advisor_script_gate(self, row, tag):
        """注入前用 legality 校验顾问脚本触发器，确定不满足时返回失败字典，否则返回 None。"""
        try:
            import legality as _leg
            st = _leg._state(self, tag)
            eval_tri = getattr(_leg, "_eval_tristate", None)
            for bname in ("visible_block", "available_block"):
                blk = row.get(bname)
                if not blk:
                    continue
                unk = []
                if callable(eval_tri):
                    is_unmet = (eval_tri(blk, st, unk) is False)
                else:
                    is_unmet = (not _leg._eval(blk, st, unk) and not unk)
                if is_unmet:
                    return {
                        "ok": False, "attempted": False, "advisor": row["character"],
                        "slot": row.get("slot"),
                        "error": "%s condition unmet: {%s}" % (bname, " ".join(blk.split())[:160]),
                    }
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('domains._pol_ideas_write._check_advisor_script_gate', _diag_e)
        return None

    def _maybe_record_advisor_slot_full(self, row, token, slot, tag, cost, pp0):
        """若顾问未在职、PP 足够且脚本触发器全明确满足但仍被 CanExecute 拒绝，则记该槽位实质满槽。"""
        try:
            if pp0 < (cost if cost else 150) or not slot:
                return
            adv_info = self.active_character_advisors(tag) or {}
            sl_act = list(((adv_info.get("slots") or {}).get(slot) or {}).get("active") or ())
            if any(str(x).lower() in (row["character"].lower(), token) for x in sl_act):
                return
            import legality as _leg_sf
            st_sf, u_sf = _leg_sf._state(self, tag), []
            for bn in ("visible_block", "available_block"):
                bt = row.get(bn)
                if bt and _leg_sf._eval_tristate(bt, st_sf, u_sf) is not True:
                    return
            if not u_sf:
                self._record_engine_slot_full(slot, tag=tag, active_fp=sl_act)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('domains._pol_ideas_write._maybe_record_advisor_slot_full', _diag_e)

    def _build_hire_win32_result(self, row, token, slot, cost, pp0, can0, packed, r, cw):
        """读回 CanExecute 翻转与 PP 变化，拼装 Windows PE 聘用顾问结果字典。"""
        can1 = cw.can_add_advisor(self, packed, slot)
        try:
            pp1 = int(self.player().summary().get("political_power") or 0)
        except Exception:
            pp1 = pp0
        delta = int(pp1) - int(pp0)
        pp_spent_amount = -delta if delta < 0 else 0
        pp_spent = bool(pp_spent_amount > 0)
        pp_delta_note = None
        if cost and pp_spent_amount and abs(int(cost) - int(pp_spent_amount)) >= 1:
            pp_delta_note = (
                "cost is the scripted price (%d) while pp_spent_amount is the observed balance drop (%d): "
                "the command drain runs the clock for a few game days, so political power earned in the "
                "meantime reduces the visible drop." % (int(cost), int(pp_spent_amount))
            )
        applied = bool((can0 is True and can1 is False) or pp_spent)
        err = "" if applied else (
            "CAddAdvisorCommand was queued (rv=%s) but the hire did not land: CanExecute is still %s "
            "and PP went %d -> %d. The game may have been held by a popup (drained=%s). Check the "
            "available/visible trigger; a slot holds three advisors."
            % (r.get("posted"), can1, pp0, pp1, r.get("drained"))
        )
        return {
            "ok": applied, "attempted": True, "advisor": row["character"], "idea_token": token,
            "slot": slot, "cost": cost if cost else (pp_spent_amount or None),
            "political_power_before": pp0, "political_power_after": pp1,
            "can_execute_before": can0, "can_execute_after": can1,
            "pp_spent": pp_spent, "pp_spent_amount": pp_spent_amount,
            "pp_delta_note": pp_delta_note, "drained": r.get("drained"),
            "rv": r.get("posted"), "error": err,
        }

    def _hire_advisor_win32(self, row, c, slot):
        """Windows PE 路径：通过 cmdwin CAddAdvisorCommand 门禁、投递并读回验证。"""
        import cmdwin as _cw

        token, cost = (row.get("idea_token") or "").lower(), int(row.get("cost") or 0)
        try:
            pp0 = int(self.player().summary().get("political_power") or 0)
        except Exception:
            pp0 = 0
        if cost and pp0 < cost:
            return {
                "ok": False, "attempted": False, "advisor": row["character"], "slot": slot,
                "cost": cost, "political_power": pp0,
                "error": "not enough political power: have %d, need %d" % (pp0, cost),
            }
        try:
            h = self.character_handle(row["character"], c.tag)
            packed = (h["id"] << 32) | (h["type"] & 0xFFFFFFFF)
            can0 = _cw.can_add_advisor(self, packed, slot)
            if can0 is False:
                self._record_engine_rejected_idea(row["character"], tag=c.tag, slot=slot)
                self._record_engine_rejected_idea(token, tag=c.tag, slot=slot)
                self._maybe_record_advisor_slot_full(row, token, slot, c.tag, cost, pp0)
                return {
                    "ok": False, "attempted": True, "advisor": row["character"],
                    "idea_token": token, "slot": slot, "cost": cost, "political_power": pp0,
                    "can_execute": 0,
                    "error": (
                        "the game's own CAddAdvisorCommand::CanExecute rejects this hire (slot %r): "
                        "the character is already hired, that slot is full, its script trigger is "
                        "unmet, or the cost cannot be paid. Pick another advisor." % slot
                    ),
                }
            r = _cw.post_drained(self, _cw.make_add_advisor(self, packed, slot))
            r["handle"] = hex(packed)
        except Exception as e:
            return {"ok": False, "attempted": True, "advisor": row["character"],
                    "slot": slot, "error": "could not build CAddAdvisorCommand: %s" % e}
        return self._build_hire_win32_result(row, token, slot, cost, pp0, can0, packed, r, _cw)

    def hire_advisor(self, key, tag=None, slot_override=None):
        """聘用政治顾问、军种参谋长、总司令部或理论家（Windows PE 原生 CAddAdvisorCommand 路径）。"""
        c = self._c(tag)
        row = self._find_advisor_row(key, c.tag)
        if row is None:
            return {"ok": False, "attempted": False, "error": "no advisor named %r for %s" % (key, c.tag)}
        gate_err = self._check_advisor_script_gate(row, c.tag)
        if gate_err is not None:
            return gate_err
        ch, pref, ch_low = 0, c.tag.lower() + "_", row["character"].lower()
        for r in (self.characters(c.tag) or {}).get("characters", []):
            ck = (r.get("key") or "").lower()
            if ck == ch_low or ck.endswith(ch_low.replace(pref, "")):
                ch = int(r["ptr"], 16)
                break
        if not ch and sys.platform != "win32":
            return {"ok": False, "attempted": True, "error": "CCharacter for %s not found" % row["character"]}
        slot = slot_override if slot_override is not None else (row.get("slot") or "")
        if sys.platform == "win32":
            return self._hire_advisor_win32(row, c, slot)
        raise NotImplementedError("hire_advisor requires Windows PE 1.19.5.0")


__all__ = ["PoliticsIdeasWriteMixin"]
