# -*- coding: utf-8 -*-
"""满训师自动部署、按角色编组（豁免伞兵与受保护军）与自动选将子系统。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn

from .registry import hook


def _parse_ptr(val):
    """将形如 '0x1234' 的十六进制指针字符串解析为 int，非十六进制标识则原样返回。"""
    if isinstance(val, int):
        return val
    if isinstance(val, str) and val.lower().startswith("0x"):
        try:
            return int(val, 16)
        except ValueError:
            return val
    return val


def _division_template_name(g, div_ptr):
    """只读读取师模板名（兼容 mock 字典或整数指针）。"""
    if isinstance(div_ptr, dict):
        return str(div_ptr.get("template") or div_ptr.get("name") or "")
    try:
        import divreserve as _dr
        tmpl = g.p.u64(int(div_ptr) + _dr.CDIV_TEMPLATE)
        return _dr.template_name(g, tmpl) or ""
    except Exception:
        return ""


def _match_division_role(tmpl_name, role_rules):
    tl = str(tmpl_name or "").lower()
    for rule in role_rules or ():
        kw = rule.get("template_contains") or rule.get("if_template_contains") or []
        if isinstance(kw, str):
            kw = [kw]
        if any(str(k).lower() in tl for k in kw if k):
            return str(rule.get("role") or rule.get("army") or "default")
    return "default"


def _deploy_ready_step(g, d_cfg, ctx, dry_run, out):
    if not (d_cfg.get("auto_deploy", True) and hasattr(g, "deploy_ready_conveyors")):
        return
    need = False
    try:
        need = any(
            cv.get("deployment_state") == "ready" or float(cv.get("progress") or 0.0) >= 0.995
            for cv in (g.conveyors(ctx["tag"]) or ())
        )
    except Exception:
        need = False
    if not need:
        return
    if dry_run:
        out["actions"].append({"domain": "divisions", "action": "deploy_ready", "ok": True, "dry_run": True})
        return
    try:
        dr = g.deploy_ready_conveyors(ctx["tag"], min_progress=0.995)
        out["actions"].append({"domain": "divisions", "action": "deploy_ready", "ok": bool(isinstance(dr, dict) and dr.get("ok", True))})
    except Exception as exc:
        out["actions"].append({"domain": "divisions", "action": "deploy_ready", "ok": False, "detail": repr(exc)})


def _collect_eligible_unassigned(g, ctx, role_rules):
    try:
        raw = list(g.unassigned_divisions(ctx["tag"]) or ())
    except Exception:
        return []
    tmpl_fn = hook("_division_template_name", _division_template_name)
    eligible = []
    for dptr in raw:
        try:
            import divreserve as _dr
            if isinstance(dptr, dict):
                tname = str(dptr.get("template") or "")
                is_para = any(k in tname.lower() for k in _dr.PARA_NAME_KEYS)
                ptr_val = dptr.get("ptr")
            else:
                is_para = _dr.is_paradrop_division(g, dptr)[0]
                tname = tmpl_fn(g, dptr)
                ptr_val = dptr
            if not is_para:
                eligible.append({"ptr": ptr_val, "template": tname, "role": _match_division_role(tname, role_rules)})
        except Exception:
            eligible.append({"ptr": dptr, "template": "", "role": "default"})
    return eligible


def _infer_army_role(g, gptr, role, role_rules, army_roles):
    if role == "default" or not role_rules:
        return "default"
    tmpl_fn = hook("_division_template_name", _division_template_name)
    try:
        import armyops_win as _aw_r
        og_i = _parse_ptr(gptr)
        if og_i:
            mem_divs = list(_aw_r.divisions_of(g, og_i) or ())[:3]
            non_def = [r for r in (_match_division_role(tmpl_fn(g, md), role_rules) for md in mem_divs) if r != "default"]
            if non_def:
                inferred = max(set(non_def), key=non_def.count)
                army_roles[gptr] = inferred
                return inferred
    except Exception as _exc:
        _diag_warn('autopilot\\orders\\ticks_divisions._infer_army_role', _exc)
    return "default"


def _find_candidate_groups(g, ctx, role, max_per_army, role_rules, army_roles):
    try:
        groups = list((g.order_groups(ctx["tag"]) or {}).get("groups") or ())
    except Exception:
        return []
    cand_groups = []
    for grp in groups:
        if grp.get("is_army_group") or not (0 < int(grp.get("divisions") or 0) < max_per_army):
            continue
        gptr = str(grp.get("ptr") or "")
        try:
            import divreserve as _dr_ap
            if _dr_ap.is_protected_army(g, _parse_ptr(gptr), ctx["tag"])[0]:
                continue
        except Exception as _exc:
            _diag_warn('autopilot\\orders\\ticks_divisions._find_candidate_groups', _exc)
        g_role = army_roles.get(gptr) or str(grp.get("role") or "") or _infer_army_role(g, gptr, role, role_rules, army_roles)
        if role == "default" or g_role == role:
            cand_groups.append(grp)
    cand_groups.sort(key=lambda x: (0 if x.get("leader_ptr") else 1, -int(x.get("divisions") or 0)))
    return cand_groups


def _create_new_armies(g, ctx, role, remaining, max_per_army, army_roles, dry_run, out):
    while remaining:
        batch, remaining = remaining[:max_per_army], remaining[max_per_army:]
        if dry_run:
            out["actions"].append({"domain": "divisions", "action": "create_army:%d(%s)" % (len(batch), role), "ok": True, "dry_run": True})
            continue
        try:
            before = {str(x.get("ptr")) for x in ((g.order_groups(ctx["tag"]) or {}).get("groups") or ())}
            cr = g.create_army(batch, tag=ctx["tag"])
            ok = bool(isinstance(cr, dict) and cr.get("ok"))
            out["actions"].append({"domain": "divisions", "action": "create_army:%d(%s)" % (len(batch), role), "ok": ok})
            if ok:
                for ng in ((g.order_groups(ctx["tag"]) or {}).get("groups") or ()):
                    if str(ng.get("ptr")) not in before:
                        army_roles[str(ng.get("ptr"))] = role
        except Exception as exc:
            out["actions"].append({"domain": "divisions", "action": "create_army:%s" % role, "ok": False, "detail": repr(exc)})
            break


def _assign_role_batch(g, ctx, role, dptrs, max_per_army, role_rules, army_roles, dry_run, out):
    remaining = list(dptrs)
    for grp in _find_candidate_groups(g, ctx, role, max_per_army, role_rules, army_roles):
        if not remaining:
            break
        room = max(0, max_per_army - int(grp.get("divisions") or 0))
        if room <= 0:
            continue
        batch = remaining[:room]
        if dry_run:
            out["actions"].append({"domain": "divisions", "action": "merge:%d(%s)->%s" % (len(batch), role, grp.get("ptr")), "ok": True, "dry_run": True})
            remaining = remaining[len(batch):]
        elif hasattr(g, "add_divisions_to_army"):
            try:
                mr = g.add_divisions_to_army(_parse_ptr(grp["ptr"]), divisions=batch, tag=ctx["tag"])
                ok = bool(isinstance(mr, dict) and mr.get("ok"))
                out["actions"].append({"domain": "divisions", "action": "merge:%d(%s)->%s" % (len(batch), role, grp.get("ptr")), "ok": ok})
                if ok:
                    army_roles[str(grp.get("ptr"))] = role
                    remaining = remaining[len(batch):]
            except Exception as exc:
                out["actions"].append({"domain": "divisions", "action": "merge:%s" % grp.get("ptr"), "ok": False, "detail": repr(exc)})
    _create_new_armies(g, ctx, role, remaining, max_per_army, army_roles, dry_run, out)


def _assign_generals_step(g, gen_cfg, ctx, army_roles, dry_run, out):
    if gen_cfg["strategy"] == "none":
        return
    gparams = gen_cfg.get("params") or {}
    min_skill = int(gparams.get("min_skill") or 0)
    weights = gparams.get("weights") or {"attack": 1.0, "defense": 1.0, "planning": 0.8, "logistics": 0.8}
    base_traits = [t.lower() for t in (gparams.get("prefer_traits") or ())]
    role_traits_map = gparams.get("role_prefer_traits") or {}

    try:
        groups = list((g.order_groups(ctx["tag"]) or {}).get("groups") or ())
    except Exception:
        groups = []
    unled = [grp for grp in groups if not grp.get("is_army_group") and int(grp.get("divisions") or 0) > 0 and not grp.get("leader_ptr")]
    if not unled:
        return
    used_leaders = {grp.get("leader_ptr") for grp in groups if grp.get("leader_ptr")}
    try:
        gens = [x for x in ((g.available_generals(ctx["tag"]) or {}).get("generals") or ()) if x.get("rank") == "corps_commander" and x.get("leader_ptr") not in used_leaders]
    except Exception:
        gens = []
    try:
        import advisors as _adv
        trait_db = _adv.load_leader_traits(ctx["tag"])
    except Exception:
        trait_db = {}

    def _gen_traits(row):
        src = row["traits"] if row.get("traits") else ((trait_db.get(str(row.get("key") or "").lower()) or {}).get("traits") or ())
        return {str(t).lower() for t in src}

    def _gen_skill(row):
        if row.get("skill") is not None:
            return int(row["skill"])
        rec = trait_db.get(str(row.get("key") or "").lower()) or {}
        if rec.get("skill") is not None:
            return int(rec["skill"])
        return max(int(row.get(k) or 0) for k in ("attack", "defense", "planning", "logistics"))

    for grp in unled:
        cands = [x for x in gens if x.get("leader_ptr") not in used_leaders and _gen_skill(x) >= min_skill]
        if not cands:
            break
        g_role = army_roles.get(str(grp.get("ptr"))) or str(grp.get("role") or "default")
        want_traits = set(base_traits) | {str(t).lower() for t in (role_traits_map.get(g_role) or ())}
        if gen_cfg["strategy"] == "trait_then_skill":
            best_g = max(cands, key=lambda x: (
                len(_gen_traits(x) & want_traits),
                sum(float(x.get(k) or 0) * float(weights.get(k, d)) for k, d in (("attack", 1.0), ("defense", 1.0), ("planning", 0.8), ("logistics", 0.8))),
                str(x.get("key") or ""),
            ))
        else:
            best_g = max(cands, key=lambda x: (0, float(sum(int(x.get(k) or 0) for k in ("attack", "defense", "planning", "logistics"))), str(x.get("key") or "")))
        if dry_run:
            used_leaders.add(best_g["leader_ptr"])
            out["actions"].append({"domain": "divisions", "action": "assign_general:%s->%s" % (best_g.get("key"), grp.get("ptr")), "ok": True, "dry_run": True})
            continue
        try:
            ar = g.assign_commander(_parse_ptr(grp["ptr"]), leader_ptr=_parse_ptr(best_g["leader_ptr"]), character_key=best_g.get("key"))
            ok = bool(isinstance(ar, dict) and ar.get("ok"))
            out["actions"].append({"domain": "divisions", "action": "assign_general:%s->%s" % (best_g.get("key"), grp.get("ptr")), "ok": ok})
            if ok:
                used_leaders.add(best_g["leader_ptr"])
        except Exception as exc:
            out["actions"].append({"domain": "divisions", "action": "assign_general:%s" % best_g.get("key"), "ok": False, "detail": repr(exc)})


def _tick_divisions(g, st, st_cfg, ctx, dry_run=False):
    """自动部署满训师、按 role_rules 编入集团军（豁免伞兵）、按 general_strategy 选将。"""
    out = {"actions": [], "wake": []}
    d_cfg = st_cfg.get("divisions") or {}
    if not d_cfg.get("enabled"):
        return out
    _deploy_ready_step(g, d_cfg, ctx, dry_run, out)

    assign_cfg = d_cfg.get("assign_strategy") or {"strategy": "merge_existing_then_new", "params": {}}
    max_per_army = int((assign_cfg.get("params") or {}).get("max_per_army") or 24)
    role_rules = (assign_cfg.get("params") or {}).get("role_rules") or [] if assign_cfg["strategy"] == "merge_existing_then_new" else []
    eligible_divs = _collect_eligible_unassigned(g, ctx, role_rules)
    army_roles = st.setdefault("army_roles", {})
    by_role = {}
    for item in eligible_divs:
        by_role.setdefault(item["role"], []).append(item["ptr"])
    for role, dptrs in by_role.items():
        _assign_role_batch(g, ctx, role, dptrs, max_per_army, role_rules, army_roles, dry_run, out)

    _assign_generals_step(g, d_cfg.get("general_strategy") or {"strategy": "none", "params": {}}, ctx, army_roles, dry_run, out)
    return out
