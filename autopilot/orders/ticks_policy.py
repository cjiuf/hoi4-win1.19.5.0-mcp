# -*- coding: utf-8 -*-
"""PP 政治议程与 XP 编制/学说双子系统确定性执行官。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn

from .predicates import _extract_core_laws, eval_predicate
from .registry import CORE_LAW_SLOTS, _DOCTRINE_SERVICE


def _collect_active_advisor_tokens(g, ctx, active_ideas):
    """零注入合并 CCountryCharacters+0x58 已在职人物顾问及其别名映射。"""
    my_tag_u = str(ctx.get("tag") or "").upper()
    tag_pref_l = (my_tag_u.lower() + "_") if my_tag_u else ""
    active_adv_low = {str(x).lower() for x in active_ideas if x}
    if not hasattr(g, "active_character_advisors"):
        return active_adv_low, tag_pref_l
    try:
        ca_pp = g.active_character_advisors(ctx["tag"]) or {}
        raw_toks = set()
        for row_a in (ca_pp.get("active") or ()):
            tok_a = str(row_a.get("idea_token") or "").lower()
            if not tok_a:
                continue
            raw_toks.add(tok_a)
            active_adv_low.add(tok_a)
            if tag_pref_l:
                active_adv_low.add(tok_a[len(tag_pref_l):] if tok_a.startswith(tag_pref_l) else (tag_pref_l + tok_a))
        if raw_toks:
            try:
                import advisors as _adv_pp
                for ar in (_adv_pp.load_advisors(my_tag_u) or ()):
                    a_tok, a_chr = str(ar.get("idea_token") or "").lower(), str(ar.get("character") or "").lower()
                    if a_tok in raw_toks or a_chr in raw_toks:
                        if a_tok:
                            active_adv_low.add(a_tok)
                        if a_chr:
                            active_adv_low.add(a_chr)
            except Exception as _exc:
                _diag_warn('autopilot\\orders\\ticks_policy._collect_active_advisor_tokens', _exc)
    except Exception as _exc:
        _diag_warn('autopilot\\orders\\ticks_policy._collect_active_advisor_tokens', _exc)
    return active_adv_low, tag_pref_l


def _sync_post_pp_purchase(g, st, ctx, key, item, active_ideas, pp_now, cost):
    """成功购入法案/顾问后立刻刷新同槽旧法案与核心法案基线，防止误报外部篡改。"""
    try:
        import advisors as _adv_pp
        cat_now = _adv_pp.load_ideas_catalog() or {}
    except Exception:
        cat_now = {}
    new_slot = (cat_now.get(key) or {}).get("slot") or item.get("slot")
    if new_slot in CORE_LAW_SLOTS:
        for old_k in list(active_ideas):
            if old_k != key and (cat_now.get(old_k) or {}).get("slot") == new_slot:
                active_ideas.discard(old_k)
    active_ideas.add(key)
    pol_after = None
    try:
        pol_after = g.politics(ctx["tag"]) or {}
        pp_now = float(pol_after.get("political_power", pp_now - cost))
    except Exception:
        pp_now = max(0.0, pp_now - cost)
    if isinstance(pol_after, dict):
        li = pol_after.get("ideas") or pol_after.get("active_ideas")
        if isinstance(li, (list, set, tuple)) and key in li:
            active_ideas.clear()
            active_ideas.update(li)
    ctx["active_ideas"] = set(active_ideas)
    known_laws = _extract_core_laws(active_ideas)
    if new_slot in CORE_LAW_SLOTS:
        known_laws[new_slot] = key
    st["known_core_laws"] = known_laws
    st["last_pp"] = pp_now
    return pp_now


def _execute_pp_item(g, kind, key, item, tag):
    if kind == "advisor":
        return g.hire_advisor(key, tag, slot_override=item.get("slot"))
    if kind in ("law", "idea"):
        return g.add_idea(key, tag)
    if kind == "decision":
        return g.select_decision(key, tag)
    return {"ok": False, "error": "unsupported kind %r" % kind}


def _collect_pending_agenda(g, st, agenda, ctx, active_ideas):
    done_list = st.setdefault("pp_agenda_done", [])
    done_set = set(done_list)
    active_adv_low, tag_pref_l = _collect_active_advisor_tokens(g, ctx, active_ideas)
    now_raw_pp = ctx.get("date_raw")
    failed_pp = st.setdefault("pp_agenda_failed", {})
    if now_raw_pp is not None and failed_pp:
        for fk in list(failed_pp.keys()):
            ts_f = failed_pp.get(fk)
            if ts_f is None or (int(now_raw_pp) - int(ts_f)) >= 30 * 24 or int(now_raw_pp) < int(ts_f):
                failed_pp.pop(fk, None)
    pending = []
    for it in agenda:
        k = it["key"]
        if k in done_set or k in failed_pp:
            continue
        kl = str(k).lower()
        kshort = kl[len(tag_pref_l):] if (tag_pref_l and kl.startswith(tag_pref_l)) else kl
        if k in active_ideas or (it.get("kind") == "advisor" and (kl in active_adv_low or kshort in active_adv_low)):
            done_list.append(k)
            done_set.add(k)
            continue
        pending.append(it)
    return pending, done_list, done_set, failed_pp


def _tick_pp_policy(g, st, st_cfg, ctx, dry_run=False):
    """按 reserve_pp 硬锁与 strict_agenda / greedy_agenda 执行政治法案、顾问与决议议程。"""
    out = {"actions": [], "wake": []}
    pp_cfg = st_cfg.get("pp_policy") or {}
    agenda = pp_cfg.get("agenda") or []
    if not pp_cfg.get("enabled") or not agenda:
        return out

    reserve = float(pp_cfg.get("reserve_pp") or 0.0)
    strat = (pp_cfg.get("strategy") or {}).get("strategy", "strict_agenda")
    pp_now = float(ctx.get("political_power") or 0.0)
    active_ideas = set(ctx.get("active_ideas") or ())
    pending, done_list, done_set, failed_pp = _collect_pending_agenda(g, st, agenda, ctx, active_ideas)
    if not pending:
        if pp_cfg.get("on_agenda_done") == "save_and_wake" and pp_now >= reserve + 150.0:
            out["wake"].append({"floor": "interrupt_extra:pp_agenda_done", "detail": "PP agenda completed; banked PP=%.0f >= reserve+150" % pp_now})
        return out

    now_raw_pp = ctx.get("date_raw")
    for item in pending:
        if item.get("when") is not None and not eval_predicate(item["when"], ctx):
            if strat == "strict_agenda":
                break
            continue
        cost = float(item.get("cost") or 150)
        if pp_now - cost < reserve - 1e-6:
            pp_daily = ctx.get("political_power_daily")
            if pp_daily is not None and float(pp_daily) <= 0.0:
                out["wake"].append({"floor": "interrupt_extra:pp_stalled", "detail": "PP daily gain is %.2f (<=0); cannot reach %s cost %.0f + reserve %.0f (now %.0f)" % (float(pp_daily), item["key"], cost, reserve, pp_now)})
            if strat == "strict_agenda":
                break
            continue

        kind, key = item["kind"], item["key"]
        if dry_run:
            pp_now -= cost
            out["actions"].append({"domain": "pp_policy", "action": "%s:%s" % (kind, key), "ok": True, "dry_run": True})
            continue
        try:
            res = _execute_pp_item(g, kind, key, item, ctx["tag"])
            ok = bool(isinstance(res, dict) and res.get("ok"))
            out["actions"].append({"domain": "pp_policy", "action": "%s:%s" % (kind, key), "ok": ok, "detail": (res.get("reason") or res.get("error")) if isinstance(res, dict) and not ok else None})
            if ok:
                done_list.append(key)
                done_set.add(key)
                pp_now = _sync_post_pp_purchase(g, st, ctx, key, item, active_ideas, pp_now, cost)
            else:
                if "not enough political power" not in str((res.get("reason") or res.get("error") or "") if isinstance(res, dict) else "").lower():
                    failed_pp[key] = int(now_raw_pp) if now_raw_pp is not None else 0
                if strat == "strict_agenda":
                    break
        except Exception as exc:
            out["actions"].append({"domain": "pp_policy", "action": "%s:%s" % (kind, key), "ok": False, "detail": repr(exc)})
            if strat == "strict_agenda":
                break
    return out


# ===================================================================== XP 策略子系统
def _run_xp_template_upgrades(g, st, upgs, ctx, xp_by_svc, spent_services, dry_run, out):
    done_upgs = st.setdefault("xp_upgrades_done", [])
    pending_inf = False
    if not upgs:
        return False
    import macros as _mc
    for item in upgs:
        uid = "%s@%s" % (item["preset"], item.get("template") or "auto")
        if uid in done_upgs:
            continue
        if item["preset"].startswith("inf_"):
            pending_inf = True
        army_xp = xp_by_svc.get("army")
        if (item.get("when") is not None and not eval_predicate(item["when"], ctx)) or army_xp is None or float(army_xp) < float(item.get("min_xp") or 0.0):
            continue
        try:
            prev = _mc.upgrade_template_preset(g, preset=item["preset"], template=item.get("template"), tag=ctx["tag"], auto_rebalance=bool(item.get("auto_rebalance", True)), dry_run=True)
        except Exception:
            prev = {"ok": False}
        if not isinstance(prev, dict) or not prev.get("ok"):
            continue
        if prev.get("already_matches"):
            if not dry_run:
                done_upgs.append(uid)
            continue
        est_xp = float(prev.get("estimated_xp_cost") or 0.0)
        if float(army_xp) < max(float(item.get("min_xp") or 0.0), est_xp):
            continue
        tpl_lbl = prev.get("template") or item.get("template") or "auto"
        if dry_run:
            out["actions"].append({"domain": "xp_policy", "action": "upgrade_template:%s(%s)" % (item["preset"], tpl_lbl), "ok": True, "dry_run": True, "detail": {"estimated_xp": est_xp, "auto_rebalance": bool(item.get("auto_rebalance", True))}})
            spent_services.add("army")
            xp_by_svc["army"] = max(0.0, float(army_xp) - est_xp)
            continue
        try:
            res = _mc.upgrade_template_preset(g, preset=item["preset"], template=item.get("template"), tag=ctx["tag"], auto_rebalance=bool(item.get("auto_rebalance", True)), dry_run=False)
            ok = bool(isinstance(res, dict) and res.get("ok"))
            reb = res.get("production_rebalance") if isinstance(res, dict) else None
            det = {"template": res.get("template") if isinstance(res, dict) else tpl_lbl, "estimated_xp": est_xp, "rebalanced_factories": (reb or {}).get("allocated_factories") if isinstance(reb, dict) else None}
            if not ok and isinstance(res, dict):
                det["error"] = res.get("error")
            out["actions"].append({"domain": "xp_policy", "action": "upgrade_template:%s(%s)" % (item["preset"], det["template"]), "ok": ok, "detail": det})
            if ok:
                done_upgs.append(uid)
                st["weak_template_warned"] = False
                spent_services.add("army")
                xp_by_svc["army"] = max(0.0, float(army_xp) - est_xp)
        except Exception as exc:
            out["actions"].append({"domain": "xp_policy", "action": "upgrade_template:%s" % item["preset"], "ok": False, "detail": repr(exc)})
    return pending_inf


def _run_xp_doctrines(g, st, docs, ctx, xp_by_svc, spent_services, dry_run, out):
    done_docs = st.setdefault("xp_doctrines_done", [])
    doc_fails = st.setdefault("xp_doctrine_fails", {})
    for item in docs or ():
        doc = item["doctrine"]
        svc = item.get("service") or _DOCTRINE_SERVICE.get(doc, "army")
        if doc in done_docs or int(doc_fails.get(doc) or 0) >= 2:
            continue
        if item.get("when") is not None and not eval_predicate(item["when"], ctx):
            continue
        cur_svc_xp, need_xp = xp_by_svc.get(svc), float(item.get("min_xp") or 100.0)
        if cur_svc_xp is None or float(cur_svc_xp) < need_xp or not hasattr(g, "unlock_doctrine"):
            continue
        if dry_run:
            out["actions"].append({"domain": "xp_policy", "action": "unlock_doctrine:%s" % doc, "ok": True, "dry_run": True, "detail": {"service": svc, "min_xp": need_xp}})
            spent_services.add(svc)
            xp_by_svc[svc] = max(0.0, float(cur_svc_xp) - need_xp)
            continue
        try:
            res = g.unlock_doctrine(doc, ctx["tag"])
            ok = bool(isinstance(res, dict) and res.get("ok"))
            out["actions"].append({"domain": "xp_policy", "action": "unlock_doctrine:%s" % doc, "ok": ok, "detail": (res.get("error") or res.get("note")) if isinstance(res, dict) and not ok else {"service": svc}})
            if ok:
                done_docs.append(doc)
                doc_fails.pop(doc, None)
                spent_services.add(svc)
                xp_by_svc[svc] = max(0.0, float(cur_svc_xp) - need_xp)
            else:
                doc_fails[doc] = int(doc_fails.get(doc) or 0) + 1
        except Exception as exc:
            doc_fails[doc] = int(doc_fails.get(doc) or 0) + 1
            out["actions"].append({"domain": "xp_policy", "action": "unlock_doctrine:%s" % doc, "ok": False, "detail": repr(exc)})


def _check_xp_alerts(g, st, xp_cfg, ctx, xp_by_svc, spent_services, pending_inf, dry_run, out):
    wake_weak = float(xp_cfg.get("wake_on_weak_template_xp") or 0.0)
    if (
        wake_weak > 0 and not pending_inf and "army" not in spent_services
        and xp_by_svc.get("army") is not None and float(xp_by_svc["army"]) >= wake_weak
        and not st.get("weak_template_warned") and hasattr(g, "division_templates") and hasattr(g, "template_composition")
    ):
        try:
            import macros as _mc
            tpl_nm, _ = _mc._pick_template_for_role(g, ctx["tag"], "infantry")
            comp = _mc._read_template_comp(g, tpl_nm, ctx["tag"]) if tpl_nm else {}
            line_b = comp.get("line") or {}
            inf_n, art_n = int(line_b.get("infantry") or 0), int(line_b.get("artillery_brigade") or 0)
            if tpl_nm and inf_n >= 6 and art_n == 0:
                if not dry_run:
                    st["weak_template_warned"] = True
                out["wake"].append({
                    "floor": "interrupt_extra:weak_infantry_template",
                    "detail": "main infantry '%s' is still %d-inf 0-art with army_xp=%.1f -- run upgrade_template_preset(preset='inf_9_3', auto_rebalance=true), configure xp_policy.army_template_upgrades, or set xp_policy.wake_on_weak_template_xp=false / call ack_autopilot to defer" % (tpl_nm, inf_n, float(xp_by_svc["army"])),
                })
        except Exception as _exc:
            _diag_warn('autopilot\\orders\\ticks_policy._check_xp_alerts', _exc)

    wake_cap = float(xp_cfg.get("wake_on_xp_cap") or 0.0)
    if wake_cap > 0:
        cap_tiers = sorted({t for t in (wake_cap, 280.0, 400.0, 480.0) if t >= wake_cap - 1e-6})
        warned_map = st.setdefault("xp_cap_warned_tier", {})
        for svc in ("army", "navy", "air"):
            val = xp_by_svc.get(svc)
            if val is None:
                continue
            fv = float(val)
            if fv < wake_cap:
                if not dry_run:
                    warned_map[svc] = 0.0
                continue
            if svc in spent_services:
                continue
            hit = max((t for t in cap_tiers if fv >= t), default=0.0)
            if hit > float(warned_map.get(svc) or 0.0):
                if not dry_run:
                    warned_map[svc] = hit
                out["wake"].append({"floor": "interrupt_extra:xp_cap", "detail": "%s_xp reached %.1f (>= %.0f / 500 cap) with no xp_policy action -- spend XP on template/doctrine/design or call ack_autopilot" % (svc, fv, hit)})


def _tick_xp_policy(g, st, st_cfg, ctx, dry_run=False):
    """第 9 子系统：陆军经典编制升级、显式大方向学说解锁与弱编/XP 囤废硬兜底提醒。"""
    out = {"actions": [], "wake": []}
    xp_cfg = st_cfg.get("xp_policy") or {}
    if not xp_cfg.get("enabled", True):
        return out
    xp_by_svc = {"army": ctx.get("army_xp"), "navy": ctx.get("navy_xp"), "air": ctx.get("air_xp")}
    spent_services = set()
    pending_inf = _run_xp_template_upgrades(g, st, xp_cfg.get("army_template_upgrades") or [], ctx, xp_by_svc, spent_services, dry_run, out)
    _run_xp_doctrines(g, st, xp_cfg.get("doctrines") or (), ctx, xp_by_svc, spent_services, dry_run, out)
    _check_xp_alerts(g, st, xp_cfg, ctx, xp_by_svc, spent_services, pending_inf, dry_run, out)
    return out
