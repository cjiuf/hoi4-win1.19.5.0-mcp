# -*- coding: utf-8 -*-
"""统一理念/法案/顾问目录预筛与构建子 Mixin（拆分自 calling/domains/politics.py）。"""
from __future__ import annotations

_PREFILTER_NOTE = (
    "character advisor occupancy is live zero-inject from CCountryCharacters+0x58; "
    "law/advisor `available` checks strict `>` war_support, war/ideology, NOR/IF-ELSE triggers, "
    "mutual advisor exclusions (`is_hired_as_advisor`), DLC instance selection, and slot capacity, "
    "while country-flag triggers remain authoritatively verified by CanExecute."
)


def _unverified_flag_reason(bname, unk):
    """若未核验触发器中包含 has_country_flag，则返回对应阻断说明，否则返回 None。"""
    if any("has_country_flag" in str(u) for u in unk):
        return "%s requires unverified flag (%s)" % (
            bname,
            ", ".join(str(u) for u in unk[:2]),
        )
    return None


def _eval_script_blocks(leg, leg_st, obj_meta, bnames=("visible_block", "available_block")):
    """统一用 legality 三值引擎求值脚本块，返回 (ok_bool, blk_reason, unverified_list)。"""
    if leg is None or leg_st is None:
        return True, None, []
    eval_tri = getattr(leg, "_eval_tristate", None)
    unver = []
    for bname in bnames:
        blk_txt = obj_meta.get(bname)
        if not blk_txt:
            continue
        unk = []
        if callable(eval_tri):
            tri = eval_tri(blk_txt, leg_st, unk)
            if tri is False:
                return False, "%s unmet" % bname, unver
            if tri is None and unk:
                unver.extend(unk)
                flag_reason = _unverified_flag_reason(bname, unk)
                if flag_reason is not None:
                    return False, flag_reason, unver
        else:
            res_ev = leg._eval(blk_txt, leg_st, unk)
            if not res_ev and not unk:
                return False, "%s unmet" % bname, unver
            if unk:
                unver.extend(unk)
                flag_reason = _unverified_flag_reason(bname, unk)
                if flag_reason is not None:
                    return False, flag_reason, unver
    return True, None, unver


def _adv_sort_key(row):
    """顾问优先排序键：顾问 > 法案 > 理念；同类中 可雇未在职 > 在职 > 不可雇。"""
    k_ord = 0 if row["kind"] == "advisor" else (1 if row["kind"] == "law" else 2)
    if row["available"] and not row["active"]:
        st_ord = 0
    elif row["active"]:
        st_ord = 1
    else:
        st_ord = 2
    return (k_ord, st_ord, row["slot"], row["key"])


def _sort_catalog_rows(rows, advisors_first):
    """按 advisors_first 模式对目录条目原地排序。"""
    if advisors_first:
        rows.sort(key=_adv_sort_key)
    else:
        rows.sort(
            key=lambda r: (
                0 if r["kind"] == "law" else (1 if r["kind"] == "advisor" else 2),
                r["slot"],
                r["key"],
            )
        )


def _extract_pp_value(sum_cache, pol):
    """从 summary 缓存或 politics 字典中提取当前政治点数浮点值。"""
    if isinstance(sum_cache, dict) and sum_cache.get("political_power") is not None:
        return float(sum_cache.get("political_power"))
    if pol.get("political_power") is not None:
        return float(pol.get("political_power"))
    return None


def _filter_dlc_advisors(adv_rows, leg, leg_st):
    """多 DLC instance 预选：先过滤 instance_allowed_block 确定不满足的旧实例。"""
    filtered = []
    for a in adv_rows:
        inst_blk = a.get("instance_allowed_block")
        if inst_blk and leg is not None and leg_st is not None:
            ok_inst, _, _ = _eval_script_blocks(
                leg, leg_st, {"instance_allowed_block": inst_blk}, ("instance_allowed_block",)
            )
            if not ok_inst:
                continue
        filtered.append(a)
    return filtered


def _is_advisor_active(ck, tok, sl, active_set, char_ctx):
    """结合 active_ideas 与零注入角色顾问槽位，判断指定顾问当前是否已在职。"""
    tag_pref_low = char_ctx["tag_pref_low"]
    active_char_tokens = char_ctx["active_char_tokens"]
    active_char_tokens_any = char_ctx["active_char_tokens_any"]
    ck_low, tok_low, sl_low = ck.lower(), tok.lower(), sl.lower()
    ck_short = ck_low[len(tag_pref_low):] if ck_low.startswith(tag_pref_low) else ck_low
    return (
        (ck in active_set)
        or (tok in active_set)
        or ((tok_low, sl_low) in active_char_tokens)
        or ((ck_low, sl_low) in active_char_tokens)
        or ((ck_short, sl_low) in active_char_tokens)
        or (tok_low in active_char_tokens_any and not sl_low)
    )


def _fill_legality_defaults(leg_st, pol, active_set, active_adv_names, active_dlcs):
    """为 legality._state 补全缺失的执政意识形态、活跃理念、活跃顾问与已启用 DLC 集合。"""
    if not isinstance(leg_st, dict):
        return
    if leg_st.get("government") is None and pol.get("ruling_ideology"):
        leg_st["government"] = pol.get("ruling_ideology")
    if leg_st.get("active_ideas") is None:
        leg_st["active_ideas"] = set(active_set)
    if leg_st.get("active_advisors") is None and active_adv_names is not None:
        leg_st["active_advisors"] = set(active_adv_names)
    if leg_st.get("active_dlcs") is None and active_dlcs is not None:
        leg_st["active_dlcs"] = set(active_dlcs)


def _build_idea_record(k, sl, is_law, cost, is_act, gate_reason, unver_idea, rejected, meta, active_by_slot):
    """拼装单条法案/工业设计商目录记录字典（附带槽位占用、未核验触发器与引擎拒签标注）。"""
    rec = {
        "key": k, "kind": "law" if is_law else "idea", "slot": sl, "cost": cost,
        "active": is_act, "available": is_act or (gate_reason is None),
        "block_reason": gate_reason,
        "mutually_exclusive_with": list(meta.get("mutually_exclusive_with") or ()),
    }
    if sl != "country" and sl in active_by_slot:
        occ = [x for x in active_by_slot[sl] if x != k]
        if occ:
            rec["slot_occupied_by"] = sorted(occ)
    if unver_idea:
        rec["trigger_unverified"] = True
        rec["unverified_triggers"] = list(dict.fromkeys(str(u) for u in unver_idea))[:4]
    if rejected:
        rec["engine_rejected_today"] = True
    return rec


def _match_text_filter(txt_flt, *fields):
    """判断给定字段中是否至少有一项包含关键字过滤串。"""
    if not txt_flt:
        return True
    return any(txt_flt in str(f).lower() for f in fields)


class PoliticsIdeaCatalogMixin:
    """统一返回法案、工业设计商与角色顾问目录的纯只读预筛 Mixin。"""

    def _catalog_candidate_keys(self, my_tag, active_set, static_cat):
        """合并本国 live ideas、当前活跃理念及离线核心法案，并统计非 country 槽位占用。"""
        live_all = {}
        try:
            for e in self._idea_entries(my_tag, "all") or ():
                if e.get("key"):
                    live_all[e["key"]] = e
        except Exception:
            live_all = {}
        active_by_slot = {}
        for ak in active_set:
            asl = (static_cat.get(ak) or {}).get("slot")
            if asl and asl != "country":
                active_by_slot.setdefault(asl, []).append(ak)
        candidate_keys = list(live_all.keys())
        for k in active_set:
            if k not in live_all:
                candidate_keys.append(k)
        # 无 live ideas（如离线单测）时仍纳入静态核心法案表
        if not candidate_keys:
            for k, meta in static_cat.items():
                if meta.get("is_law"):
                    candidate_keys.append(k)
        return candidate_keys, active_by_slot

    def _catalog_read_war_and_summary(self, c, my_tag):
        """循环外单次读取国家 summary 与开战状态（保持 A3 性能契约）。"""
        try:
            sum_cache = c.summary()
        except Exception:
            sum_cache = None
        try:
            import combat as _cb_ic
            at_war_cache = bool(_cb_ic.at_war(self, my_tag))
        except Exception:
            try:
                at_war_cache = bool((self.wars(my_tag) or {}).get("at_war"))
            except Exception:
                at_war_cache = False
        return sum_cache, at_war_cache

    def _catalog_char_advisor_ctx(self, my_tag, active_set, include_advisors, adv_mod):
        """读取角色型活跃顾问与静态顾问列表，构造活跃匹配索引集合。"""
        char_adv_info = {"active": [], "slots": {}, "source": "unavailable"}
        if include_advisors:
            try:
                char_adv_info = self.active_character_advisors(my_tag) or char_adv_info
            except Exception:
                char_adv_info = {"active": [], "slots": {}, "source": "unavailable"}
        tag_pref_low = my_tag.lower() + "_"
        active_list = char_adv_info.get("active") or ()
        active_char_tokens = {
            (str(x.get("idea_token") or "").lower(), str(x.get("slot") or "").lower())
            for x in active_list
        }
        active_char_tokens_any = {
            str(x.get("idea_token") or "").lower()
            for x in active_list
            if x.get("idea_token")
        }
        # 供 legality._eval_tristate 求值 `<CHAR> = { is_hired_as_advisor = yes|no }`
        active_adv_names = None
        if char_adv_info.get("source") == "memory_zero_inject":
            active_adv_names = set()
            for tok_l in active_char_tokens_any:
                active_adv_names.add(tok_l)
                if tok_l.startswith(tag_pref_low):
                    active_adv_names.add(tok_l[len(tag_pref_low):])
                else:
                    active_adv_names.add(tag_pref_low + tok_l)
            for ak in active_set:
                active_adv_names.add(str(ak).lower())
        adv_rows = []
        if include_advisors:
            try:
                adv_rows = adv_mod.load_advisors(my_tag) or []
            except Exception:
                adv_rows = []
        return {
            "char_adv_info": char_adv_info, "tag_pref_low": tag_pref_low,
            "active_char_tokens": active_char_tokens, "active_char_tokens_any": active_char_tokens_any,
            "active_adv_names": active_adv_names, "adv_rows": adv_rows,
        }

    def _catalog_legality_ctx(
        self, my_tag, pol, active_set, active_adv_names, adv_rows, static_cat, candidate_keys
    ):
        """单次构建 legality._state 上下文（保持 A3 单次调用契约）。"""
        active_dlcs = None
        if hasattr(self, "_active_dlcs"):
            try:
                active_dlcs = set(self._active_dlcs(my_tag) or ())
            except Exception:
                active_dlcs = None
        need_leg = bool(adv_rows) or any(
            (static_cat.get(k) or {}).get("visible_block")
            or (static_cat.get(k) or {}).get("available_block")
            for k in candidate_keys
            if k not in self._LAW_GATE
        )
        if not need_leg:
            return None, None
        try:
            import legality as _leg_mod
            leg_st = _leg_mod._state(self, my_tag)
            _fill_legality_defaults(leg_st, pol, active_set, active_adv_names, active_dlcs)
            return _leg_mod, leg_st
        except Exception:
            return None, None

    def _catalog_eval_idea_gate(self, k, meta, is_law, cost, ctx):
        """评估单条非活跃法案/理念的门控阻断原因、未核验触发器与引擎拒签标志。"""
        c, my_tag, pol = ctx["c"], ctx["my_tag"], ctx["pol"]
        sum_cache, at_war = ctx["sum_cache"], ctx["at_war"]
        leg, leg_st = ctx["leg"], ctx["leg_st"]
        gate_reason, unver_idea = None, []
        if is_law:
            gate_reason = self._idea_block_reason(
                k, c, my_tag, summary=sum_cache, at_war=at_war, ideology=pol.get("ruling_ideology")
            )
            # 非 _LAW_GATE 的特殊法案同样校验脚本 visible/available 与 PP 费用
            if gate_reason is None and k not in self._LAW_GATE:
                ok_l, blk_l, unver_idea = _eval_script_blocks(leg, leg_st, meta)
                if not ok_l:
                    gate_reason = blk_l
            if gate_reason is None and cost > 0:
                pp_v = _extract_pp_value(sum_cache, pol)
                if pp_v is not None and pp_v < float(cost):
                    gate_reason = "costs %d political power (have %d)" % (cost, int(pp_v))
        else:
            ok_id, blk_id, unver_idea = _eval_script_blocks(leg, leg_st, meta)
            if not ok_id:
                gate_reason = blk_id
        ws_val = sum_cache.get("war_support") if isinstance(sum_cache, dict) else None
        rejected = self._is_engine_rejected_today(k, tag=my_tag, ws=ws_val, at_war=at_war)
        if gate_reason is None and rejected:
            gate_reason = "CanExecute refused earlier in this session"
        return gate_reason, unver_idea, rejected

    def _catalog_build_idea_rows(
        self, candidate_keys, static_cat, active_set, active_by_slot, slot_flt, txt_flt, seen, ctx
    ):
        """构建法案与工业设计商等 CIdea 目录条目列表。"""
        rows = []
        for k in candidate_keys:
            if k in seen:
                continue
            meta = static_cat.get(k) or {}
            sl = meta.get("slot") or "unknown"
            # 跳过纯国家精神（country）与隐藏理念（hidden_ideas），除非显式按槽位请求或已生效
            if sl in ("country", "hidden_ideas") and slot_flt != sl and k not in active_set:
                continue
            if slot_flt and sl.lower() != slot_flt:
                continue
            if not _match_text_filter(txt_flt, k, sl):
                continue
            seen.add(k)
            is_law = bool(meta.get("is_law") or k in self._LAW_GATE)
            cost = int(meta.get("cost")) if meta.get("cost") is not None else 150
            is_act = k in active_set
            gate_reason, unver_idea, rejected = (
                (None, [], False) if is_act else self._catalog_eval_idea_gate(k, meta, is_law, cost, ctx)
            )
            rows.append(
                _build_idea_record(
                    k, sl, is_law, cost, is_act, gate_reason,
                    unver_idea, rejected, meta, active_by_slot,
                )
            )
        return rows

    def _catalog_eval_advisor_gate(
        self, a, ck, tok, sl, is_active, my_tag, slot_info_map, leg, leg_st
    ):
        """评估单个顾问的槽满状态、脚本触发器及会话级引擎拒签标志。"""
        avail_ok, blk, slot_full, unverified_trigs = True, None, False, []
        sl_meta = slot_info_map.get(sl)
        sl_active_fp = (sl_meta.get("active") or ()) if isinstance(sl_meta, dict) else ()
        if not is_active and sl_meta and sl_meta.get("full"):
            avail_ok, slot_full = False, True
            blk = "slot %s is full (%d/%d: %s)" % (
                sl, int(sl_meta.get("used") or 0), int(sl_meta.get("max") or 0),
                ", ".join(sl_meta.get("active") or ()),
            )
        elif not is_active and self._is_engine_slot_full(sl, tag=my_tag, active_fp=sl_active_fp):
            avail_ok, slot_full = False, True
            blk = "slot %s refused by CanExecute earlier (effectively full)" % sl
        if avail_ok and not is_active:
            try:
                ok_ev, blk_ev, unver_ev = _eval_script_blocks(
                    leg, leg_st, a, ("visible_block", "available_block")
                )
                unverified_trigs.extend(unver_ev)
                if not ok_ev:
                    avail_ok, blk = False, blk_ev
            except Exception as _diag_e:
                import diag as _diag; _diag.warn('domains._pol_idea_catalog._catalog_eval_advisor_gate', _diag_e)
        rejected = (not is_active) and self._is_engine_rejected_today(ck, tok, tag=my_tag)
        if avail_ok and rejected:
            avail_ok, blk = False, "CanExecute refused earlier in this session"
        return avail_ok, blk, slot_full, unverified_trigs, rejected

    def _catalog_build_advisor_rows(
        self, adv_rows, char_ctx, active_set, slot_flt, txt_flt, seen, my_tag, leg, leg_st
    ):
        """按 DLC 实例预选、活跃识别与门控求值构建角色顾问目录条目列表。"""
        slot_info_map = char_ctx["char_adv_info"].get("slots") or {}
        rows = []
        for a in _filter_dlc_advisors(adv_rows, leg, leg_st):
            ck = a.get("character") or ""
            tok = a.get("idea_token") or ck
            sl = a.get("slot") or "political_advisor"
            if slot_flt and sl.lower() != slot_flt:
                continue
            if not _match_text_filter(txt_flt, ck, tok, sl) or ck in seen:
                continue
            seen.add(ck)
            cost = int(a.get("cost")) if a.get("cost") is not None else 150
            is_active = _is_advisor_active(ck, tok, sl, active_set, char_ctx)
            avail_ok, blk, slot_full, unver_trigs, rejected = self._catalog_eval_advisor_gate(
                a, ck, tok, sl, is_active, my_tag, slot_info_map, leg, leg_st
            )
            rec = {
                "key": ck, "idea_token": tok, "kind": "advisor", "slot": sl, "cost": cost,
                "active": is_active, "available": is_active or avail_ok,
                "slot_full": slot_full, "block_reason": blk,
                "traits": list(a.get("traits") or ()),
                "mutually_exclusive_with": list(a.get("mutually_exclusive_with") or ()),
            }
            if unver_trigs:
                rec["trigger_unverified"] = True
                rec["unverified_triggers"] = list(dict.fromkeys(str(u) for u in unver_trigs))[:4]
            if rejected:
                rec["engine_rejected_today"] = True
            rows.append(rec)
        return rows

    def idea_catalog(
        self, tag=None, slot=None, filter_text="", include_advisors=True,
        limit=120, advisors_first=False,
    ):
        """统一返回当前国家的法案 / 工业设计商 / 顾问完整目录（纯只读 0 注入）。"""
        import advisors as _adv

        c = self._c(tag)
        my_tag = c.tag
        try:
            pol = self.politics(my_tag) or {}
        except Exception:
            pol = {}
        active_set = set(pol.get("active_ideas") or ())
        static_cat = _adv.load_ideas_catalog()
        slot_flt = str(slot or "").strip().lower()
        txt_flt = str(filter_text or "").strip().lower()

        candidate_keys, active_by_slot = self._catalog_candidate_keys(my_tag, active_set, static_cat)
        sum_cache, at_war_cache = self._catalog_read_war_and_summary(c, my_tag)
        char_ctx = self._catalog_char_advisor_ctx(my_tag, active_set, include_advisors, _adv)
        leg, leg_st = self._catalog_legality_ctx(
            my_tag, pol, active_set, char_ctx["active_adv_names"],
            char_ctx["adv_rows"], static_cat, candidate_keys,
        )
        idea_ctx = {
            "c": c, "my_tag": my_tag, "pol": pol, "sum_cache": sum_cache,
            "at_war": at_war_cache, "leg": leg, "leg_st": leg_st,
        }
        seen = set()
        rows = self._catalog_build_idea_rows(
            candidate_keys, static_cat, active_set, active_by_slot, slot_flt, txt_flt, seen, idea_ctx
        )
        if include_advisors and char_ctx["adv_rows"]:
            rows.extend(
                self._catalog_build_advisor_rows(
                    char_ctx["adv_rows"], char_ctx, active_set,
                    slot_flt, txt_flt, seen, my_tag, leg, leg_st,
                )
            )
        _sort_catalog_rows(rows, advisors_first)
        lim = max(1, int(limit or 120))
        items_out = rows[:lim]
        char_adv_info = char_ctx["char_adv_info"]
        out_cat = {
            "tag": my_tag,
            "political_power": pol.get("political_power", getattr(c, "political_power", None)),
            "active_ideas": sorted(active_set),
            "total": len(rows), "returned": len(items_out), "limit": lim,
            "truncated": len(rows) > len(items_out),
            "prefilter_note": _PREFILTER_NOTE, "items": items_out,
        }
        if char_adv_info.get("source") == "memory_zero_inject":
            out_cat["advisor_slots"] = char_adv_info.get("slots")
            out_cat["active_character_advisors"] = [
                {"idea_token": x["idea_token"], "slot": x["slot"]}
                for x in (char_adv_info.get("active") or ())
            ]
        return out_cat


__all__ = ["PoliticsIdeaCatalogMixin"]
