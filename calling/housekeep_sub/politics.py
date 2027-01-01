# -*- coding: utf-8 -*-
"""政治点数（法案、决议、理念槽）与大战略学说托管子 Mixin。"""
from __future__ import annotations

import time as _t

from .state import _LEADER_FAULTED

_EXTRA_LAW_KEYS = {
    "undisturbed_isolation",
    "isolation",
    "civilian_economy",
    "tot_economic_mobilisation",
    "disarmed_nation",
    "volunteer_only",
    "service_by_requirement",
    "all_adults_serve",
    "scraping_the_barrel",
    "closed_economy",
    "free_trade",
    "export_focus",
    "limited_exports",
}


class PoliticsHousekeepMixin:
    """政治法案、决议、理念槽与大战略学说托管 Mixin。"""

    # 每条法案链按从优到劣排序，仅在国家当前已启用同链法案时尝试向上升级。
    LAW_CHAINS = (
        ("war_economy", "partial_economic_mobilisation", "low_economic_mobilisation"),
        ("extensive_conscription", "limited_conscription", "volunteer_only"),
        ("export_focus", "limited_exports", "free_trade"),
    )
    SAFE_DECISIONS = (
        "improved_worker_conditions",
        "war_bonds",
        "infrastructure_building_slot",
        "GER_mefo_bills_extension",
        "anti_fascist_raids",
        "anti_communist_raids",
        "anti_democratic_raids",
    )
    _DANGER = (
        "civil_war",
        "surrender",
        "abdicate",
        "concede",
        "abandon",
        "oppose",
        "capitulate",
        "join_war",
    )
    PREF_CONCERNS = (
        "ig_farben",
        "krupp",
        "siemens",
        "rheinmetall",
        "mauser",
        "opel",
        "henschel",
        "messerschmitt",
        "junkers",
        "porsche",
        "man",
        "bofors",
        "skoda",
    )

    def _law_keys(self):
        """汇总所有经济/征兵/贸易法案键，避免被空理念槽采购逻辑误操作。"""
        keys = set(_EXTRA_LAW_KEYS)
        for chain in self.LAW_CHAINS:
            keys.update(chain)
        return keys

    def _rank_idea_entry(self, entry):
        """按偏好工业企业/设计师顺序对候选理念条目排序。"""
        k = (entry.get("key") or "").lower()
        for i, pref in enumerate(self.PREF_CONCERNS):
            if k == pref:
                return (0, i, k)
        for i, pref in enumerate(self.PREF_CONCERNS):
            if k.startswith(pref) or pref in k:
                return (1, i, k)
        return (2, 0, k)

    def _fill_idea_slots(self, tag=None, max_buys=8, deadline=None):
        """仅为空置的非法律理念分类采购工业企业/设计师/顾问。"""
        c = self._c(tag)
        active = self._idea_entries(tag, "active")
        active_keys = {a["key"] for a in active}
        active_cats = {a["category"] for a in active if a.get("category")}
        laws = self._law_keys()
        all_ideas = self._idea_entries(tag, "all")

        bought = []
        for entry in sorted(all_ideas, key=self._rank_idea_entry):
            if len(bought) >= max_buys:
                break
            if deadline is not None and _t.monotonic() >= deadline:
                break
            if float(c.political_power) < 150:
                break
            k, cat = entry.get("key"), entry.get("category")
            if not k or not cat or cat in active_cats or k in active_keys or k in laws:
                continue
            try:
                res = self.add_idea(k, tag=tag)
            except Exception as exc:
                bought.append({"idea": k, "ok": False, "error": str(exc)})
                continue
            if res.get("ok"):
                bought.append({
                    "idea": k,
                    "ok": True,
                    "pp_before": res.get("pp_before"),
                    "pp_after": res.get("pp_after"),
                })
                active_cats.add(cat)
                active_keys.add(k)
        return bought

    def _upgrade_laws_step(self, tag, pp, active, deadline, actions):
        """按 LAW_CHAINS 顺序升级国家当前已启用法案链，不盲猜未启用链。"""
        trimmed = False
        for chain in self.LAW_CHAINS:
            if _t.monotonic() >= deadline:
                trimmed = True
                break
            if pp < 150:
                break
            cur = next((x for x in chain if x in active), None)
            if cur is None:
                actions.append({
                    "law": None,
                    "chain": list(chain),
                    "skipped": "no active law from this chain",
                })
                continue
            if cur == chain[0]:
                continue
            pp = self._try_upgrade_law_chain(tag, chain, cur, pp, active, actions)
        return pp, trimmed

    def _try_upgrade_law_chain(self, tag, chain, cur, pp, active, actions):
        """在单条法案链内按优先级由高到低尝试升级，成功一次即止。"""
        for want in chain:
            if want == cur:
                break
            if want in active:
                continue
            try:
                res = self.add_idea(want, tag=tag)
            except Exception as e:
                res = {"ok": False, "error": str(e)}
            actions.append({
                "law": want,
                "from": cur,
                "ok": bool(res.get("ok")),
                "error": res.get("error") or res.get("last_error"),
            })
            if res.get("ok"):
                pp = float(self._c(tag).political_power)
                active.add(want)
                break
        return pp

    def _select_decisions_step(self, tag, pp, deadline, actions):
        """执行白名单安全决议；当 PP >= 400 时补充过滤危险关键词后的可见决议。"""
        if pp < 150:
            return pp, False
        if _t.monotonic() >= deadline:
            return pp, True
        try:
            vis = [d["key"] for d in self.decisions(tag, "visible", rich=False)]
        except Exception:
            vis = []
        cands = [d for d in self.SAFE_DECISIONS if d in vis]
        if pp >= 400:
            for d in vis:
                if d not in cands and not any(b in d.lower() for b in self._DANGER):
                    cands.append(d)
        trimmed = False
        for dec in cands[:4]:
            if pp < 150:
                break
            if _t.monotonic() >= deadline:
                trimmed = True
                break
            try:
                res = self.select_decision(dec, tag=tag)
            except Exception as e:
                res = {"ok": False, "error": str(e)}
            actions.append({"decision": dec, "ok": bool(res.get("ok")), "error": res.get("error")})
            if res.get("ok"):
                pp = float(self._c(tag).political_power)
        return pp, trimmed

    def _buy_ideas_step(self, tag, pp, deadline, actions):
        """在法案与决议之后为空置理念槽采购工业企业或设计师。"""
        if pp < 150:
            return pp, False
        if _t.monotonic() >= deadline:
            return pp, True
        try:
            ideas = self._fill_idea_slots(tag=tag, max_buys=4, deadline=deadline)
        except Exception as e:
            ideas = [{"ok": False, "error": str(e)}]
        for row in ideas:
            actions.append({
                "idea_slot": row.get("idea"),
                "ok": bool(row.get("ok")),
                "error": row.get("error"),
            })
        if ideas:
            pp = float(self._c(tag).political_power)
        return pp, False

    def _recruit_fallback_leaders_step(self, tag, pp, deadline, actions):
        """当 PP 积压 >= 600 且理念槽已满时，兜底招募将领并在 sig=11 时进程级熔断。"""
        if pp < 600 or _LEADER_FAULTED[0] or _t.monotonic() >= deadline:
            return pp, False
        trimmed = False
        for _ in range(2):
            if pp < 600:
                break
            if _t.monotonic() >= deadline:
                trimmed = True
                break
            try:
                res = self.recruit_unit_leader(0, tag=tag)
            except Exception as e:
                res = {"ok": False, "error": str(e)}
            is_dict = isinstance(res, dict)
            if is_dict and "sig=11" in str(res.get("error") or ""):
                _LEADER_FAULTED[0] = True
            actions.append({
                "recruit_leader": "general",
                "ok": bool(res.get("ok")) if is_dict else False,
                "verified": res.get("verified") if is_dict else None,
                "error": res.get("error") if is_dict else None,
            })
            pp = float(self._c(tag).political_power)
            if not is_dict or not res.get("ok"):
                break
        return pp, trimmed

    def housekeep_politics(self, tag=None, budget_s=12.0):
        """按预算限额依次花费政治点数：法案升级 -> 安全决议 -> 空理念槽 -> 兜底募将。"""
        t0 = _t.monotonic()
        step_budget = float(budget_s or 12.0)
        deadline = t0 + step_budget
        pol = self.politics(tag)
        pp_before = float(pol["political_power"])
        pp = pp_before
        active = set(pol.get("active_ideas") or [])
        actions = []

        pp, trim1 = self._upgrade_laws_step(tag, pp, active, deadline, actions)
        pp, trim2 = self._select_decisions_step(tag, pp, deadline, actions)
        pp, trim3 = self._buy_ideas_step(tag, pp, deadline, actions)
        pp, trim4 = self._recruit_fallback_leaders_step(tag, pp, deadline, actions)
        budget_trimmed = trim1 or trim2 or trim3 or trim4

        pp = float(self._c(tag).political_power)
        out = {
            "ok": True,
            "pp_before": pp_before,
            "pp": pp,
            "pp_delta": round(pp - pp_before, 2),
            "actions": actions,
            "elapsed_s": round(_t.monotonic() - t0, 2),
            "note": "" if any(a.get("ok") for a in actions) else "no applicable law or decision",
        }
        if budget_trimmed:
            out["budget_trimmed"] = True
            prefix = (out["note"] + "; ") if out["note"] else ""
            out["note"] = prefix + (
                "hit %.0fs politics step budget; remaining items deferred to next turn"
                % step_budget
            )
        return out

    def _read_xp_snapshot(self, tag=None):
        """只读获取三军经验快照供学说回执展示。"""
        try:
            co = self._c(tag)
            xm = getattr(co, "experience", None)
            if not isinstance(xm, dict) and hasattr(co, "summary"):
                xm = (co.summary() or {}).get("experience")
            if isinstance(xm, dict):
                return {k: round(float(v), 1) for k, v in xm.items() if isinstance(v, (int, float))}
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('housekeep_sub.politics._read_xp_snapshot', _diag_e)
        return None

    def housekeep_doctrines(self, tag=None):
        """按剧本清单解锁大战略学说（同进程同国家成功一次后跳过）。"""
        done = getattr(self, "_doctrine_done", None)
        if done is None:
            done = self._doctrine_done = set()
        try:
            import playbooks
            docs = (playbooks.get_playbook(self._c(tag).tag) or {}).get("grand_doctrines") or []
        except Exception:
            docs = []
        out = []
        pid = getattr(getattr(self, "p", None), "pid", None)
        for d in docs:
            key = (pid, self._c(tag).tag, d)
            if key in done:
                out.append({"doctrine": d, "skipped": "already unlocked"})
                continue
            try:
                r = self.unlock_doctrine(d, tag=tag) or {}
            except Exception as e:
                r = {"ok": False, "error": str(e)}
            out.append({
                "doctrine": d,
                "ok": bool(r.get("ok")),
                "stored": r.get("stored"),
                "note": r.get("note"),
                "xp_service": r.get("xp_service"),
                "current_xp": r.get("current_xp"),
                "likely_reason": r.get("likely_reason"),
                "error": r.get("error"),
            })
            if r.get("ok"):
                done.add(key)
        ret_doc = {"ok": True, "attempts": out}
        xp_snap = self._read_xp_snapshot(tag)
        if xp_snap:
            ret_doc["xp"] = xp_snap
        return ret_doc


__all__ = ["PoliticsHousekeepMixin"]
